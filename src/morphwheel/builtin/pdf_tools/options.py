"""The options both PDF tools read from ``ctx.options``: numbers, kept within limits."""

from __future__ import annotations

from collections.abc import Mapping

JPEG_QUALITY = 90


def jpeg_quality(options: Mapping[str, object]) -> int:
    """The JPG quality setting, for images that are stored or written as JPEG."""
    return clamped(options.get("jpeg_quality"), JPEG_QUALITY, (1, 100))


def clamped(value: object, default: int, limits: tuple[int, int]) -> int:
    """``value`` within ``limits`` when it is a whole number; otherwise ``default``."""
    if not isinstance(value, int) or isinstance(value, bool):
        return default
    return min(max(value, limits[0]), limits[1])
