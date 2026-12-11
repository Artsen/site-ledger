"""Bounded native customer-task probes in an existing Render Run context.

These probes deliberately test local, same-document behavior after loading.
They do not follow links, fill or submit forms, buy, or establish live task completion.
"""

from __future__ import annotations

import asyncio
import json
import struct
from contextlib import suppress
from dataclasses import dataclass, field
from hashlib import sha256
from typing import Any, cast

PROTOCOL = "task-probe-v1"
MODES = ("keyboard-focus-v1", "native-disclosure-v1", "native-variant-v1")
MANIFEST_TYPE = "task_probe_manifest"
IMAGE_TYPES = ("task_probe_before", "task_probe_action", "task_probe_recovery")
MAX_IMAGE_BYTES = 2_000_000
MAX_CANDIDATES = 12
STEP_TIMEOUT_MS = 2000


@dataclass
class ProbeImage:
    artifact_type: str
    content: bytes
    width: int
    height: int


@dataclass
class ProbeResult:
    manifest: dict[str, Any]
    images: list[ProbeImage] = field(default_factory=list)

    def encoded(self) -> bytes:
        return json.dumps(self.manifest, sort_keys=True, separators=(",", ":")).encode()


def _digest(url: str) -> str:
    return sha256(url.encode("utf-8", errors="replace")).hexdigest()


async def _same_document(page: Any, document: Any, url: str) -> bool:
    try:
        return page.url == url and bool(await page.evaluate("doc => document === doc", document))
    except Exception:
        return False


async def _focus(page: Any) -> dict[str, Any]:
    # No values, text, selectors containing personal data, or input contents.
    return cast(
        dict[str, Any],
        await page.evaluate("""() => {
        const el = document.activeElement;
        if (!el) return {tag: null, focus_visible: false, in_viewport: false};
        const r = el.getBoundingClientRect();
        const tag = el.localName;
        return {tag: /^[a-z0-9-]{1,40}$/.test(tag) ? tag : 'other',
            focus_visible: el.matches(':focus-visible'),
            in_viewport: r.width > 0 && r.height > 0 && r.right > 0 &&
                r.bottom > 0 && r.left < innerWidth && r.top < innerHeight};
    }"""),
    )


async def _snapshot(
    page: Any, result: ProbeResult, stage: str, observation: dict[str, Any], limit: int
) -> None:
    step = {"stage": stage, **observation, "image": None}
    result.manifest["steps"].append(step)
    try:
        raw = await page.screenshot(
            type="png", animations="disabled", caret="hide", scale="css", timeout=STEP_TIMEOUT_MS
        )
        if len(raw) > limit:
            step["image_gap"] = "byte_limit"
            return
        if len(raw) < 24 or raw[:8] != b"\x89PNG\r\n\x1a\n" or raw[12:16] != b"IHDR":
            step["image_gap"] = "invalid_png"
            return
        width, height = struct.unpack(">II", raw[16:24])
        viewport = page.viewport_size
        if not viewport or (width, height) != (viewport["width"], viewport["height"]):
            step["image_gap"] = "viewport_mismatch"
            return
        kind = "task_probe_" + stage
        result.images.append(ProbeImage(kind, raw, width, height))
        step["image"] = dict(
            artifact_type=kind,
            sha256=sha256(raw).hexdigest(),
            raw_byte_size=len(raw),
            width=width,
            height=height,
        )
    except Exception:
        step["image_gap"] = "capture_unavailable"


async def _keyboard(page: Any, document: Any, url: str, result: ProbeResult, limit: int) -> None:
    initial = await page.evaluate_handle("document.activeElement")
    try:
        await _snapshot(page, result, "before", await _focus(page), limit)
        if not await _same_document(page, document, url):
            result.manifest["stop_reason"] = "document_changed"
            return
        await page.keyboard.press("Tab")
        if not await _same_document(page, document, url):
            result.manifest["stop_reason"] = "document_changed"
            return
        changed = not bool(await page.evaluate("el => document.activeElement === el", initial))
        await _snapshot(
            page, result, "action", {**await _focus(page), "focus_changed": changed}, limit
        )
        if not await _same_document(page, document, url):
            result.manifest["stop_reason"] = "document_changed"
            return
        await page.keyboard.press("Shift+Tab")
        if not await _same_document(page, document, url):
            result.manifest["stop_reason"] = "document_changed"
            return
        returned = bool(await page.evaluate("el => document.activeElement === el", initial))
        await _snapshot(
            page, result, "recovery", {**await _focus(page), "focus_returned": returned}, limit
        )
        result.manifest.update(
            state="observed",
            outcome=(
                "focus_moved_and_returned"
                if changed and returned
                else "focus_moved_recovery_unconfirmed"
                if changed
                else "no_focus_movement_observed"
            ),
        )
    finally:
        await initial.dispose()


