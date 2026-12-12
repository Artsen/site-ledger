"""Bounded, scan-local robots policy for static HTTP collection only.

The rules for an origin are fetched without forwarding cookies or credentials.
They never replace the safe fetcher's independent destination validation.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from time import monotonic
from urllib.parse import urlunsplit

import httpx

from app.crawler.robots_rules import RobotsRules
from app.crawler.safe_fetch import (
    FetchLimits,
    RedirectFailureError,
    ResponseTooLargeError,
    SafeHttpFetcher,
)
from app.crawler.scope import ScopeConfig
from app.crawler.security import UnsafeDestinationError, validate_destination_url

ROBOTS_MAX_RESPONSE_BYTES = 512_000
ROBOTS_CACHE_SECONDS = 24 * 60 * 60
ROBOTS_MAX_ORIGINS = 64


@dataclass(frozen=True)
class RobotsDecision:
    allowed: bool
    error_type: str | None = None
    message: str | None = None


@dataclass(frozen=True)
class _OriginPolicy:
    robots_url: str
    checked_at: float
    rules: RobotsRules | None = None
    unavailable_reason: str | None = None


class RobotsPolicy:
    def __init__(
        self,
        config: ScopeConfig,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        checkpoint: Callable[[], None] | None = None,
        after_fetch: Callable[[], Awaitable[None]] | None = None,
    ):
        self.config = config
        self.transport = transport
        self.checkpoint = checkpoint
        self.after_fetch = after_fetch
        self._origins: dict[str, _OriginPolicy] = {}

    def _checkpoint(self) -> None:
        if self.checkpoint is not None:
            self.checkpoint()

    async def check(self, url: str) -> RobotsDecision:
        self._checkpoint()
        if not self.config.respect_robots_txt:
            return RobotsDecision(True)
        parsed, port = validate_destination_url(url)
        scheme = parsed.scheme.lower()
        host = (parsed.hostname or "").lower()
        authority = f"[{host}]" if ":" in host else host
        if port != (443 if scheme == "https" else 80):
            authority = f"{authority}:{port}"
        robots_url = urlunsplit((scheme, authority, "/robots.txt", "", ""))
        policy = self._origins.get(robots_url)
        if policy is None and len(self._origins) >= ROBOTS_MAX_ORIGINS:
            return RobotsDecision(
                False,
                "robots_unavailable",
                f"Page not requested: robots.txt origin limit ({ROBOTS_MAX_ORIGINS}) reached.",
            )
        if policy is None or monotonic() - policy.checked_at >= ROBOTS_CACHE_SECONDS:
            policy = await self._load(robots_url)
            self._checkpoint()
            self._origins[robots_url] = policy
            if self.after_fetch is not None:
                await self.after_fetch()
                self._checkpoint()
        if policy.unavailable_reason is not None:
            return RobotsDecision(
                False,
                "robots_unavailable",
                f"Page not requested: robots.txt policy unavailable at {robots_url}: "
                f"{policy.unavailable_reason}",
            )
        if policy.rules is not None and not policy.rules.allowed(url, self.config.user_agent):
            return RobotsDecision(
                False,
                "robots_denied",
                f"Page not requested: robots.txt at {robots_url} disallows this URL "
                f"for {self.config.user_agent}.",
            )
        return RobotsDecision(True)

    async def _redirect_checkpoint(
        self, url: str
    ) -> tuple[bool, str | None, str | None, str | None]:
        self._checkpoint()
        # Robots may redirect to another public origin. SafeHttpFetcher still validates
        # each hop; these rules belong to the original origin, never the redirect host.
        return True, None, None, url

    async def _load(self, robots_url: str) -> _OriginPolicy:
        fetcher = SafeHttpFetcher(
            FetchLimits(
                timeout_seconds=self.config.request_timeout_seconds,
                max_response_bytes=ROBOTS_MAX_RESPONSE_BYTES,
                max_redirects=self.config.max_redirects,
                user_agent=self.config.user_agent,
                allow_private_networks=self.config.allow_private_networks,
                public_assessment_policy=self.config.public_assessment_policy,
            ),
            transport=self.transport,
            redirect_validator=self._redirect_checkpoint,
        )
        try:
            # A dedicated client avoids holding the Page's only pooled connection while
            # checking a redirect destination's robots policy. It retains pinned egress.
            result = await fetcher.get(robots_url, headers={"Accept": "text/plain"})
            self._checkpoint()
            if result.http_status in {404, 410}:
                return _OriginPolicy(robots_url, monotonic())
            if 200 <= result.http_status < 300 and result.http_status != 206:
                rules = RobotsRules.from_text(result.content.decode("utf-8-sig"))
                return _OriginPolicy(robots_url, monotonic(), rules=rules)
            reason = f"HTTP {result.http_status}; only a complete 2xx response or 404/410 is usable"
        except (
            httpx.HTTPError,
            RedirectFailureError,
            ResponseTooLargeError,
            UnsafeDestinationError,
            UnicodeError,
        ) as exc:
            reason = f"{type(exc).__name__}: {str(exc)[:300]}"
        return _OriginPolicy(robots_url, monotonic(), unavailable_reason=reason)
