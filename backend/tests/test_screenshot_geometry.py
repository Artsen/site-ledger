"""Disposable screenshot fixtures; no network or historical artifact changes."""

import struct
import zlib

import pytest

from app.browser.screenshot_geometry import (
    PNG_SIGNATURE,
    ScreenshotGeometryError,
    capture_screenshot,
    png_dimensions,
)


def chunk(kind: bytes, content: bytes) -> bytes:
    body = kind + content
    return struct.pack(">I", len(content)) + body + struct.pack(">I", zlib.crc32(body))


def png(width: int, height: int) -> bytes:
    header = struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0)
    pixels = zlib.compress((b"\0" * (width + 1)) * height)
    return PNG_SIGNATURE + chunk(b"IHDR", header) + chunk(b"IDAT", pixels) + chunk(b"IEND", b"")


class Page:
    def __init__(self, measured, raw):
        self.measured = measured
        self.raw = raw
        self.calls = []

    async def evaluate(self, _script):
        return self.measured

    async def screenshot(self, **kwargs):
        self.calls.append(kwargs)
        return self.raw


async def take(page, **changes):
    options = dict(viewport_width=390, viewport_height=844, device_scale_factor=1,
                   max_bytes=100_000, max_full_page_height=1500, full_page=True)
    return await capture_screenshot(page, **dict(options, **changes))


@pytest.mark.asyncio
async def test_actual_full_page_geometry_after_layout_shrink_or_growth():
    for actual in (1367, 1481):
        page = Page([390, 1424], png(390, actual))
        result = await take(page)
        assert (result.width, result.height) == (390, actual)
        assert result.content == page.raw
        assert page.calls[0]["scale"] == "device"


@pytest.mark.asyncio
async def test_scale_factor_is_physical_pixel_geometry():
    for full, height in ((False, 1688), (True, 2400)):
        result = await take(Page([390, 1200], png(780, height)),
                            device_scale_factor=2, full_page=full)
        assert (result.width, result.height) == (780, height)


@pytest.mark.asyncio
@pytest.mark.parametrize("measured,reason", [([390, 1501], "full_page_height_exceeded"),
                                            ([3841, 900], "full_page_width_exceeded"),
                                            ([3840, 20000], "screenshot_pixel_limit")])
async def test_preflight_stops_oversize_before_screenshot(measured, reason):
    page = Page(measured, b"")
    limit = 20000 if reason == "screenshot_pixel_limit" else 1500
    with pytest.raises(ScreenshotGeometryError, match=reason):
        await take(page, max_full_page_height=limit)
    assert page.calls == []


@pytest.mark.asyncio
async def test_actual_image_limits_after_layout_growth():
    for width, height, reason in ((390, 1501, "full_page_height_exceeded"),
                                  (3841, 900, "full_page_width_exceeded"),
                                  (390, 800, "screenshot_geometry_mismatch")):
        page = Page([390, 900], png(width, height))
        with pytest.raises(ScreenshotGeometryError, match=reason):
            await take(page)
        assert len(page.calls) == 1
    with pytest.raises(ScreenshotGeometryError, match="artifact_too_large"):
        await take(Page([390, 900], png(390, 900)), max_bytes=20)


@pytest.mark.asyncio
async def test_viewport_metadata_mismatch_refused():
    with pytest.raises(ScreenshotGeometryError, match="screenshot_geometry_mismatch"):
        await take(Page([390, 844], png(390, 845)), full_page=False)


def test_png_rejects_bad_framing_crc_missing_data_and_pixel_bomb():
    original = png(390, 844)
    assert png_dimensions(original) == (390, 844)
    for raw in (b"not png", original[:-1], original + b"extra",
                original[:33] + original[-12:], original[:20] + bytes([original[20] ^ 1]) + original[21:]):
        with pytest.raises(ScreenshotGeometryError):
            png_dimensions(raw)
    bomb = PNG_SIGNATURE + chunk(b"IHDR", struct.pack(">IIBBBBB", 50000, 50000, 8, 0, 0, 0, 0))
    bomb += chunk(b"IDAT", b"fixture") + chunk(b"IEND", b"")
    with pytest.raises(ScreenshotGeometryError, match="screenshot_pixel_limit"):
        png_dimensions(bomb)
