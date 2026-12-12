"""Socket-level scope regressions on a disposable loopback fixture only."""

from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from typing import Any

import httpx
import pytest

from app.crawler.public_assessment_scope import BROWSER_VERSION, LEGACY_VERSION, VERSION
from app.crawler.safe_fetch import FetchLimits, RedirectFailureError, SafeHttpFetcher
from app.crawler.secure_transport import PinnedAsyncHTTPTransport
from app.crawler.security import UnsafeDestinationError


@pytest.fixture
def wire() -> Iterator[tuple[str, list[str]]]:
    seen: list[str] = []
    redirects = {
        "/start": "/intermediate",
        "/intermediate": "/product?add-to-cart%5B%5D=42",
        "/raw-start": "/my-account/../safe-final",
        "/allowed-start": "/assets/cart.js",
        "/account-start": "/shop/%77p-login.php",
    }

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            seen.append(self.path)
            if self.path in redirects:
                self.send_response(302)
                self.send_header("Location", redirects[self.path])
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            body = b"fixture response"
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}", seen
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def limits(
    policy: str | None = VERSION, *, redirects: int = 4, allow_private: bool = True
) -> FetchLimits:
    return FetchLimits(
        3,
        4096,
        redirects,
        "scope-fixture",
        allow_private_networks=allow_private,
        public_assessment_policy=policy,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("policy", [VERSION, BROWSER_VERSION])
@pytest.mark.parametrize("supplied_client", [False, True])
async def test_real_wire_checks_every_redirect(
    wire: tuple[str, list[str]], supplied_client: bool, policy: str
) -> None:
    base, seen = wire
    # An intentionally misconfigured supplied client must not override the
    # fetcher's own redirect policy. Use the same pinned socket transport.
    async with httpx.AsyncClient(
        transport=PinnedAsyncHTTPTransport(allow_private_networks=True),
        follow_redirects=True,
        trust_env=False,
    ) as client:
        fetcher = SafeHttpFetcher(
            limits(policy), client=client if supplied_client else None, connection_pinning=True
        )
        if policy == BROWSER_VERSION:
            with pytest.raises(RedirectFailureError, match="assessment_ambiguous_url"):
                await fetcher.get(base + "/raw-start")
            assert seen == ["/raw-start"]
            seen.clear()
        for path in ("/my-account", "/wp-login.php", "/product?rest_route=/fixture"):
            with pytest.raises(RedirectFailureError) as exc:
                await fetcher.get(base + path)
            assert exc.value.error_type == "scope_excluded"
        assert seen == []
        with pytest.raises(RedirectFailureError) as exc:
            await fetcher.get(base + "/start")
        assert exc.value.error_type == "scope_excluded"
        assert str(exc.value) == "assessment_action_query"
        assert seen == ["/start", "/intermediate"]
        assert len(exc.value.redirect_chain) == 2
        with pytest.raises(RedirectFailureError) as exc:
            await fetcher.get(base + "/account-start")
        assert str(exc.value) == "assessment_account_path"
        assert seen == ["/start", "/intermediate", "/account-start"]
        allowed = await fetcher.get(base + "/allowed-start")
        assert allowed.http_status == 200
        assert allowed.content == b"fixture response"
        assert len(allowed.redirect_chain) == 1
        assert seen[-2:] == ["/allowed-start", "/assets/cart.js"]


@pytest.mark.asyncio
async def test_zero_redirect_budget_and_legacy_policy(wire: tuple[str, list[str]]) -> None:
    base, seen = wire
    async with httpx.AsyncClient(
        transport=PinnedAsyncHTTPTransport(allow_private_networks=True),
        follow_redirects=True,
        trust_env=False,
    ) as client:
        for policy in (None, LEGACY_VERSION, VERSION):
            seen.clear()
            fetcher = SafeHttpFetcher(
                limits(policy, redirects=0), client=client, connection_pinning=True
            )
            with pytest.raises(RedirectFailureError) as exc:
                await fetcher.get(base + "/allowed-start")
            assert exc.value.error_type == "too_many_redirects"
            assert seen == ["/allowed-start"]
        seen.clear()
        legacy = SafeHttpFetcher(limits(LEGACY_VERSION))
        assert (await legacy.get(base + "/wp-login.php")).http_status == 200
        assert seen == ["/wp-login.php"]


@pytest.mark.asyncio
async def test_default_network_policy_denies_loopback(wire: tuple[str, list[str]]) -> None:
    base, seen = wire
    with pytest.raises(UnsafeDestinationError):
        await SafeHttpFetcher(limits(allow_private=False)).get(base + "/public")
    assert seen == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "defaults",
    [
        {"params": {"add-to-cart": "42"}},
        {"params": {"benign": "fixture"}},
        {"auth": ("fixture-user", "fixture-password")},
        {"headers": {"Authorization": "Basic Zml4dHVyZQ=="}},
        {"headers": {"Cookie": "fixture=1"}},
        {"headers": {"Host": "different.example.org"}},
    ],
)
async def test_inherited_client_defaults_cannot_mutate_scope(
    wire: tuple[str, list[str]], defaults: dict[str, Any]
) -> None:
    base, seen = wire
    async with httpx.AsyncClient(
        transport=PinnedAsyncHTTPTransport(allow_private_networks=True),
        trust_env=False,
        **defaults,
    ) as client:
        fetcher = SafeHttpFetcher(limits(), client=client, connection_pinning=True)
        with pytest.raises(ValueError, match="Supplied crawler client"):
            await fetcher.get(base + "/public")
        assert seen == []