async def _disclosure(page: Any, document: Any, url: str, result: ProbeResult, limit: int) -> None:
    candidates = page.locator("details:not([open]) > summary:first-child")
    count = await candidates.count()
    result.manifest["candidate_count"] = count
    result.manifest["candidate_limit"] = MAX_CANDIDATES
    for i in range(min(count, MAX_CANDIDATES)):
        target = candidates.nth(i)
        if not await target.is_visible():
            continue
        # Freeze the actual node. A dynamic locator could select a different summary after opening.
        handle = await target.element_handle(timeout=STEP_TIMEOUT_MS)
        if handle is None:
            continue
        try:
            eligible = await handle.evaluate("""el => el.isConnected &&
                el.parentElement?.localName === 'details' && !el.parentElement.open &&
                !el.closest('form, [inert], [aria-disabled=true]')""")
            if not eligible:
                continue
            result.manifest["candidate_index"] = i
            await handle.focus()
            if not await _same_document(page, document, url) or not await handle.evaluate(
                "el => el.isConnected && document.activeElement === el && !el.parentElement.open"
            ):
                result.manifest["stop_reason"] = "target_changed"
                return
            await _snapshot(page, result, "before", {"open": False, **await _focus(page)}, limit)
            if not await _same_document(page, document, url) or not await handle.evaluate(
                "el => el.isConnected && document.activeElement === el && !el.parentElement.open"
            ):
                result.manifest["stop_reason"] = "target_changed"
                return
            await page.keyboard.press("Enter")
            if not await _same_document(page, document, url) or not await handle.evaluate(
                "el => el.isConnected"
            ):
                result.manifest["stop_reason"] = "target_changed"
                return
            opened = bool(await handle.evaluate("el => el.parentElement.open"))
            await _snapshot(page, result, "action", {"open": opened, **await _focus(page)}, limit)
            if not opened:
                result.manifest.update(
                    state="observed", outcome="disclosure_did_not_open", stop_reason="no_open_state"
                )
                return
            if not await _same_document(page, document, url) or not await handle.evaluate(
                "el => el.isConnected && document.activeElement === el && el.parentElement.open"
            ):
                result.manifest["stop_reason"] = "recovery_target_changed"
                return
            await page.keyboard.press("Enter")
            if not await _same_document(page, document, url) or not await handle.evaluate(
                "el => el.isConnected"
            ):
                result.manifest["stop_reason"] = "target_changed"
                return
            closed = not bool(await handle.evaluate("el => el.parentElement.open"))
            await _snapshot(
                page, result, "recovery", {"open": not closed, **await _focus(page)}, limit
            )
            result.manifest.update(
                state="observed",
                outcome="disclosure_opened_and_closed"
                if closed
                else "disclosure_recovery_unconfirmed",
            )
            return
        finally:
            await handle.dispose()
    result.manifest.update(
        state="not_applicable" if count <= MAX_CANDIDATES else "partial",
        stop_reason="no_eligible_closed_summary" if count <= MAX_CANDIDATES else "candidate_limit",
    )


