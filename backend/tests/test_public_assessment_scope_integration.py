"""Candidate static scope only; fixture transport never opens a public connection."""

import httpx
import pytest

from app.crawler.public_assessment_scope import LEGACY_VERSION, VERSION
from app.crawler.safe_fetch import FetchLimits, RedirectFailureError, SafeHttpFetcher
from app.crawler.scope import ScopeConfig, ScopeEngine
from app.schemas.scans import ScopeConfigPayload

ROOT = "https://fixture.example.org/"


def test_frozen_scope_and_legacy_config():
    ordinary = ScopeConfig()
    assert "public_assessment_policy" not in ordinary.to_dict()
    assert ScopeEngine(ordinary, ROOT).evaluate(ROOT + "my-account").in_scope
    config = ScopeConfig(
        public_assessment_policy=VERSION, render_mode="none", drop_query_parameters=["add-to-cart"]
    )
    assert ScopeConfig.from_dict(config.to_dict()).to_dict() == config.to_dict()
    scope = ScopeEngine(config, ROOT)
    assert (
        scope.evaluate("product?add-to-cart=42", ROOT).exclusion_reason == "assessment_action_query"
    )
    assert not scope.evaluate("/shop/%6dy-account", ROOT).in_scope
    assert scope.evaluate("/product-category/parts", ROOT).in_scope
    with pytest.raises(ValueError):
        ScopeConfig(public_assessment_policy="unknown")
    with pytest.raises(ValueError):
        ScopeConfig(public_assessment_policy=VERSION, render_mode="all_eligible")
    with pytest.raises(ValueError):
        ScopeConfigPayload.model_validate({"public_assessment_policy": VERSION})


@pytest.mark.asyncio
async def test_fetch_checks_original_redirect_before_normalization():
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        if request.url.path == "/redirect":
            return httpx.Response(302, headers={"location": "/product?%61dd-to-cart=42"})
        return httpx.Response(200, text="fixture")

    async def normalize(url: str) -> tuple[bool, str | None, str | None, str | None]:
        return True, None, None, url.split("?", 1)[0]

    fetcher = SafeHttpFetcher(
        FetchLimits(
            5, 10000, 4, "fixture", allow_private_networks=True, public_assessment_policy=VERSION
        ),
        transport=httpx.MockTransport(handler),
        redirect_validator=normalize,
    )
    for path in ("my-account", "product?add-to-cart=9", "redirect"):
        with pytest.raises(RedirectFailureError):
            await fetcher.get(ROOT + path)
    assert seen == [ROOT + "redirect"]
    result = await fetcher.get(ROOT + "product")
    assert result.http_status == 200
    assert seen == [ROOT + "redirect", ROOT + "product"]


@pytest.mark.asyncio
async def test_frozen_policy_version_preserved_at_fetch_boundary():
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return httpx.Response(200, text="fixture")

    for policy in (LEGACY_VERSION, VERSION):
        config = ScopeConfig(public_assessment_policy=policy, render_mode="none")
        assert ScopeConfig.from_dict(config.to_dict()).public_assessment_policy == policy
        scope = ScopeEngine(config, ROOT)
        url = ROOT + "wp-login.php"
        fetcher = SafeHttpFetcher(
            FetchLimits(
                5, 10000, 4, "fixture", allow_private_networks=True, public_assessment_policy=policy
            ),
            transport=httpx.MockTransport(handler),
        )
        if policy == LEGACY_VERSION:
            assert scope.evaluate(url).in_scope
            assert (await fetcher.get(url)).http_status == 200
        else:
            assert scope.evaluate(url).exclusion_reason == "assessment_account_path"
            with pytest.raises(RedirectFailureError):
                await fetcher.get(url)
    assert seen == [ROOT + "wp-login.php"]
