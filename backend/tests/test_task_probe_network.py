"""Real renderer isolation gate on a disposable loopback HTTP fixture.

Private-network access is enabled only in this direct renderer test. The
production task-probe API still requires public HTTPS Pages.
"""

import json
import threading
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from app.browser.capture import BrowserRenderer
from app.browser.task_probe import IMAGE_TYPES, MANIFEST_TYPE
from app.browser.task_probe_fence import FENCE_VERSION
from app.crawler.scope import ScopeConfig


class _Fixture(BaseHTTPRequestHandler):
    action_requests: list[tuple[str, str]] = []

    def do_GET(self) -> None:  # noqa: N802
        if self.path == "/page":
            body = b"""<!doctype html><html><body><main>
                <details><summary>Delivery details</summary><p>Fixture options</p></details>
                <label>Frame size<select name="variant-size">
                <option>Medium</option><option>Large</option></select></label>
                </main><script>
                const recordAttempt = () => {
                    fetch('/action-get').catch(() => {});
                    fetch('/action-post', {method:'POST',body:'fixture'}).catch(() => {});
                    navigator.sendBeacon('/action-beacon', 'fixture');
                };
                document.querySelector('summary').addEventListener('click', recordAttempt);
                document.querySelector('select').addEventListener('change', recordAttempt);
                </script></body></html>"""
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path.startswith("/action-"):
            type(self).action_requests.append(("GET", self.path))
        self.send_error(404)

    def do_POST(self) -> None:  # noqa: N802
        type(self).action_requests.append(("POST", self.path))
        self.send_error(404)

    def log_message(self, *_args: object) -> None:
        return None


@pytest.fixture
def fixture_server():
    _Fixture.action_requests = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Fixture)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/page"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["native-disclosure-v1", "native-variant-v1"])
async def test_real_renderer_probe_retains_baseline_and_blocks_fixture_action_requests(
    fixture_server: str,
    mode: str,
) -> None:
    config = ScopeConfig(
        allowed_host_patterns=["127.0.0.1"],
        allow_private_networks=True,
        max_redirects=0,
        render_mode="starting_page",
        render_capture_full_page=False,
        render_viewport_width=390,
        render_viewport_height=844,
    )
    async with BrowserRenderer(config, fixture_server) as renderer:
        ordinary = await renderer.capture(fixture_server)
        probed = await renderer.capture(fixture_server, task_probe=mode)
    assert ordinary.status == probed.status == 200
    assert {a.artifact_type for a in ordinary.artifacts} == {"rendered_dom", "viewport_screenshot"}
    artifacts = {a.artifact_type: a for a in probed.artifacts}
    assert set(artifacts) == {"rendered_dom", "viewport_screenshot", MANIFEST_TYPE, *IMAGE_TYPES}
    manifest = json.loads(artifacts[MANIFEST_TYPE].content)
    assert manifest["network_mode"] == "offline_after_baseline"
    assert manifest["request_fence_version"] == FENCE_VERSION
    assert manifest["context_closed"] is True
    assert manifest["state"] == "observed"
    if mode == "native-disclosure-v1":
        assert manifest["outcome"] == "disclosure_opened_and_closed"
        assert [step["open"] for step in manifest["steps"]] == [False, True, False]
    else:
        assert manifest["outcome"] == "variant_selected_and_restored"
        assert manifest["steps"][1]["selection_changed"] is True
        assert manifest["steps"][2]["selection_restored"] is True
    assert b"<details>" in artifacts["rendered_dom"].content
    assert artifacts["task_probe_before"].content != artifacts["task_probe_action"].content
    for step in manifest["steps"]:
        image = artifacts[step["image"]["artifact_type"]]
        assert sha256(image.content).hexdigest() == step["image"]["sha256"]
        assert (image.width, image.height) == (390, 844)
    assert _Fixture.action_requests == []