# The probe uses the native selection API, not a click or arbitrary script.
# Capture only fixed booleans; option values and labels never enter the manifest.
_VARIANT_TARGET = """el => {
    if (!el.isConnected || el.localName !== 'select' || el.multiple || el.size > 1 ||
        el.matches(':disabled') ||
        el.closest('[inert], [hidden], [aria-disabled=true], [aria-hidden=true]') ||
        el.options.length < 2 || el.options.length > 100) return null;
    const hints = [el.id, el.name, el.getAttribute('aria-label'), el.title,
        ...Array.from(el.labels || []).slice(0, 4).map(l => (l.textContent || '').slice(0, 160))]
        .map(s => (s || '').slice(0, 160)).join(' ').replace(/[-_\\[\\].]+/g, ' ');
    const variantHint = /\\b(variant|size|sizes|colou?r|colou?rs|finish|material)\\b/i;
    const excludedHint =
        /\\b(country|address|payment|quantity|shipping|billing|account|password|age)\\b/i;
    if (!variantHint.test(hints) || excludedHint.test(hints)) return null;
    // Reject personal-data forms; product option controls commonly live in a form.
    const personalFields = 'input[type=email],input[type=tel],input[type=password],' +
        'textarea,input[autocomplete]';
    if (el.form && el.form.querySelector(personalFields)) return null;
    const eligible = o => o && !o.disabled && !o.hidden &&
        !o.closest('optgroup[disabled],optgroup[hidden]') && o.value !== '';
    const initial = el.selectedIndex;
    if (!eligible(el.options[initial])) return null;
    const next = Array.from(el.options).findIndex((o, i) =>
        i !== initial && eligible(o) && o.value !== el.options[initial].value);
    if (next < 0) return null;
    return {initial, next};
}"""


async def _probe_selected_variant(
    page: Any,
    document: Any,
    url: str,
    result: ProbeResult,
    limit: int,
    handle: Any,
    initial: int,
    other: int,
) -> None:
    # Keep node identities in the browser, never option values in Python.
    options = await handle.evaluate_handle(
        "el => ({nodes: Array.from(el.options), values: Array.from(el.options, o => o.value)})"
    )
    try:

        async def stable(index: int) -> bool:
            return await _same_document(page, document, url) and bool(
                await handle.evaluate(
                    """(el, arg) => el.isConnected && !el.multiple && !el.matches(':disabled') &&
                    !el.closest('[inert], [hidden], [aria-disabled=true], [aria-hidden=true]') &&
                    el.options.length === arg.options.nodes.length &&
                    arg.options.nodes.every((o,i) =>
                    el.options[i] === o && o.value === arg.options.values[i]) &&
                    el.selectedIndex === arg.index && !el.options[arg.initial].disabled &&
                    !el.options[arg.other].disabled &&
                    !el.options[arg.initial].closest('optgroup[disabled],optgroup[hidden]') &&
                    !el.options[arg.other].closest('optgroup[disabled],optgroup[hidden]') &&
                    !el.options[arg.initial].hidden && !el.options[arg.other].hidden &&
                    el.options[arg.initial].value !== '' && el.options[arg.other].value !== '' &&
                    el.options[arg.initial].value !== el.options[arg.other].value""",
                    {"options": options, "index": index, "initial": initial, "other": other},
                )
            )

        await handle.scroll_into_view_if_needed(timeout=STEP_TIMEOUT_MS)
        await handle.focus()
        if not await stable(initial) or not await handle.evaluate(
            "el => document.activeElement === el"
        ):
            result.manifest["stop_reason"] = "target_changed"
            return
        await _snapshot(page, result, "before", await _focus(page), limit)
        if not await stable(initial):
            result.manifest["stop_reason"] = "target_changed"
            return
        await handle.select_option(index=other, timeout=STEP_TIMEOUT_MS)
        if not await _same_document(page, document, url) or not await handle.evaluate(
            "el => el.isConnected"
        ):
            result.manifest["stop_reason"] = "target_changed"
            return
        changed = bool(await stable(other))
        # Do not call an ambiguous replacement or changed option list a failed selection.
        if not changed and not await stable(initial):
            result.manifest["stop_reason"] = "target_changed"
            return
        await _snapshot(
            page, result, "action", {**await _focus(page), "selection_changed": changed}, limit
        )
        if not changed:
            result.manifest.update(
                state="partial",
                outcome="variant_selection_not_observed",
                stop_reason="no_selection_change",
            )
            return
        if not await stable(other):
            result.manifest["stop_reason"] = "recovery_target_changed"
            return
        await handle.select_option(index=initial, timeout=STEP_TIMEOUT_MS)
        if not await _same_document(page, document, url) or not await handle.evaluate(
            "el => el.isConnected"
        ):
            result.manifest["stop_reason"] = "target_changed"
            return
        restored = bool(await stable(initial))
        if not restored and not await stable(other):
            result.manifest["stop_reason"] = "recovery_target_changed"
            return
        await _snapshot(
            page,
            result,
            "recovery",
            {**await _focus(page), "selection_restored": restored},
            limit,
        )
        result.manifest.update(
            state="observed",
            outcome="variant_selected_and_restored" if restored else "variant_recovery_unconfirmed",
        )
    finally:
        await options.dispose()


