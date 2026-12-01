"""``ui.icon`` and ``tools/make_icon.py``: one geometry for the window icon, the ico and the SVG.

The mark (RD-58): a disc cut in two along its north-east diagonal, the halves slid apart, the
upper one white and the lower one dark, on a coral plate; the same drawing at every size. The
assets under ``assets/icon/`` (and the site's copies) are committed; the tests hold them to the
painter by structure (the sizes, the SVG text, colours at known points), never by pixel bytes,
which a different rasterizer could change.
"""

from __future__ import annotations

import math
from pathlib import Path

import pytest
from PIL import Image
from PySide6.QtGui import QColor, QImage

from morphwheel.ui.icon import (
    CUT_DEG,
    LOWER,
    PLATE,
    UPPER,
    Half,
    app_icon,
    half_centre,
    mark,
    render_app_icon,
    svg_document,
)

pytestmark = pytest.mark.usefixtures("qapp")

ROOT = Path(__file__).resolve().parents[2]
ASSETS = ROOT / "assets" / "icon"
SITE = ROOT / "site" / "assets"
ICO_SIZES = {16, 20, 24, 32, 40, 48, 64, 128, 256}


def inside(image: QImage, half: Half) -> QColor:
    point = half_centre(half)
    return image.pixelColor(int(point.x()), int(point.y()))


@pytest.mark.parametrize("size", [16, 20, 24, 32, 48, 256])
def test_one_disc_cut_on_the_diagonal_its_halves_slid_apart(size: int) -> None:
    m = mark(size)
    assert m.upper.r == m.lower.r
    assert m.upper.faces_deg == CUT_DEG + 90  # the round side up and to the left
    assert m.lower.faces_deg == CUT_DEG - 90
    # Slid along the cut, by the same amount, in opposite directions: the centres' midpoint is
    # the frame's centre, and the line between them is the cut.
    assert (m.upper.cx + m.lower.cx) / 2 == pytest.approx(m.centre)
    assert (m.upper.cy + m.lower.cy) / 2 == pytest.approx(m.centre)
    dx, dy = m.upper.cx - m.lower.cx, m.lower.cy - m.upper.cy
    assert dx > 0
    assert math.degrees(math.atan2(dy, dx)) == pytest.approx(CUT_DEG)
    inset, side, radius = m.plate
    for half in (m.upper, m.lower):  # both stay on the plate, with air around them
        reach = max(abs(half.cx - m.centre), abs(half.cy - m.centre)) + half.r
        assert reach < side / 2 - size * 0.04
    assert inset + side + inset == pytest.approx(size)
    assert radius == pytest.approx(size * 0.22)  # the same proportions at every size


@pytest.mark.parametrize("size", [16, 32, 256])
def test_the_mark_paints_the_plate_and_the_two_halves(size: int) -> None:
    m = mark(size)
    image = render_app_icon(size).toImage()
    assert image.size().width() == size
    assert image.pixelColor(0, 0).alpha() == 0  # air outside the plate's round corner
    assert inside(image, m.upper).name() == UPPER.lower()
    assert inside(image, m.lower).name() == LOWER.lower()
    assert image.pixelColor(size // 2, int(size * 0.1)).name() == PLATE.lower()  # the plate
    assert image.pixelColor(size // 2, size - 1 - int(size * 0.1)).name() == PLATE.lower()


def test_the_colours_hold_on_any_taskbar() -> None:
    """The plate is the icon's own background: the halves never meet the taskbar's colour."""
    from morphwheel.ui.theme import contrast

    assert contrast(QColor(UPPER), QColor(PLATE)) >= 3.0
    assert contrast(QColor(LOWER), QColor(PLATE)) >= 3.0
    assert contrast(QColor(PLATE), QColor("#1F1F1F")) >= 3.0  # a dark taskbar
    assert contrast(QColor(PLATE), QColor("#F3F3F3")) >= 2.5  # a light one


def test_the_window_icon_is_the_same_painter() -> None:
    icon = app_icon()
    assert not icon.isNull()
    assert inside(icon.pixmap(48, 48).toImage(), mark(48).upper) == QColor(UPPER)


def test_the_committed_assets_match_the_painter() -> None:
    svg = (ASSETS / "morphwheel.svg").read_text(encoding="utf-8")
    assert svg.replace("\r\n", "\n") == svg_document()
    assert svg.count("<path ") == 2
    assert svg.count("<rect ") == 1
    assert "Gradient" not in svg  # flat colours
    for colour in (PLATE, UPPER, LOWER):
        assert colour in svg
    m = mark(256)
    up, low = half_centre(m.upper), half_centre(m.lower)
    with Image.open(ASSETS / "morphwheel.ico") as ico:
        assert {w for w, _ in ico.info["sizes"]} == ICO_SIZES
        ico.size = (256, 256)
        ico.load()
        rgba = ico.convert("RGBA")
        assert rgba.getpixel((int(up.x()), int(up.y())))[:3] == (0xFF, 0xFF, 0xFF)
        assert rgba.getpixel((int(low.x()), int(low.y())))[:3] == (0x3A, 0x12, 0x0A)
    with Image.open(ASSETS / "morphwheel-256.png") as png:
        assert png.size == (256, 256)
        assert png.convert("RGBA").getpixel((0, 0))[3] == 0
        assert png.convert("RGBA").getpixel((128, 20))[:3] == (0xFF, 0x55, 0x33)


def test_the_site_carries_the_same_mark() -> None:
    """The site's copies (docs/website.md) are the assets, not an older mark."""
    site_svg = (SITE / "icon.svg").read_bytes().replace(b"\r\n", b"\n")
    assert site_svg == (ASSETS / "morphwheel.svg").read_bytes().replace(b"\r\n", b"\n")
    with Image.open(SITE / "icon-256.png") as a, Image.open(ASSETS / "morphwheel-256.png") as b:
        assert a.convert("RGBA").tobytes() == b.convert("RGBA").tobytes()


def test_the_tool_renders_the_same_files_in_memory() -> None:
    from make_icon import ICO_SIZES as TOOL_SIZES  # pyproject's pythonpath has tools/
    from make_icon import render_all

    assert set(TOOL_SIZES) == ICO_SIZES
    files = render_all()
    assert set(files) == {"morphwheel.ico", "morphwheel.svg", "morphwheel-256.png"}
    assert files["morphwheel.svg"].decode("utf-8") == svg_document()
