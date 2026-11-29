"""The windows' small icons: Fluent UI System Icons in the Settings sidebar and buttons (RD-44).

The SVGs in ``fluent/`` are Microsoft's, byte for byte (MIT, commit a3de632 of
microsoft/fluentui-system-icons, the same source and commit as the wheel's icons, RD-36; the text
is in ``packaging/licenses/fluentui-system-icons/``). The wheel keeps its own loader
(``ui/wheel/glyphs.py``), which caches masks for a drag's hot path; this one builds ``QIcon``\\ s
for ordinary windows.

Rules:

- **Tinted to the window's text colour**, so an icon follows Light, Dark and High Contrast like the
  text beside it. The caller passes the colour and builds the icon again on a palette change.
- **Sharp at every scale:** an icon holds one pixmap per common device-pixel ratio, each rendered
  from the SVG at that size, never a scaled bitmap.
- **Never fatal:** an icon that won't load is logged once and an empty ``QIcon`` comes back, so a
  row shows its text alone. ``failures`` lists them for ``--worker-check`` (the frozen build's
  smoke test).
"""

from __future__ import annotations

import logging
import math
from enum import StrEnum
from pathlib import Path

from PySide6.QtCore import QSize
from PySide6.QtGui import QColor, QIcon, QImage, QImageReader, QPainter, QPixmap

log = logging.getLogger(__name__)

SYMBOLS_DIR = Path(__file__).resolve().parent / "fluent"
SYMBOL_PX = 20  # logical: the icons are drawn for 20 px
DPRS = (1.0, 1.25, 1.5, 1.75, 2.0, 2.5, 3.0)  # Windows' common scale factors


class Symbol(StrEnum):
    """An icon, by its file in ``fluent/`` (the upstream names, so the pins can be traced)."""

    GENERAL = "ic_fluent_settings_20_regular.svg"
    CONVERSION = "ic_fluent_image_arrow_counterclockwise_20_regular.svg"
    PLUGINS = "ic_fluent_puzzle_piece_20_regular.svg"
    ABOUT = "ic_fluent_info_20_regular.svg"
    UPDATE = "ic_fluent_arrow_sync_20_regular.svg"


_failed: set[Symbol] = set()


def _render(symbol: Symbol, px: int, color: QColor, folder: Path) -> QImage | None:
    reader = QImageReader(str(folder / symbol.value))
    reader.setScaledSize(QSize(px, px))
    mask = reader.read()
    if mask.isNull():
        if symbol not in _failed:
            _failed.add(symbol)
            log.warning("icon %s did not load: %s", symbol.name, reader.errorString())
        return None
    tinted = QImage(px, px, QImage.Format.Format_ARGB32_Premultiplied)
    tinted.fill(color)
    painter = QPainter(tinted)
    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
    painter.drawImage(0, 0, mask.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied))
    painter.end()
    return tinted


def symbol_icon(
    symbol: Symbol, color: QColor, *, size: int = SYMBOL_PX, folder: Path = SYMBOLS_DIR
) -> QIcon:
    """``symbol`` in ``color``, ``size`` logical px square; an empty icon if it won't load."""
    icon = QIcon()
    for dpr in DPRS:
        image = _render(symbol, max(1, math.ceil(size * dpr - 1e-6)), color, folder)
        if image is None:
            return QIcon()
        pixmap = QPixmap.fromImage(image)
        pixmap.setDevicePixelRatio(dpr)
        icon.addPixmap(pixmap)
    return icon


def failures(folder: Path = SYMBOLS_DIR) -> list[str]:
    """The icons that don't load (empty: all load)."""
    black = QColor(0, 0, 0)
    return [s.name for s in Symbol if _render(s, SYMBOL_PX, black, folder) is None]
