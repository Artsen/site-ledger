"""No-skip frozen-policy gate against a disposable loopback origin."""

import argparse
import asyncio
import json
import sys
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

PAGE = b"""<!doctype html><html><body><main>
<h1>Assessment gate control</h1>
<script src="/assets/cart.js"></script>
<script src="/permitted-script"></script>
<script src="/redirect-script"></script>
<iframe src="/redirect-frame"></iframe>
<iframe id="allowed" src="/permitted-frame"></iframe>
<img src="/checkout" alt="Denied fixture image">
<details><summary>Delivery details</summary><p>Fixture only</p></details>
<script>
window.fixtureDone = Promise.allSettled([
    fetch('/safe-resource'), fetch('/redirect-data'), fetch('/redirect-outside'),
    fetch('/permitted-data').then(r=>r.text()).then(t=>window.dataOK=t==='allowed data'),
    fetch('/%63art/display'), fetch('/%6dy-account/profile'),
    fetch('/wp-login.php'), fetch('/product?rest_route=/fixture'),
    fetch('/pay-a-bill/'), fetch('/public/PAY_A_BILL.HTML'),
    fetch('/public?pay-for-order=true'), fetch('/redirect-billing'),
    fetch('/hvac-financing/'),
    fetch('/method-marker', {method:'POST', body:'synthetic'})
]);
document.querySelector('summary').addEventListener('click', () => {
    console.log('fixture-probe-attempt');
    fetch('/after-probe').then(() => console.log('fixture-probe-delivered'),
        () => console.log('fixture-probe-rejected'));
});
window.addEventListener('pagehide', () => {
    console.log('fixture-close-attempt');
    window.closeAttempt = Promise.allSettled([fetch('/teardown-marker', {keepalive:true}),
        fetch('/cart?fixture=teardown', {keepalive:true})]);
});
</script></main></body></html>"""
REDIRECTS = {
    "/permitted-main": "/permitted-main-next",
    "/permitted-main-next": "/page",
    "/permitted-script": "/assets/loaded.js",
    "/permitted-data": "/data/result",
    "/permitted-frame": "/frames/allowed",
    "/redirect-script": "/wp-login.php",
    "/redirect-frame": "/frame-hop",
    "/frame-hop": "/my-account/",
    "/redirect-data": "/data-hop",
    "/data-hop": "/product?add-to-cart%5B%5D=42",
    "/redirect-main": "/store/checkout/",
    "/redirect-billing": "/billing-portal/",
}


@contextmanager
def fixture_server(other_origin=None):
    redirects = dict(REDIRECTS)
    if other_origin:
        redirects["/redirect-outside"] = other_origin + "/outside-marker"
    requests = []
    lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            with lock:
                requests.append(("GET", self.path))
            if self.path in redirects:
                self.send_response(302)
                self.send_header("Location", redirects[self.path])
                self.end_headers()
                return
            if self.path == "/page":
                body, mime = PAGE, "text/html; charset=utf-8"
            elif self.path == "/assets/cart.js":
                body, mime = b"window.fixtureAssetLoaded = true;", "application/javascript"
            elif self.path == "/assets/loaded.js":
                body, mime = b"window.redirectAssetLoaded = true;", "application/javascript"
            elif self.path == "/data/result":
                body, mime = b"allowed data", "text/plain"
            elif self.path == "/frames/allowed":
                body, mime = b"<title>Permitted frame</title>", "text/html"
            else:
                body, mime = b"fixture", "text/plain; charset=utf-8"
            self.send_response(200)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):  # noqa: N802
            with lock:
                requests.append(("POST", self.path))
            self.send_error(405)

        def log_message(self, *_args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}", requests
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


