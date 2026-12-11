"""Explicit collection policy for passive visits to a retail site."""

import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from app.browser.capture import BrowserRenderer
from app.config import get_settings
from app.crawler.safe_fetch import FetchLimits, SafeHttpFetcher
from app.crawler.scope import ScopeConfig
from app.crawler.security import UnsafeDestinationError, validate_destination_url


def test_configured_actions_are_excluded_and_browsing_is_allowed(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "collection_blocked_query_keys", frozenset({"add-to-cart"}))
    monkeypatch.setattr(settings, "collection_blocked_path_segments", frozenset({"checkout"}))
    for url in (
        "https://shop.example/product/?add-to-cart=1",
        "https://shop.example/?ADD_TO_CART=1",
        "https://shop.example/store/checkout/",
        "https://shop.example/checkout.php",
    ):
        with pytest.raises(UnsafeDestinationError, match="excluded by collection policy"):
            validate_destination_url(url)
    for url in ("https://shop.example/browse?sort=price", "https://shop.example/photo.jpg?w=320"):
        assert validate_destination_url(url)[0].hostname == "shop.example"


@pytest.mark.asyncio
async def test_static_and_browser_do_not_send_excluded_get_requests(monkeypatch):
    monkeypatch.setattr(get_settings(), "collection_blocked_query_keys", frozenset({"add-to-cart"}))
    received: list[str] = []

    class Fixture(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            received.append(self.path)
            body = (
                b'<img src="/photo.png?v=1"><img src="/product/?add-to-cart=fixture">'
                if self.path == "/"
                else b"fixture"
            )
            self.send_response(200)
            self.send_header("Content-Type", "text/html" if self.path == "/" else "text/plain")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Fixture)
    runner = threading.Thread(target=server.serve_forever, daemon=True)
    runner.start()
    root = f"http://127.0.0.1:{server.server_port}/"
    try:
        fetcher = SafeHttpFetcher(FetchLimits(5, 1024, 0, "local-fixture", True))
        assert (await fetcher.get(root)).http_status == 200
        with pytest.raises(UnsafeDestinationError, match="excluded by collection policy"):
            await fetcher.get(root + "product/?add-to-cart=fixture")
        scope = ScopeConfig(allowed_host_patterns=["127.0.0.1"], allow_private_networks=True)
        async with BrowserRenderer(scope, root) as renderer:
            assert (await renderer.capture(root)).status == 200
        assert received.count("/") == 2
        assert "/photo.png?v=1" in received
        assert "/product/?add-to-cart=fixture" not in received
    finally:
        server.shutdown()
        server.server_close()
        runner.join()