async def _variant(page: Any, document: Any, url: str, result: ProbeResult, limit: int) -> None:
    candidates = page.locator("select")
    count = await candidates.count()
    result.manifest.update(candidate_count=count, candidate_limit=MAX_CANDIDATES)
    for i in range(min(count, MAX_CANDIDATES)):
        target = candidates.nth(i)
        if not await target.is_visible():
            continue
        handle = await target.element_handle(timeout=STEP_TIMEOUT_MS)
        if handle is None:
            continue
        try:
            indices = await handle.evaluate(_VARIANT_TARGET)
            if indices is None:
                continue
            result.manifest["candidate_index"] = i
            await _probe_selected_variant(
                page, document, url, result, limit, handle, indices["initial"], indices["next"]
            )
            return
        finally:
            await handle.dispose()
    result.manifest.update(
        state="not_applicable" if count <= MAX_CANDIDATES else "partial",
        stop_reason="no_eligible_variant_select" if count <= MAX_CANDIDATES else "candidate_limit",
    )


async def probe_page(
    page: Any, cdp: Any, mode: str, *, max_screenshot_bytes: int, expected_url: str
) -> ProbeResult:
    """Run one allowlisted probe after baseline capture, using the same context.

    The renderer also fences its request route before invoking this function.
    If isolation setup fails, no input action is issued. Results are only local
    observations under offline conditions, never a live transaction result.
    """
    if mode not in MODES:
        raise ValueError("Unsupported task probe mode")
    result = ProbeResult(
        dict(
            protocol=PROTOCOL,
            mode=mode,
            state="partial",
            outcome=None,
            network_mode="not_frozen",
            initial_url_sha256=_digest(expected_url),
            same_document=False,
            steps=[],
        )
    )
    limit = min(max_screenshot_bytes, MAX_IMAGE_BYTES)
    try:
        if page.url != expected_url:
            result.manifest["stop_reason"] = "initial_document_changed"
            return result
        await page.context.set_offline(True)
        await cdp.send("Network.setBlockedURLs", {"urls": ["*"]})
        await cdp.send("Page.stopLoading", {})
        result.manifest["network_mode"] = "offline_after_baseline"
    except Exception:
        result.manifest.update(state="unavailable", stop_reason="network_isolation_failed")
        return result
    document = None
    try:
        document = await page.evaluate_handle("document")
        if not await _same_document(page, document, expected_url):
            result.manifest["stop_reason"] = "initial_document_changed"
            return result
        action = {MODES[0]: _keyboard, MODES[1]: _disclosure, MODES[2]: _variant}[mode]
        await asyncio.wait_for(action(page, document, expected_url, result, limit), timeout=12)
    except TimeoutError:
        result.manifest.update(state="partial", stop_reason="probe_timeout")
    except Exception:
        result.manifest.update(state="partial", stop_reason="probe_unavailable")
    finally:
        if document is not None:
            result.manifest["same_document"] = await _same_document(page, document, expected_url)
            with suppress(Exception):
                await document.dispose()
    if not result.manifest["same_document"]:
        result.manifest.update(state="partial", outcome=None, stop_reason="document_changed")
        # Do not retain images if a handler changed the document identity.
        result.images.clear()
        for step in result.manifest["steps"]:
            step["image"] = None
            step["image_gap"] = "document_identity_unconfirmed"
    if result.manifest["state"] == "observed" and (
        len(result.manifest["steps"]) != 3
        or any(step["image"] is None for step in result.manifest["steps"])
    ):
        result.manifest["state"] = "partial"
        result.manifest.setdefault("stop_reason", "incomplete_state_evidence")
    return result
