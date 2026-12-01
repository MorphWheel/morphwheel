"""The app icon: a split disc on a coral plate (RD-58, replacing RD-49's lifted slot).

The mark is one thing becoming another: a disc cut in two along its north-east diagonal, the
halves slid apart along the cut, the upper one white and the lower one dark, on a rounded coral
plate. Flat colours, no gradient, no shadow: it is the same drawing at 16 px and at 256 px, and
the plate holds it on a dark taskbar and on a light one.

One geometry (``mark``) for every output: ``app_icon()`` paints it at any size for the windows'
title bars and the taskbar (a ``QIconEngine``, so no image-format plugin is needed, as the tray
does); ``tools/make_icon.py`` renders the same painter into ``assets/icon/morphwheel.ico`` for
the executables and the installer, and writes the SVG master from the same numbers; the tray
draws the two halves in one ink, without the plate (``ui/tray.py``). Fixed colours, unlike the
tray: an icon can't follow the system.

``Wedge`` and ``wedge_path`` are the product wheel's slot shape, kept here for the drawings that
show the wheel itself (the help window's third step).
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from PySide6.QtCore import QPointF, QRect, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QIcon, QIconEngine, QPainter, QPainterPath, QPixmap

PLATE = "#FF5533"  # coral
UPPER = "#FFFFFF"  # the half that slid north-east
LOWER = "#3A120A"  # the half that slid south-west

CUT_DEG = 45.0  # the cut runs south-west to north-east
PLATE_INSET = 0.03  # of the size: air around the plate
PLATE_RADIUS = 0.22
DISC_R = 0.30
SLIDE = 0.075  # how far each half moves along the cut


@dataclass(frozen=True)
class Wedge:
    """An annular sector around ``centre``: Qt angles (counter-clockwise from 3 o'clock, y up on
    screen), the corners rounded by ``round_px`` (0: sharp)."""

    cx: float
    cy: float
    r0: float
    r1: float
    start_deg: float
    span_deg: float
    round_px: float

    def inset(self) -> tuple[float, float, float, float]:
        """The sharp wedge a round-joined stroke of ``round_px`` grows back to this one."""
        k = self.round_px / 2
        da = math.degrees(k / max((self.r0 + self.r1) / 2, 1.0))
        return self.r0 + k, self.r1 - k, self.start_deg + da, self.span_deg - 2 * da


def wedge_path(w: Wedge) -> QPainterPath:
    """The wedge's outline (inset by its rounding)."""
    r0, r1, start, span = w.inset()
    path = QPainterPath()
    outer = QRectF(w.cx - r1, w.cy - r1, 2 * r1, 2 * r1)
    inner = QRectF(w.cx - r0, w.cy - r0, 2 * r0, 2 * r0)
    path.arcMoveTo(outer, start)
    path.arcTo(outer, start, span)
    path.arcTo(inner, start + span, -span)
    path.closeSubpath()
    return path


# --------------------------------------------------------------------------- the mark
@dataclass(frozen=True)
class Half:
    """Half a disc: its circle's centre, its radius, and the direction its round side faces
    (Qt degrees). Its straight side is the cut."""

    cx: float
    cy: float
    r: float
    faces_deg: float


@dataclass(frozen=True)
class Mark:
    """The mark's geometry at one size, in pixels of a ``size`` square."""

    size: int
    plate: tuple[float, float, float]  # inset, side, corner radius
    upper: Half
    lower: Half

    @property
    def centre(self) -> float:
        return self.size / 2


def split_disc(cx: float, cy: float, r: float, slide: float, cut_deg: float) -> tuple[Half, Half]:
    """A disc at (``cx``, ``cy``) cut along ``cut_deg``, each half moved ``slide`` along the cut:
    the upper one forward, the lower one back. The tray turns ``cut_deg`` while it works."""
    a = math.radians(cut_deg)
    dx, dy = slide * math.cos(a), -slide * math.sin(a)
    return (
        Half(cx + dx, cy + dy, r, cut_deg + 90.0),
        Half(cx - dx, cy - dy, r, cut_deg - 90.0),
    )


