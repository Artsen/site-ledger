"""No-skip browser acceptance gate for a future released assessment policy.

Run on a complete backend checkout with installed Chromium. Use only the
local fixture; no provider calls or public-site navigation. Current static
policy versions intentionally cannot construct the required renderer.
"""

import argparse
import asyncio
import json
import sys
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

PAGE = b"""<!doctype html><html><body><main>
<h1>Assessment gate control</h1>
<script src="/assets/cart.js"></script>
<script src="/redirect-script"></script>
<iframe src="/redirect-frame"></iframe>
<img src="/checkout" alt="Denied fixture image">
<details><summary>Delivery details</summary><p>Fixture only</p></details>
<script>
window.fixtureDone = Promise.allSettled([
    fetch('/safe-resource'), fetch('/redirect-data'),
    fetch('/wp-login.php'), fetch('/product?rest_route=/fixture')
]);
document.querySelector('summary').addEventListener('click', () => {
    fetch('/after-probe').catch(() => {});
});
window.addEventListener('pagehide', () => {
    fetch('/cart?fixture=teardown', {keepalive:true}).catch(() => {});
});
</script></main></body></html>"""
REDIRECTS = {
    "/redirect-script": "/wp-login.php",
    "/redirect-frame": "/my-account/",
    "/redirect-data": "/product?add-to-cart%5B%5D=42",
    "/redirect-main": "/store/checkout/",
}


@contextmanager
def fixture_server():
    requests = []
    lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            with lock:
                requests.append(("GET", self.path))
            if self.path in REDIRECTS:
                self.send_response(302)
                self.send_header("Location", REDIRECTS[self.path])
                self.end_headers()
                return
            if self.path == "/page":
                body, mime = PAGE, "text/html; charset=utf-8"
            elif self.path == "/assets/cart.js":
                body, mime = b"window.fixtureAssetLoaded = true;", "application/javascript"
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
    from app.browser.capture import BrowserRenderer
    from app.browser.task_probe import MANIFEST_TYPE
    from app.crawler.public_assessment_scope import VERSION, exclusion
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
    with fixture_server() as (base, seen):

        async def control(page):
            await asyncio.wait_for(page.evaluate("window.fixtureDone"), timeout=5)
            return await page.evaluate("window.fixtureAssetLoaded === true")

        async with BrowserRenderer(config, base + "/page") as renderer:
            ordinary = await renderer.capture(base + "/page", after_ready=control)
            assert ordinary.status == 200 and ordinary.callback_result is True, (
                "Positive control failed: permitted page and asset must actually load"
            )
            assert {"rendered_dom", "viewport_screenshot"} <= {
                a.artifact_type for a in ordinary.artifacts
            }
            paths = {path for method, path in seen if method == "GET"}
            assert {
                "/page",
                "/assets/cart.js",
                "/safe-resource",
                "/redirect-script",
                "/redirect-data",
            } <= paths, "Positive control failed: permitted first hops must reach fixture"
            redirected = await renderer.capture(base + "/redirect-main")
            assert ("GET", "/redirect-main") in seen, "Main navigation redirect was not exercised"
            assert redirected.status != 200, "Excluded main redirect unexpectedly completed"
            probed = await renderer.capture(base + "/page", task_probe="native-disclosure-v1")
            artifacts = {a.artifact_type: a for a in probed.artifacts}
            assert probed.status == 200 and MANIFEST_TYPE in artifacts, "Probe baseline failed"
            manifest = json.loads(artifacts[MANIFEST_TYPE].content)
            assert manifest["state"] == "observed" and manifest["context_closed"] is True
            assert manifest["outcome"] == "disclosure_opened_and_closed"
        # Server receipt, not a browser event count, is the authority. Also check
        # the offline probe's otherwise-public action and any POST.
        denied = [
            (method, path)
            for method, path in seen
            if method != "GET"
            or path == "/after-probe"
            or exclusion(base + path, policy=VERSION) is not None
        ]
        assert not denied, f"Denied fixture requests reached the server: {denied}"
        print(
            json.dumps(
                dict(
                    policy=policy,
                    permitted_requests=len(seen),
                    denied_requests=0,
                    probe_outcome=manifest["outcome"],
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
