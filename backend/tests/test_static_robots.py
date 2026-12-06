import asyncio
from pathlib import Path

import httpx
import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.crawler.robots_policy import ROBOTS_MAX_RESPONSE_BYTES, RobotsPolicy
from app.crawler.scope import ScopeConfig
from app.crawler.security import UnsafeDestinationError
from app.crawler.static_crawler import StaticPageCrawler
from app.models import ContentBlob, ResourceSnapshot, Scan, StaticFetchAttempt
from app.services.finding_detectors import CURRENT_FINDING_DETECTORS, DetectorContext
from app.services.job_handlers import ExecutionOwnershipLost
from app.storage.content_store import LocalContentStore


def _scan(db: Session, config: ScopeConfig, url: str = "https://fixture.test/") -> Scan:
    scan = Scan(starting_url=url, status="queued", scope_config=config.to_dict())
    db.add(scan)
    db.commit()
    db.refresh(scan)
    return scan


def _config(**overrides) -> ScopeConfig:
    return ScopeConfig(
        **{
            "allowed_host_patterns": ["fixture.test", "other.test"],
            "respect_robots_txt": True,
            "allow_private_networks": True,
            "max_pages": 5,
            "max_depth": 2,
            "static_max_attempts": 1,
            "concurrent_requests_per_host": 1,
            **overrides,
        }
    )


def _assert_policy_has_unknown_website_findings(scan: Scan, snapshot: ResourceSnapshot) -> None:
    context = DetectorContext(
        scan=scan,
        snapshots_by_resource_id={snapshot.resource_id: snapshot},
        snapshots_by_normalized_url={snapshot.requested_url: snapshot},
    )
    detectors = {
        d.finding_type: d
        for d in CURRENT_FINDING_DETECTORS
        if d.finding_type in {"page_http_error", "page_static_fetch_failure", "page_missing_title"}
    }
    assert len(detectors) == 3
    assert all(d.evaluate(snapshot, context).outcome == "unknown" for d in detectors.values())


@pytest.mark.asyncio
async def test_robots_blocks_discovered_page_but_allows_specific_exception_and_caches_origin(
    db_session: Session, tmp_path: Path
) -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path == "/robots.txt":
            return httpx.Response(
                200,
                text="User-agent: WebsiteScanner\nDisallow: /private\nAllow: /private/public$",
            )
        if request.url.path == "/":
            return httpx.Response(
                200,
                headers={"content-type": "text/html"},
                text='<a href="/private">Private</a><a href="/private/public">Public</a>',
            )
        return httpx.Response(200, headers={"content-type": "text/html"}, text="<p>Public</p>")

    scan = _scan(db_session, _config())
    await StaticPageCrawler(
        db_session, LocalContentStore(tmp_path / "html"), transport=httpx.MockTransport(handler)
    ).run(scan)

    assert [r.url.path for r in requests] == ["/robots.txt", "/", "/private/public"]
    assert all(r.headers["user-agent"] == "WebsiteScanner/0.1" for r in requests)
    snapshots = list(db_session.scalars(select(ResourceSnapshot).order_by(ResourceSnapshot.id)))
    blocked = next(s for s in snapshots if s.requested_url.endswith("/private"))
    assert blocked.error_type == "robots_denied"
    assert blocked.retrieval_method == "robots_policy_not_requested"
    assert blocked.http_status is None and blocked.html_blob_id is None
    assert blocked.network_bytes_transferred == 0
    assert len(blocked.fetch_attempts) == 0
    assert scan.static_request_attempt_count == 2
    assert scan.failed_count == 1
    assert scan.status == "completed_with_errors"
    _assert_policy_has_unknown_website_findings(scan, blocked)


@pytest.mark.asyncio
@pytest.mark.parametrize("respect", [True, False])
async def test_explicit_bypass_reaches_disallowed_start_without_fetching_robots(
    db_session: Session, tmp_path: Path, respect: bool
) -> None:
    requested: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested.append(request.url.path)
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nDisallow: /")
        return httpx.Response(
            200, headers={"content-type": "text/html"}, text="<title>Ready</title>"
        )

    scan = _scan(db_session, _config(respect_robots_txt=respect))
    await StaticPageCrawler(
        db_session, LocalContentStore(tmp_path / "html"), transport=httpx.MockTransport(handler)
    ).run(scan)
    assert requested == (["/robots.txt"] if respect else ["/"])
    snapshot = db_session.scalar(select(ResourceSnapshot))
    assert snapshot is not None
    assert snapshot.error_type == ("robots_denied" if respect else None)
    assert snapshot.http_status == (None if respect else 200)
    assert scan.static_request_attempt_count == (0 if respect else 1)
    assert scan.scope_config["respect_robots_txt"] is respect


