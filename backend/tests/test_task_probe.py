"""Real Chromium with synthetic in-memory documents; no external traffic."""

from __future__ import annotations

import asyncio
import os
from hashlib import sha256

import pytest
from playwright.async_api import async_playwright

from app.browser.task_probe import IMAGE_TYPES, MODES, probe_page


def run(html, mode, *, viewport=(1440, 900), max_bytes=2_000_000, break_freeze=False):
    async def trial():
        url = "about:blank"
        requests = []
        async with async_playwright() as runtime:
            options = dict(headless=True, args=["--no-proxy-server"])
            if os.environ.get("TASK_PROBE_CHROMIUM"):
                options["executable_path"] = os.environ["TASK_PROBE_CHROMIUM"]
            browser = await runtime.chromium.launch(**options)
            try:
                context = await browser.new_context(
                    viewport=dict(zip(("width", "height"), viewport, strict=True)),
                    service_workers="block",
                    accept_downloads=False,
                )
                page = await context.new_page()

                async def route_fixture(route):
                    request = route.request
                    requests.append((request.method, request.url))
                    await route.abort("blockedbyclient")

                await context.route("**/*", route_fixture)
                await page.set_content(html)
                await page.wait_for_load_state("load")
                await page.wait_for_timeout(100)
                cdp = await context.new_cdp_session(page)

                class BrokenCDP:
                    async def send(self, *_args):
                        raise RuntimeError("fixture isolation failure")

                result = await probe_page(
                    page,
                    BrokenCDP() if break_freeze else cdp,
                    mode,
                    max_screenshot_bytes=max_bytes,
                    expected_url=url,
                )
                await page.wait_for_timeout(100)
                return result, await page.locator("details[open]").count(), requests
            finally:
                await browser.close()

    return asyncio.run(trial())


def verify_images(result, viewport):
    assert [image.artifact_type for image in result.images] == list(IMAGE_TYPES)
    for step, image in zip(result.manifest["steps"], result.images, strict=True):
        assert step["image"]["sha256"] == sha256(image.content).hexdigest()
        assert step["image"]["raw_byte_size"] == len(image.content)
        assert (image.width, image.height) == viewport
    assert result.manifest["same_document"] is True
    assert result.manifest["network_mode"] == "offline_after_baseline"


@pytest.mark.parametrize("viewport", [(1440, 900), (390, 844)])
def test_native_disclosure_open_and_recover_with_real_browser(viewport):
    html = """<main><details style='font-size:24px'><summary>Shipping details</summary>
    <p>Collect in store or arrange delivery.</p></details>
    <details><summary>Another disclosure</summary><p>Other content</p></details></main>
    <script>document.querySelector('summary').addEventListener('click', () => {
      fetch('https://fixture.invalid/would-write-get').catch(()=>{});
      fetch('https://fixture.invalid/would-write-post', {method:'POST',body:'fixture'})
        .catch(()=>{});
    });</script>"""
    result, open_count, requests = run(html, MODES[1], viewport=viewport)
    assert result.manifest["state"] == "observed"
    assert result.manifest["outcome"] == "disclosure_opened_and_closed"
    assert [step["open"] for step in result.manifest["steps"]] == [False, True, False]
    assert open_count == 0
    # The in-memory fixture has no network server; this is not a network-isolation proof.
    assert all("fixture.invalid" in path for _, path in requests)
    verify_images(result, viewport)
    assert result.images[0].content != result.images[1].content


def test_keyboard_focus_moves_and_returns_without_activation():
    html = """<main><button autofocus type='button'>First</button>
    <a href='/would-navigate'>Next</a></main>
    <script>
    document.querySelector('button').addEventListener('click',()=>fetch('/would-click'));
    </script>"""
    result, _, requests = run(html, MODES[0])
    assert result.manifest["outcome"] == "focus_moved_and_returned"
    assert result.manifest["state"] == "observed"
    assert [step["tag"] for step in result.manifest["steps"]] == ["button", "a", "button"]
    assert not any("would-" in path for _, path in requests)
    verify_images(result, (1440, 900))


def test_prevented_disclosure_is_partial_not_success():
    result, open_count, _ = run(
        """<details><summary>More</summary><p>Hidden</p></details>
        <script>document.querySelector('summary').onclick=e=>e.preventDefault();</script>""",
        MODES[1],
    )
    assert open_count == 0
    assert result.manifest["state"] == "partial"
    assert result.manifest["outcome"] == "disclosure_did_not_open"
    assert len(result.images) == 2


def test_missing_eligible_disclosure_and_form_control_are_not_activated():
    result, open_count, requests = run(
        """<form action='/would-submit'><details><summary>Form</summary></details>
        <button>Submit</button></form><details open><summary>Already open</summary></details>""",
        MODES[1],
    )
    assert result.manifest["state"] == "not_applicable"
    assert not result.manifest["steps"]
    assert open_count == 1
    assert not any("would-" in path for _, path in requests)


def test_network_isolation_failure_stops_before_action():
    result, open_count, _ = run(
        "<details><summary>More</summary><p>Hidden</p></details>", MODES[1], break_freeze=True
    )
    assert result.manifest["state"] == "unavailable"
    assert result.manifest["stop_reason"] == "network_isolation_failed"
    assert open_count == 0
    assert not result.images


def test_missing_screenshots_remain_partial():
    result, open_count, _ = run(
        "<details><summary>More</summary><p>Hidden</p></details>", MODES[1], max_bytes=1
    )
    assert result.manifest["state"] == "partial"
    assert result.manifest["outcome"] == "disclosure_opened_and_closed"
    assert open_count == 0
    assert not result.images
    assert all(step["image_gap"] == "byte_limit" for step in result.manifest["steps"])


def test_changed_document_identity_discards_probe_images():
    html = """<details><summary>More</summary><p>Hidden</p></details>
    <script>document.querySelector('summary').onclick=()=>{location.hash='changed'};</script>"""
    result, _, _ = run(html, MODES[1])
    assert result.manifest["state"] == "partial"
    assert result.manifest["same_document"] is False
    assert result.manifest["outcome"] is None
    assert not result.images
    assert all(step["image"] is None for step in result.manifest["steps"])
