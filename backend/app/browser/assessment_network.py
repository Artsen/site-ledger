"""Anonymous, one-hop HTTP delivery to an offline Chromium target."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import time
from contextlib import suppress
from typing import TYPE_CHECKING, Any
from urllib.parse import urljoin, urlsplit

import httpx

from app.browser.privacy import redact_url, sanitize_headers
from app.crawler.public_assessment_scope import BROWSER_VERSION, exclusion
from app.crawler.safe_fetch import REDIRECT_STATUSES, SENSITIVE_RESPONSE_HEADERS
from app.crawler.scope import ScopeEngine
from app.crawler.secure_transport import PinnedAsyncHTTPTransport
from app.crawler.security import validate_destination_url

if TYPE_CHECKING:
    from app.browser.capture import CaptureResult


# Even targets without a DevTools session (e.g. workers and popups) must have
# no native route to an origin. The browser never receives upstream credentials.
LAUNCH_ARGS = [
    "--proxy-server=http://frozen-browser.invalid:9",
    "--proxy-bypass-list=<-loopback>",
    "--host-resolver-rules=MAP * ~NOTFOUND",
    "--disable-quic",
    "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
]
OMIT_HEADERS = SENSITIVE_RESPONSE_HEADERS | {
    "connection",
    "proxy-connection",
    "transfer-encoding",
    "keep-alive",
    "upgrade",
    "trailer",
    "te",
    "alt-svc",
    "report-to",
    "reporting-endpoints",
    "nel",
    "location",
}


def _origin(url: str) -> tuple[str, str | None, int]:
    value = urlsplit(url)
    return value.scheme, value.hostname, value.port or (443 if value.scheme == "https" else 80)


class FrozenBrowserNetwork:
    def __init__(self, scope: ScopeEngine, url: str, result: CaptureResult, *, probe: bool):
        self.scope = scope
        self.config = scope.config
        self.origin = _origin(url)
        self.document_url = url
        self.probe = probe
        self.main_started = False
        self.main_status: int | None = None
        self.result = result
        self.started = time.monotonic()
        self.sealed = False
        self.sealed_blocks = 0
        self.tasks: set[asyncio.Task[None]] = set()
        self.lock = asyncio.Lock()
        self.redirects: dict[str, int] = {}
        self.sequence = 0
        self.total_bytes = 0
        self.client = httpx.AsyncClient(
            transport=PinnedAsyncHTTPTransport(
                allow_private_networks=self.config.allow_private_networks
            ),
            trust_env=False,
            follow_redirects=False,
            timeout=self.config.request_timeout_seconds,
        )

    def reason(self, url: str) -> str | None:
        denied = exclusion(url, policy=BROWSER_VERSION)
        if denied:
            return denied
        try:
            validate_destination_url(url)
            if _origin(url) != self.origin or not self.scope.evaluate(url).in_scope:
                return "assessment_outside_scope"
        except ValueError:
            return "assessment_invalid_destination"
        return None

    async def install(self, cdp: Any) -> None:
        self.cdp = cdp
        tree = await cdp.send("Page.getFrameTree")
        self.main_frame = tree["frameTree"]["frame"]["id"]
        cdp.on("Fetch.requestPaused", self._paused)
        await cdp.send(
            "Fetch.enable", {"patterns": [{"urlPattern": "http*", "requestStage": "Request"}]}
        )

    def _paused(self, event: dict[str, Any]) -> None:
        task = asyncio.create_task(self._handle(event))
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    async def stop(self) -> None:
        # Fence first, cancel and drain outstanding admissions, then close the
        # connection pool. New callbacks can only fail their paused requests.
        self.sealed = True
        pending = list(self.tasks)
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
        await self.client.aclose()

    async def _fail(self, ident: str) -> None:
        # A closing context can retire the paused request first; native networking stays offline.
        with suppress(Exception):
            await self.cdp.send(
                "Fetch.failRequest", {"requestId": ident, "errorReason": "BlockedByClient"}
            )

    async def _handle(self, event: dict[str, Any]) -> None:
        ident = event["requestId"]
        row: dict[str, Any] | None = None
        try:
            async with self.lock:
                if self.sealed:
                    self.sealed_blocks += 1
                    await self._fail(ident)
                    return
                self.sequence += 1
                if self.sequence > self.config.render_max_network_entries:
                    self.result.network_truncated = True
                    self.result.blocked_requests += 1
                    await self._fail(ident)
                    return
                req = event["request"]
                url, method = req["url"], req["method"]
                kind = event["resourceType"].lower()
                redacted, digest = redact_url(url)
                row = dict(
                    sequence=self.sequence,
                    request_key=hashlib.sha256(ident.encode()).hexdigest(),
                    redacted_url=redacted,
                    url_sha256=digest,
                    method=method,
                    resource_type=kind,
                    is_navigation_request=kind == "document",
                    is_main_navigation=kind == "document"
                    and event.get("frameId") == self.main_frame,
                    request_started_offset_ms=int((time.monotonic() - self.started) * 1000),
                    request_headers_json={},
                    response_headers_json={},
                    blocked_by_policy=False,
                )
                self.result.network.append(row)
                previous = event.get("redirectedRequestId")
                depth = self.redirects.pop(previous, -1) if previous else 0
                reason = self.reason(url)
                if method != "GET" or req.get("hasPostData"):
                    reason = "unsafe_method"
                elif kind in {"media", "websocket", "eventsource"}:
                    reason = "unsupported_resource"
                elif depth < 0 or depth > self.config.max_redirects:
                    reason = "redirect_limit_exceeded"
                elif row["is_main_navigation"]:
                    if not previous and self.main_started:
                        reason = "assessment_new_navigation"
                    elif self.probe and url != self.document_url:
                        reason = "assessment_probe_document"
                    self.main_started = True
                if self.total_bytes >= self.config.render_max_total_network_bytes:
                    reason = reason or "total_network_budget_exceeded"
                if not reason:
                    async with asyncio.timeout(self.config.request_timeout_seconds):
                        reason = await self._deliver(ident, url, req.get("headers", {}), depth, row)
                if reason:
                    row.update(blocked_by_policy=True, policy_reason=reason)
                    self.result.blocked_requests += 1
                    await self._fail(ident)
        except asyncio.CancelledError:
            await self._fail(ident)
            raise
        except Exception as exc:
            if row is not None:
                row.update(
                    blocked_by_policy=True,
                    policy_reason="assessment_request_failed",
                    failure_reason=type(exc).__name__[:100],
                )
                self.result.blocked_requests += 1
            await self._fail(ident)

    async def _deliver(
        self, ident: str, url: str, browser_headers: dict[str, str], depth: int, row: dict[str, Any]
    ) -> str | None:
        # Build the request directly. No client cookies, inherited query/auth,
        # proxy or browser headers can modify the validated destination.
        headers = {
            k: v
            for k, v in browser_headers.items()
            if k.lower() in {"accept", "accept-language", "user-agent"}
        }
        headers["Accept-Encoding"] = "identity"
        req = httpx.Request("GET", url, headers=headers)
        reason = self.reason(str(req.url))
        if reason:
            return reason
        row["request_headers_json"] = sanitize_headers(dict(req.headers))
        response = await self.client.send(req, auth=None, follow_redirects=False, stream=True)
        try:
            row.update(
                response_status=response.status_code,
                response_status_text=response.reason_phrase[:128],
                response_headers_json=sanitize_headers(dict(response.headers), response=True),
                response_mime_type=response.headers.get("content-type", "")[:255],
            )
            if row["is_main_navigation"]:
                self.main_status = response.status_code
            hop_headers = {
                k.strip().lower() for k in response.headers.get("connection", "").split(",")
            }
            out = [
                {"name": k, "value": v}
                for k, v in response.headers.multi_items()
                if k.lower() not in OMIT_HEADERS | hop_headers | {"content-length"}
            ]
            body = bytearray()
            if response.status_code in REDIRECT_STATUSES:
                locations = response.headers.get_list("location")
                if len(locations) != 1 or not locations[0]:
                    return "assessment_invalid_redirect"
                raw = locations[0]
                reason = exclusion(raw, url, policy=BROWSER_VERSION) or self.reason(
                    urljoin(url, raw)
                )
                if reason:
                    return reason
                if depth >= self.config.max_redirects:
                    return "redirect_limit_exceeded"
                self.redirects[ident] = depth + 1
                out.append({"name": "location", "value": urljoin(url, raw)})
            else:
                async for chunk in response.aiter_raw(chunk_size=65536):
                    self.total_bytes += len(chunk)
                    if self.total_bytes > self.config.render_max_total_network_bytes:
                        return "total_network_budget_exceeded"
                    if len(body) + len(chunk) > self.config.render_max_resource_bytes:
                        return "resource_byte_budget_exceeded"
                    body.extend(chunk)
            row["encoded_data_length"] = len(body)
            if self.sealed:
                return "assessment_context_closed"
            await self.cdp.send(
                "Fetch.fulfillRequest",
                dict(
                    requestId=ident,
                    responseCode=response.status_code,
                    responseHeaders=out,
                    body=base64.b64encode(body).decode("ascii"),
                ),
            )
            return None
        finally:
            await response.aclose()