@pytest.mark.asyncio
async def test_redirect_checks_destination_robots_before_request_and_preserves_observed_hop(
    db_session: Session, tmp_path: Path
) -> None:
    requested: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested.append(str(request.url))
        if request.url.path == "/robots.txt":
            return httpx.Response(
                200,
                text="User-agent: *\nDisallow: /denied" if request.url.host == "other.test" else "",
            )
        if request.url.host == "fixture.test":
            return httpx.Response(302, headers={"location": "https://other.test/denied"})
        raise AssertionError("Robots-denied redirect target must not be fetched")

    scan = _scan(db_session, _config())
    await StaticPageCrawler(
        db_session, LocalContentStore(tmp_path / "html"), transport=httpx.MockTransport(handler)
    ).run(scan)
    assert requested == [
        "https://fixture.test/robots.txt",
        "https://fixture.test/",
        "https://other.test/robots.txt",
    ]
    snapshot = db_session.scalar(select(ResourceSnapshot))
    assert snapshot is not None
    assert snapshot.error_type == "robots_denied"
    assert snapshot.http_status == 302
    assert snapshot.final_url == "https://fixture.test/"
    assert snapshot.redirect_chain[0]["resolved_url"] == "https://other.test/denied"
    assert snapshot.html_blob_id is None
    assert len(snapshot.fetch_attempts) == 1
    assert scan.static_request_attempt_count == 1


@pytest.mark.asyncio
async def test_out_of_scope_redirect_never_requests_foreign_robots(
    db_session: Session, tmp_path: Path
) -> None:
    requested: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested.append(str(request.url))
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="")
        return httpx.Response(302, headers={"location": "https://outside.test/"})

    scan = _scan(db_session, _config())
    await StaticPageCrawler(
        db_session, LocalContentStore(tmp_path / "html"), transport=httpx.MockTransport(handler)
    ).run(scan)
    assert requested == ["https://fixture.test/robots.txt", "https://fixture.test/"]
    assert db_session.scalar(select(ResourceSnapshot)).error_type == "scope_excluded"


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [401, 403, 429, 500, 503, 206, 304])
async def test_unavailable_robots_stays_unknown_and_never_copies_robots_status_to_page(
    db_session: Session, tmp_path: Path, status: int
) -> None:
    requested: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested.append(request.url.path)
        return httpx.Response(status, text="User-agent: *\nAllow: /")

    scan = _scan(db_session, _config(static_max_attempts=5))
    await StaticPageCrawler(
        db_session, LocalContentStore(tmp_path / "html"), transport=httpx.MockTransport(handler)
    ).run(scan)
    assert requested == ["/robots.txt"]
    snapshot = db_session.scalar(select(ResourceSnapshot))
    assert snapshot is not None
    assert snapshot.error_type == "robots_unavailable"
    assert f"HTTP {status}" in snapshot.error_message
    assert snapshot.http_status is None and snapshot.retrieval_http_status is None
    assert snapshot.html_blob_id is None
    assert scan.static_request_attempt_count == 0
    assert scan.static_retry_request_count == 0
    assert db_session.scalar(select(func.count(StaticFetchAttempt.id))) == 0
    assert db_session.scalar(select(func.count(ContentBlob.id))) == 0
    _assert_policy_has_unknown_website_findings(scan, snapshot)


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [200, 204, 404, 410])
async def test_empty_or_missing_robots_allows_bounded_collection(status: int) -> None:
    calls = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(status, content=b"")

    policy = RobotsPolicy(_config(), transport=httpx.MockTransport(handler))
    assert (await policy.check("https://fixture.test/one")).allowed
    assert (await policy.check("https://fixture.test/two")).allowed
    assert calls == 1


