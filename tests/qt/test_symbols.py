"""``ui.symbols``: the windows' Fluent icons are Microsoft's files byte for byte, load, and take the
colour they are given (RD-44)."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest
from PySide6.QtCore import QSize
from PySide6.QtGui import QColor

from morphwheel.ui.symbols import SYMBOLS_DIR, Symbol, failures, symbol_icon

pytestmark = pytest.mark.usefixtures("qapp")

ROOT = Path(__file__).resolve().parents[2]

# sha256 of the files as fetched from microsoft/fluentui-system-icons at commit a3de632 (LF, as
# .gitattributes keeps them; each also matched the git blob GitHub's API reports at that commit).
PINS = {
    Symbol.GENERAL: "ac5bdb808bed91dc8c0b6f346e7a0a1ee1901fc4b50f5641987498a65e200685",
    Symbol.CONVERSION: "8dc638d441c7ce370bf302ad67fd725722ea806d43d5b55d06cf1fd5c3a68282",
    Symbol.PLUGINS: "72ecd648cf6d8947f8fa8f601cadce027139c34780cacb71e2a4824aead3588c",
    Symbol.ABOUT: "498bc2a24fb99480e7565b502467a4cc8e967b41b0c374c1283a68fc0da73b7a",
    Symbol.UPDATE: "1713352c66b798bd1bbf86467ab33e45ac615d8a18d3f79c50b195034a51ab9e",
}


@pytest.mark.parametrize("symbol", list(Symbol))
def test_each_icon_is_the_upstream_file(symbol: Symbol) -> None:
    data = (SYMBOLS_DIR / symbol.value).read_bytes()
    assert hashlib.sha256(data).hexdigest() == PINS[symbol]


def test_the_folder_holds_exactly_the_pinned_icons() -> None:
    assert {p.name for p in SYMBOLS_DIR.iterdir()} == {s.value for s in Symbol}
    assert set(PINS) == set(Symbol)


def test_every_icon_loads() -> None:
    assert failures() == []


def test_an_icon_that_wont_load_is_empty_and_listed(tmp_path: Path) -> None:
    assert symbol_icon(Symbol.ABOUT, QColor("red"), folder=tmp_path).isNull()
    assert failures(tmp_path) == [s.name for s in Symbol]


def test_an_icon_takes_the_colour_it_is_given() -> None:
    for name in ("#C42B1C", "#0F7B0F"):
        image = symbol_icon(Symbol.ABOUT, QColor(name)).pixmap(QSize(20, 20), 2.0).toImage()
        inked = [
            image.pixelColor(x, y)
            for x in range(image.width())
            for y in range(image.height())
            if image.pixelColor(x, y).alpha() == 255
        ]
        assert inked, "the icon drew nothing"
        assert {c.name() for c in inked} == {QColor(name).name().lower()}


def test_an_icon_is_drawn_for_the_screens_scale() -> None:
    """One pixmap per scale factor, rendered from the SVG: 40 px for 200 %, not 20 px scaled."""
    icon = symbol_icon(Symbol.GENERAL, QColor("black"))
    assert icon.pixmap(QSize(20, 20), 2.0).width() == 40
    assert icon.pixmap(QSize(20, 20), 1.5).width() == 30


def test_the_build_ships_the_folder() -> None:
    spec = (ROOT / "packaging" / "pyinstaller" / "morphwheel.spec").read_text(encoding="utf-8")
    assert '"morphwheel/ui/fluent"' in spec
