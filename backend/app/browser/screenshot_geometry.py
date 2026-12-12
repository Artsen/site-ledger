"""Bound screenshot capture and derive physical dimensions from the PNG itself."""

from __future__ import annotations

import math
import struct
import zlib
from dataclasses import dataclass
from typing import Any

# Independent of the compressed byte limit; prevents huge, highly compressible images.
MAX_PIXELS = 50_000_000
MAX_FULL_WIDTH_CSS = 3840
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


class ScreenshotGeometryError(ValueError):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class Screenshot:
    content: bytes
    width: int
    height: int


def png_dimensions(raw: bytes) -> tuple[int, int]:
    """Validate chunk framing/CRC and dimensions, not decompressed pixel contents."""
    if len(raw) < 45 or raw[:8] != PNG_SIGNATURE or raw[8:16] != b"\x00\x00\x00\x0dIHDR":
        raise ScreenshotGeometryError("invalid_png")
    width, height = struct.unpack_from(">II", raw, 16)
    if width == 0 or height == 0 or width * height > MAX_PIXELS:
        raise ScreenshotGeometryError("screenshot_pixel_limit")
    view = memoryview(raw)
    offset = 8
    chunks = 0
    data_seen = False
    while offset + 12 <= len(raw):
        length, kind = struct.unpack_from(">I4s", raw, offset)
        end = offset + 8 + length
        chunks += 1
        if end + 4 > len(raw) or chunks > 8192:
            break
        if zlib.crc32(view[offset + 4 : end]) != struct.unpack_from(">I", raw, end)[0]:
            break
        if kind == b"IHDR" and offset != 8:
            break
        if kind == b"IDAT" and length:
            data_seen = True
        if kind == b"IEND":
            if length == 0 and data_seen and end + 4 == len(raw):
                return width, height
            break
        offset = end + 4
    raise ScreenshotGeometryError("invalid_png")


async def capture_screenshot(
    page: Any,
    *,
    viewport_width: int,
    viewport_height: int,
    device_scale_factor: float,
    max_bytes: int,
    max_full_page_height: int,
    full_page: bool = False,
) -> Screenshot:
    """Use DOM geometry only as preflight; accept bounded layout changes during capture."""
    scale = device_scale_factor
    css_width, css_height = viewport_width, viewport_height
    if full_page:
        measured = await page.evaluate("""() => [
            Math.max(document.body.scrollWidth, document.documentElement.scrollWidth, innerWidth),
            Math.max(document.body.scrollHeight, document.documentElement.scrollHeight, innerHeight)
        ]""")
        css_width, css_height = measured
        if css_height > max_full_page_height:
            raise ScreenshotGeometryError("full_page_height_exceeded")
        if css_width > MAX_FULL_WIDTH_CSS:
            raise ScreenshotGeometryError("full_page_width_exceeded")
    if math.ceil(css_width * scale) * math.ceil(css_height * scale) > MAX_PIXELS:
        raise ScreenshotGeometryError("screenshot_pixel_limit")
    raw = await page.screenshot(
        type="png", full_page=full_page, animations="disabled", caret="hide", scale="device"
    )
    if len(raw) > max_bytes:
        raise ScreenshotGeometryError("artifact_too_large")
    width, height = png_dimensions(raw)
    # Chromium may round fractional device scales. Keep CSS geometry separate.
    min_width, min_height = math.floor(viewport_width * scale), math.floor(viewport_height * scale)
    if full_page:
        if height > math.ceil(max_full_page_height * scale):
            raise ScreenshotGeometryError("full_page_height_exceeded")
        if width > math.ceil(MAX_FULL_WIDTH_CSS * scale):
            raise ScreenshotGeometryError("full_page_width_exceeded")
        if width < min_width or height < min_height:
            raise ScreenshotGeometryError("screenshot_geometry_mismatch")
    elif not (
        min_width <= width <= math.ceil(viewport_width * scale)
        and min_height <= height <= math.ceil(viewport_height * scale)
    ):
        raise ScreenshotGeometryError("screenshot_geometry_mismatch")
    return Screenshot(raw, width, height)