@pytest.mark.asyncio
async def test_origin_cache_isolated_by_scheme_host_port_and_new_scan() -> None:
    requested: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested.append(str(request.url))
        return httpx.Response(200, text="User-agent: *\nDisallow: /blocked")

    transport = httpx.MockTransport(handler)
    policy = RobotsPolicy(_config(), transport=transport)
    for url in [
        "https://fixture.test/blocked",
        "https://fixture.test:443/other",
        "http://fixture.test/other",
        "https://fixture.test:8443/other",
        "https://other.test/other",
    ]:
        await policy.check(url)
    new_scan_policy = RobotsPolicy(_config(), transport=transport)
    await new_scan_policy.check("https://fixture.test/other")
    assert requested == [
        "https://fixture.test/robots.txt",
        "http://fixture.test/robots.txt",
        "https://fixture.test:8443/robots.txt",
        "https://other.test/robots.txt",
        "https://fixture.test/robots.txt",
    ]


@pytest.mark.asyncio
async def test_robots_redirect_rules_apply_to_original_origin() -> None:
    requested: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested.append(str(request.url))
        if request.url.host == "fixture.test":
            return httpx.Response(301, headers={"location": "https://other.test/shared-rules"})
        return httpx.Response(200, text="User-agent: *\nDisallow: /private")

    policy = RobotsPolicy(_config(), transport=httpx.MockTransport(handler))
    assert not (await policy.check("https://fixture.test/private")).allowed
    assert (await policy.check("https://fixture.test/public")).allowed
    assert requested == ["https://fixture.test/robots.txt", "https://other.test/shared-rules"]


@pytest.mark.asyncio
async def test_robots_cache_refreshes_after_24_hours(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = 0
    calls = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, text="" if calls == 1 else "User-agent: *\nDisallow: /")

    monkeypatch.setattr("app.crawler.robots_policy.monotonic", lambda: clock)
    policy = RobotsPolicy(_config(), transport=httpx.MockTransport(handler))
    assert (await policy.check("https://fixture.test/")).allowed
    clock = 24 * 60 * 60
    assert not (await policy.check("https://fixture.test/")).allowed
    assert calls == 2