def mark(size: int) -> Mark:
    """The geometry for ``size``: the one place the design's numbers live."""
    s = float(size)
    upper, lower = split_disc(s / 2, s / 2, s * DISC_R, s * SLIDE, CUT_DEG)
    inset = s * PLATE_INSET
    return Mark(size, (inset, s - 2 * inset, s * PLATE_RADIUS), upper, lower)


def half_path(h: Half) -> QPainterPath:
    path = QPainterPath()
    rect = QRectF(h.cx - h.r, h.cy - h.r, 2 * h.r, 2 * h.r)
    path.arcMoveTo(rect, h.faces_deg - 90.0)
    path.arcTo(rect, h.faces_deg - 90.0, 180.0)
    path.closeSubpath()
    return path


# --------------------------------------------------------------------------- painting
def paint_app_icon(painter: QPainter, rect: QRect) -> None:
    """Draw the mark into ``rect`` (device pixels). Pure: no Qt objects kept."""
    size = min(rect.width(), rect.height())
    m = mark(size)
    painter.save()
    painter.translate(rect.x() + (rect.width() - size) / 2, rect.y() + (rect.height() - size) / 2)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    inset, side, radius = m.plate
    painter.setBrush(QColor(PLATE))
    painter.drawRoundedRect(QRectF(inset, inset, side, side), radius, radius)
    painter.setBrush(QColor(UPPER))
    painter.drawPath(half_path(m.upper))
    painter.setBrush(QColor(LOWER))
    painter.drawPath(half_path(m.lower))
    painter.restore()


class _AppIconEngine(QIconEngine):
    def paint(self, painter: QPainter, rect: QRect, mode: QIcon.Mode, state: QIcon.State) -> None:
        paint_app_icon(painter, rect)

    def pixmap(self, size: QSize, mode: QIcon.Mode, state: QIcon.State) -> QPixmap:
        pixmap = QPixmap(size)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        self.paint(painter, QRect(0, 0, size.width(), size.height()), mode, state)
        painter.end()
        return pixmap

    def clone(self) -> QIconEngine:
        return _AppIconEngine()


def app_icon() -> QIcon:
    """The icon for ``QApplication.setWindowIcon``: painted at whatever size a surface asks for."""
    return QIcon(_AppIconEngine())


def render_app_icon(size: int) -> QPixmap:
    """A square pixmap of the mark at ``size`` device pixels (the tool and the tests)."""
    return _AppIconEngine().pixmap(QSize(size, size), QIcon.Mode.Normal, QIcon.State.Off)


# --------------------------------------------------------------------------- the SVG master
def _point(h: Half, deg: float) -> str:
    a = math.radians(deg)
    return f"{h.cx + h.r * math.cos(a):.3f} {h.cy - h.r * math.sin(a):.3f}"


def _svg_half(h: Half, paint: str) -> str:
    start, end = h.faces_deg - 90.0, h.faces_deg + 90.0
    d = f"M {_point(h, start)} A {h.r:.3f} {h.r:.3f} 0 0 0 {_point(h, end)} Z"
    return f'  <path d="{d}" fill="{paint}"/>'


def svg_document(size: int = 256) -> str:
    """The SVG master at ``size``: the plate and the two halves, from ``mark``."""
    m = mark(size)
    inset, side, radius = m.plate
    lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {size} {size}" '
        f'width="{size}" height="{size}">',
        f'  <rect x="{inset:.3f}" y="{inset:.3f}" width="{side:.3f}" height="{side:.3f}" '
        f'rx="{radius:.3f}" fill="{PLATE}"/>',
        _svg_half(m.upper, UPPER),
        _svg_half(m.lower, LOWER),
        "</svg>",
    ]
    return "\n".join(lines) + "\n"


def half_centre(h: Half) -> QPointF:
    """A point well inside the half: halfway out along the direction it faces."""
    a = math.radians(h.faces_deg)
    return QPointF(h.cx + h.r / 2 * math.cos(a), h.cy - h.r / 2 * math.sin(a))
