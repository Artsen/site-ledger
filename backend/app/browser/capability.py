from __future__ import annotations

import importlib.metadata
from pathlib import Path
from typing import Any

from app.browser.assessment_network import LAUNCH_ARGS
from app.browser.config import BROWSER_POLICY_VERSION
from app.browser.task_probe import MODES as TASK_PROBE_MODES
from app.browser.task_probe_fence import FENCE_VERSION
from app.browser.task_probe_scope import SCOPE_VERSION
from app.crawler.public_assessment_scope import browser_contract


def worker_browser_capability() -> dict[str, Any]:
    try:
        from playwright.sync_api import sync_playwright

        version = importlib.metadata.version("playwright")
        with sync_playwright() as runtime:
            executable = Path(runtime.chromium.executable_path)
            result: dict[str, Any] = {
                "engine": "chromium",
                "playwright_version": version,
                "chromium_installed": executable.is_file(),
                "browser_policy_version": BROWSER_POLICY_VERSION,
                "task_probe_modes": list(TASK_PROBE_MODES),
                "task_probe_scope_version": SCOPE_VERSION,
                "task_probe_fence_version": FENCE_VERSION,
            }
            if executable.is_file():
                browser = runtime.chromium.launch(headless=True)
                result["browser_version"] = browser.version
                browser.close()
                # Keep ordinary capability independent of optional frozen CDP support.
                try:
                    frozen = runtime.chromium.launch(headless=True, args=LAUNCH_ARGS)
                    try:
                        context = frozen.new_context(offline=True, service_workers="block")
                        cdp = context.new_cdp_session(context.new_page())
                        cdp.send("Fetch.enable", {"patterns": [{"urlPattern": "http*"}]})
                        cdp.send("Page.getFrameTree")
                        context.close()
                        result["public_assessment"] = browser_contract()
                    finally:
                        frozen.close()
                except Exception as exc:
                    result["assessment_error"] = type(exc).__name__
            return result
    except Exception as exc:
        return {"engine": "chromium", "chromium_installed": False, "error": type(exc).__name__}