@pytest.mark.asyncio
async def test_robots_origin_limit_does_not_evict_into_unbounded_repeated_fetches(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("app.crawler.robots_policy.ROBOTS_MAX_ORIGINS", 2)
    requested: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested.append(str(request.url))
        return httpx.Response(200, text="")

    policy = RobotsPolicy(_config(), transport=httpx.MockTransport(handler))
    assert (await policy.check("https://one.test/")).allowed
    assert (await policy.check("https://two.test/")).allowed
    denied = await policy.check("https://three.test/")
    assert not denied.allowed and denied.error_type == "robots_unavailable"
    assert "origin limit" in denied.message
    assert (await policy.check("https://one.test/again")).allowed
    assert len(requested) == 2


@pytest.mark.asyncio
async def test_robots_redirect_retains_destination_safety_and_strips_cookies(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    requested: list[httpx.Request] = []

    async def validate(url: str, _allow_private: bool):
        if httpx.URL(url).host == "127.0.0.1":
            raise UnsafeDestinationError("Private destination denied")

    # Keep the real fetcher/redirect flow while replacing only DNS resolution.
    monkeypatch.setattr("app.crawler.safe_fetch.validate_public_destination", validate)
    from app.crawler import robots_policy

    real_fetcher = robots_policy.SafeHttpFetcher

    def fetcher(*args, **kwargs):
        return real_fetcher(*args, destination_validator=validate, **kwargs)

    monkeypatch.setattr(robots_policy, "SafeHttpFetcher", fetcher)

    def handler(request: httpx.Request) -> httpx.Response:
        requested.append(request)
        return httpx.Response(
            302,
            headers={"location": "http://127.0.0.1/private", "set-cookie": "session=never-forward"},
        )

    policy = RobotsPolicy(
        _config(allow_private_networks=False), transport=httpx.MockTransport(handler)
    )
    result = await policy.check("https://fixture.test/")
    assert not result.allowed and result.error_type == "robots_unavailable"
    assert len(requested) == 1
    assert "cookie" not in requested[0].headers


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["oversized", "invalid_utf8", "network", "redirect_loop"])
async def test_robots_failures_are_cached_and_cannot_become_page_success(kind: str) -> None:
    requested: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested.append(str(request.url))
        if kind == "network":
            raise httpx.ConnectError("Offline", request=request)
        if kind == "redirect_loop":
            return httpx.Response(302, headers={"location": "/robots.txt"})
        return httpx.Response(
            200,
            content=b"x" * (ROBOTS_MAX_RESPONSE_BYTES + 1) if kind == "oversized" else b"\xff",
        )

    policy = RobotsPolicy(_config(), transport=httpx.MockTransport(handler))
    for path in ["/first", "/second"]:
        decision = await policy.check("https://fixture.test" + path)
        assert not decision.allowed and decision.error_type == "robots_unavailable"
    assert len(requested) == 1


@pytest.mark.asyncio
async def test_robots_timeout_is_bounded_without_attempting_target() -> None:
    async def handler(_request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(0.5)
        raise AssertionError("The robots request should time out")

    policy = RobotsPolicy(
        _config(request_timeout_seconds=0.1), transport=httpx.MockTransport(handler)
    )
    async with asyncio.timeout(0.4):
        decision = await policy.check("https://fixture.test/")
    assert not decision.allowed and decision.error_type == "robots_unavailable"
    assert "Timeout" in decision.message


@pytest.mark.asyncio
async def test_destination_robots_lookup_consumes_original_page_redirect_deadline(
    db_session: Session, tmp_path: Path
) -> None:
    requested: list[str] = []
    destination_robots_finished = False

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal destination_robots_finished
        requested.append(str(request.url))
        if request.url.path == "/robots.txt" and request.url.host == "fixture.test":
            return httpx.Response(200, text="")
        if request.url.path == "/":
            await asyncio.sleep(0.12)
            return httpx.Response(302, headers={"location": "https://other.test/target"})
        if request.url.path == "/robots.txt":
            await asyncio.sleep(0.12)
            destination_robots_finished = True
            return httpx.Response(200, text="")
        raise AssertionError("The redirect deadline must expire before requesting the target")

    scan = _scan(db_session, _config(request_timeout_seconds=0.2))
    async with asyncio.timeout(0.7):
        await StaticPageCrawler(
            db_session, LocalContentStore(tmp_path / "html"), transport=httpx.MockTransport(handler)
        ).run(scan)
    assert requested == [
        "https://fixture.test/robots.txt",
        "https://fixture.test/",
        "https://other.test/robots.txt",
    ]
    assert not destination_robots_finished
    snapshot = db_session.scalar(select(ResourceSnapshot))
    assert snapshot is not None and snapshot.error_type == "request_timeout"
    assert scan.static_request_attempt_count == 1


@pytest.mark.asyncio
async def test_robots_full_body_bound_is_independent_from_small_page_limit() -> None:
    body = b"#" + b"x" * 300_000 + b"\nUser-agent: *\nDisallow: /"

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=body)

    policy = RobotsPolicy(
        _config(max_html_response_bytes=10), transport=httpx.MockTransport(handler)
    )
    decision = await policy.check("https://fixture.test/private")
    assert not decision.allowed and decision.error_type == "robots_denied"


@pytest.mark.asyncio
@pytest.mark.parametrize("lease_lost", [False, True])
async def test_cancellation_or_lease_loss_during_robots_lookup_stops_before_page_request(
    db_session: Session, tmp_path: Path, lease_lost: bool
) -> None:
    requested: list[str] = []
    interrupted = False

    def checkpoint() -> bool:
        if interrupted and lease_lost:
            raise ExecutionOwnershipLost("fixture lease was recovered")
        return interrupted

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal interrupted
        requested.append(request.url.path)
        interrupted = True
        return httpx.Response(200, text="User-agent: *\nAllow: /")

    scan = _scan(db_session, _config())
    crawler = StaticPageCrawler(
        db_session,
        LocalContentStore(tmp_path / "html"),
        transport=httpx.MockTransport(handler),
        should_cancel=checkpoint,
    )
    if lease_lost:
        with pytest.raises(ExecutionOwnershipLost):
            await crawler.run(scan)
        db_session.rollback()
    else:
        await crawler.run(scan)
        assert scan.status == "cancelled"
    assert requested == ["/robots.txt"]
    assert db_session.scalar(select(func.count(ResourceSnapshot.id))) == 0
    assert db_session.scalar(select(func.count(StaticFetchAttempt.id))) == 0


@pytest.mark.asyncio
async def test_page_response_limit_remains_enforced_with_robots_bypass(
    db_session: Session, tmp_path: Path
) -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"content-type": "text/html"}, content=b"x" * 1000)

    scan = _scan(db_session, _config(respect_robots_txt=False, max_html_response_bytes=100))
    await StaticPageCrawler(
        db_session, LocalContentStore(tmp_path / "html"), transport=httpx.MockTransport(handler)
    ).run(scan)
    assert db_session.scalar(select(ResourceSnapshot)).error_type == "response_too_large"
