"""Explicit no-skip screenshot geometry gate using offline Chromium only."""

import argparse
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.browser.capture import BrowserRenderer, CaptureResult


async def run(executable):
    from playwright.async_api import async_playwright

    from app.crawler.scope import ScopeConfig

    results = []
    async with async_playwright() as runtime:
        launch = {"headless": True}
        if executable:
            launch["executable_path"] = executable
        browser = await runtime.chromium.launch(**launch)
        try:
            for scale in (1, 1.25, 2):
                config = ScopeConfig(
                    render_viewport_width=390,
                    render_viewport_height=844,
                    render_device_scale_factor=scale,
                    render_max_full_page_height=1500,
                    render_capture_full_page=True,
                )
                renderer = BrowserRenderer(config, "https://fixture.example.org/")
                context = await browser.new_context(
                    viewport={"width": 390, "height": 844},
                    device_scale_factor=scale,
                    offline=True,
                    service_workers="block",
                )
                try:
                    page = await context.new_page()
                    requests = []
                    page.on("request", lambda req: requests.append(req.url))
                    await page.set_content(
                        "<style>html,body{margin:0}main{height:1424px;background:#ecd}</style>"
                        "<main></main>"
                    )

                    class ChangingPage:
                        async def content(self):
                            return await page.content()

                        async def evaluate(self, script):
                            before = await page.evaluate(script)
                            assert before == [390, 1424], before
                            await page.locator("main").evaluate('(e)=>e.style.height="1367px"')
                            return before

                        async def screenshot(self, **kwargs):
                            return await page.screenshot(**kwargs)

                    result = CaptureResult()
                    warnings = []
                    await renderer._capture_artifacts(
                        ChangingPage(), result, lambda code, message: warnings.append((code, message))
                    )
                    images = {a.artifact_type: a for a in result.artifacts}
                    from app.browser.screenshot_geometry import png_dimensions

                    for kind in ("viewport_screenshot", "full_page_screenshot"):
                        image = images[kind]
                        assert png_dimensions(image.content) == (image.width, image.height)
                    assert not warnings and not requests, (warnings, requests)
                    full = images["full_page_screenshot"]
                    assert abs(full.height - 1367 * scale) <= 1
                    results.append(
                        dict(scale=scale, preflight_css_height=1424, settled_css_height=1367,
                             viewport=[images["viewport_screenshot"].width,
                                       images["viewport_screenshot"].height],
                             full=[full.width, full.height], requests=0)
                    )
                finally:
                    await context.close()
        finally:
            await browser.close()
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chromium")
    asyncio.run(run(parser.parse_args().chromium))