async def run(policy):
    from playwright.async_api import BrowserContext

    from app.browser.assessment_network import FrozenBrowserNetwork
    from app.browser.capture import BrowserRenderer
    from app.browser.task_probe import MANIFEST_TYPE
    from app.crawler.public_assessment_scope import BROWSER_VERSION, exclusion
    from app.crawler.scope import ScopeConfig

    # Test-only private-network option, like the existing real probe gate.
    config = ScopeConfig(
        public_assessment_policy=policy,
        allowed_host_patterns=["127.0.0.1"],
        allow_private_networks=True,
        max_redirects=5,
        render_mode="starting_page",
        render_capture_full_page=False,
    )
    with fixture_server() as (outside, other_seen), fixture_server(outside) as (base, seen):
        import httpx

        async with httpx.AsyncClient(trust_env=False) as direct:
            assert (await direct.get(outside + "/control")).status_code == 200

        async def control(page):
            await asyncio.wait_for(page.evaluate("window.fixtureDone"), timeout=5)
            return await page.evaluate("""() => window.fixtureAssetLoaded === true
                && window.redirectAssetLoaded === true && window.dataOK === true
                && document.querySelector('#allowed').contentDocument.title==='Permitted frame'""")

        async with BrowserRenderer(config, base + "/page") as renderer:
            ordinary = await renderer.capture(base + "/permitted-main", after_ready=control)
            assert ordinary.status == 200 and ordinary.callback_result is True, (
                "Positive control failed: permitted page and asset must actually load"
            )
            assert {"rendered_dom", "viewport_screenshot"} <= {
                a.artifact_type for a in ordinary.artifacts
            }
            assert ordinary.final_url == base + "/page"
            reasons = {r.get("policy_reason") for r in ordinary.network if r["blocked_by_policy"]}
            assert {
                "assessment_account_path",
                "assessment_commerce_path",
                "assessment_action_query",
            } <= reasons
            attempted = {r["redacted_url"] for r in ordinary.network if r["blocked_by_policy"]}
            assert all(
                base + path in attempted
                for path in [
                    "/redirect-script",
                    "/frame-hop",
                    "/data-hop",
                    "/%63art/display",
                    "/%6dy-account/profile",
                    "/method-marker",
                    "/checkout",
                    "/wp-login.php",
                    "/pay-a-bill/",
                    "/public/PAY_A_BILL.HTML",
                    "/redirect-billing",
                ]
            )
            denied_query_paths = {
                row["redacted_url"].partition("?")[0]
                for row in ordinary.network
                if row["blocked_by_policy"]
                and row.get("policy_reason") == "assessment_action_query"
            }
            assert {base + "/product", base + "/public"} <= denied_query_paths
            assert any(
                row.get("policy_reason") == "unsafe_method"
                and row["method"] == "POST"
                and row["redacted_url"] == base + "/method-marker"
                for row in ordinary.network
            )
            paths = {path for method, path in seen if method == "GET"}
            assert {
                "/page",
                "/assets/cart.js",
                "/safe-resource",
                "/redirect-script",
                "/redirect-data",
                "/redirect-outside",
                "/redirect-frame",
                "/frame-hop",
                "/data-hop",
                "/permitted-main",
                "/permitted-main-next",
                "/permitted-script",
                "/assets/loaded.js",
                "/permitted-data",
                "/data/result",
                "/permitted-frame",
                "/frames/allowed",
                "/hvac-financing/",
                "/redirect-billing",
            } <= paths, "Positive control failed: permitted first hops must reach fixture"
            redirected = await renderer.capture(base + "/redirect-main")
            assert ("GET", "/redirect-main") in seen, "Main navigation redirect was not exercised"
            assert redirected.status != 200, "Excluded main redirect unexpectedly completed"
            markers: list[str] = []
            close_outcomes: list[list[str]] = []
            original_new = BrowserContext.new_page
            original_close = BrowserContext.close

            async def observe_page(context):
                page = await original_new(context)
                page.on("console", lambda message: markers.append(message.text))
                return page

            async def exercise_close(context, **kwargs):
                # Chromium need not fire unload on an automation close. Invoke
                # the fixture's lifecycle handler at the real close boundary and
                # observe both attempted fetches settle before closing normally.
                for page in context.pages:
                    if page.url == base + "/page":
                        outcomes = await page.evaluate("""async () => {
                            window.dispatchEvent(new PageTransitionEvent('pagehide'));
                            return (await window.closeAttempt).map(r=>r.status);
                        }""")
                        close_outcomes.append(outcomes)
                await original_close(context, **kwargs)

            with (
                patch.object(BrowserContext, "new_page", observe_page),
                patch.object(BrowserContext, "close", exercise_close),
            ):
                probed = await renderer.capture(base + "/page", task_probe="native-disclosure-v1")
                closed = await renderer.capture(base + "/page", after_ready=control)

                async def fail_after_load(page):
                    assert await control(page)
                    raise RuntimeError("fixture capture failure")

                failed = await renderer.capture(base + "/page", after_ready=fail_after_load)
                assert failed.state == "failed" and failed.error_type == "RuntimeError"
                entered = asyncio.Event()

                async def wait_after_load(page):
                    assert await control(page)
                    entered.set()
                    await asyncio.Event().wait()

                interrupted = asyncio.create_task(
                    renderer.capture(base + "/page", after_ready=wait_after_load)
                )
                try:
                    await asyncio.wait_for(entered.wait(), timeout=10)
                finally:
                    interrupted.cancel()
                    outcome = await asyncio.gather(interrupted, return_exceptions=True)
                assert isinstance(outcome[0], asyncio.CancelledError)

                original_stop = FrozenBrowserNetwork.stop

                async def stop_error(network):
                    await original_stop(network)
                    raise RuntimeError("fixture transport cleanup error")

                with patch.object(FrozenBrowserNetwork, "stop", stop_error):
                    failed_stop = await renderer.capture(base + "/page", after_ready=control)
                assert failed_stop.state == "failed"
                assert failed_stop.error_type == "assessment_network_close_failed"

                async def close_error(context, **kwargs):
                    await exercise_close(context, **kwargs)
                    raise RuntimeError("fixture close acknowledgement lost")

                with patch.object(BrowserContext, "close", close_error):
                    failed_close = await renderer.capture(base + "/page", after_ready=control)
                assert failed_close.state == "failed"
                assert failed_close.error_type == "assessment_context_close_failed"

            malformed = await renderer.capture("http://127.0.0.1:invalid/fixture")
            assert malformed.state == "failed" and renderer.browser.contexts == []
            assert closed.status == 200 and closed.callback_result is True
            assert markers.count("fixture-close-attempt") == 6, markers
            assert close_outcomes == [["rejected", "rejected"]] * 6, close_outcomes
            assert "fixture-probe-attempt" in markers and "fixture-probe-rejected" in markers, (
                markers
            )
            assert "fixture-probe-delivered" not in markers
            artifacts = {a.artifact_type: a for a in probed.artifacts}
            assert probed.status == 200 and MANIFEST_TYPE in artifacts, "Probe baseline failed"
            manifest = json.loads(artifacts[MANIFEST_TYPE].content)
            assert manifest["state"] == "observed" and manifest["context_closed"] is True
            assert manifest["outcome"] == "disclosure_opened_and_closed"
        # Server receipt, not a browser event count, is the authority. Also check
        # the offline probe's otherwise-public action and any POST.
        # Independent endpoint oracle also catches a regression in the classifier itself.
        forbidden = {
            "/after-probe",
            "/teardown-marker",
            "/method-marker",
            "/cart?fixture=teardown",
            "/my-account/",
            "/store/checkout/",
            "/checkout",
            "/wp-login.php",
            "/%63art/display",
            "/%6dy-account/profile",
            "/product?rest_route=/fixture",
            "/product?add-to-cart%5B%5D=42",
            "/pay-a-bill/",
            "/public/PAY_A_BILL.HTML",
            "/public?pay-for-order=true",
            "/billing-portal/",
        }
        denied = [
            (method, path)
            for method, path in seen
            if method != "GET"
            or path in forbidden
            or exclusion(base + path, policy=BROWSER_VERSION) is not None
        ]
        assert any(
            row.get("policy_reason") == "assessment_outside_scope"
            and row["redacted_url"] == base + "/redirect-outside"
            for row in ordinary.network
        )
        assert other_seen == [("GET", "/control")], other_seen
        assert not denied, f"Denied fixture requests reached the server: {denied}"
        print(
            json.dumps(
                dict(
                    policy=policy,
                    permitted_requests=len(seen),
                    denied_requests=len(denied),
                    payment_query_attempt_blocked=base + "/public" in denied_query_paths,
                    probe_outcome=manifest["outcome"],
                    permitted_final_document=ordinary.final_url == base + "/page",
                    permitted_redirected_asset_frame_data=True,
                    denied_reasons=sorted(reasons),
                    probe_attempt_observed=True,
                    verified_closures=[
                        "capture",
                        "probe",
                        "failure",
                        "cancellation",
                        "transport_close_error",
                        "context_close_error",
                    ],
                    invalid_setup_context_released=True,
                ),
                sort_keys=True,
            )
        )


def main():
    root = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root))
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--policy", required=True, help="Actual candidate full browser policy version"
    )
    args = parser.parse_args()
    asyncio.run(run(args.policy))


if __name__ == "__main__":
    main()
