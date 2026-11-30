"""``ui.icon`` and ``tools/make_icon.py``: one geometry for the window icon, the ico and the SVG.

The mark (RD-49): a dark disc, light slots, the north-east one lifted in the accent, a white hub;
four slots at taskbar sizes, eight above. The assets under ``assets/icon/`` (and the site's
copies) are committed; the tests hold them to the painter by structure (the sizes, the SVG text,
colours at known points), never by pixel bytes, which a different rasterizer could change.
"""

from __future__ import annotations

import itertools
import math
from pathlib import Path

import pytest
from PIL import Image
from PySide6.QtGui import QColor, QImage

from morphwheel.ui.icon import (
    ACCENT_FROM,
    ACCENT_TO,
    HUB,
    LIFT_DEG,
    SLOT,
    SMALL_UP_TO,
    app_icon,
    mark,
    render_app_icon,
    svg_document,
)

pytestmark = pytest.mark.usefixtures("qapp")

ROOT = Path(__file__).resolve().parents[2]
ASSETS = ROOT / "assets" / "icon"
SITE = ROOT / "site" / "assets"
ICO_SIZES = {16, 20, 24, 32, 40, 48, 64, 128, 256}


def at(image: QImage, m_size: int, radius: float, deg: float) -> QColor:
    c = m_size / 2
    a = math.radians(deg)
    return image.pixelColor(int(c + radius * math.cos(a)), int(c - radius * math.sin(a)))


@pytest.mark.parametrize("size", [16, 20, 24, 32, 48, 256])
def test_four_slots_at_taskbar_sizes_eight_above_one_lifted(size: int) -> None:
    m = mark(size)
    assert len(m.slots) + 1 == (4 if size <= SMALL_UP_TO else 8)
    centres = sorted(round((w.start_deg + w.span_deg / 2) % 360) for w in (*m.slots, m.lifted))
    step = 360 // (len(m.slots) + 1)
    assert [b - a for a, b in itertools.pairwise(centres)] == [step] * len(m.slots)
    assert round(m.lifted.start_deg + m.lifted.span_deg / 2) == LIFT_DEG  # north-east
    assert m.lifted.r1 > m.slots[0].r1  # it stands proud
    assert math.hypot(m.lifted.cx - m.centre, m.lifted.cy - m.centre) > 0
    reach = math.hypot(m.lifted.cx - m.centre, m.lifted.cy - m.centre) + m.lifted.r1
    assert reach < size / 2  # and stays inside the frame
    assert m.shadow is (size >= 48)


@pytest.mark.parametrize("size", [16, 32, 256])
def test_the_mark_paints_disc_slots_lift_and_hub(size: int) -> None:
    m = mark(size)
    image = render_app_icon(size).toImage()
    assert image.size().width() == size
    assert image.pixelColor(0, 0).alpha() == 0  # air in the corner
    assert image.pixelColor(size // 2, size // 2).name() == HUB.lower()
    other = m.slots[-1]  # north-west on eight, north-west on four
    mid_r = (other.r0 + other.r1) / 2
    assert at(image, size, mid_r, other.start_deg + other.span_deg / 2).name() == SLOT.lower()
    lift = at(image, size, m.lifted.r1 * 0.75, LIFT_DEG)
    assert lift.blue() > lift.red() + 60  # the accent, not a light slot
    if size == 256:  # a gap shows the dark disc (a pixel or two wide, antialiased, when small)
        gap = 360 / (len(m.slots) + 1) - other.span_deg
        assert at(image, size, mid_r, other.start_deg - gap / 2).lightness() < 80


def test_the_window_icon_is_the_same_painter() -> None:
    icon = app_icon()
    assert not icon.isNull()
    assert icon.pixmap(48, 48).toImage().pixelColor(24, 24) == QColor(HUB)


def test_the_committed_assets_match_the_painter() -> None:
    svg = (ASSETS / "morphwheel.svg").read_text(encoding="utf-8")
    assert svg.replace("\r\n", "\n") == svg_document()
    assert svg.count("<path ") == 8
    assert svg.count('fill="url(#accent)"') == 1
    for colour in (ACCENT_FROM, ACCENT_TO, SLOT, HUB):
        assert colour in svg
    with Image.open(ASSETS / "morphwheel.ico") as ico:
        assert {w for w, _ in ico.info["sizes"]} == ICO_SIZES
        ico.size = (256, 256)
        ico.load()
        assert ico.convert("RGBA").getpixel((128, 128))[:3] == (0xFF, 0xFF, 0xFF)  # the hub
    with Image.open(ASSETS / "morphwheel-256.png") as png:
        assert png.size == (256, 256)
        assert png.convert("RGBA").getpixel((0, 0))[3] == 0
        assert png.convert("RGBA").getpixel((128, 128))[:3] == (0xFF, 0xFF, 0xFF)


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
