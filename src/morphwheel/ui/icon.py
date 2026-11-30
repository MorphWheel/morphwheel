"""The app icon: a dark wheel with one slot lifted out in the accent (RD-49, replacing RD-29's).

The mark is the product's own moment: the wheel is up and one slot stands proud, the way the
hovered slot does under the pointer. Eight light slots on a dark disc, the north-east one lifted
outward in a cyan-to-violet gradient, a white hub. At taskbar sizes (24 px and under) eight slots
blur together, so the mark draws four larger ones, the lifted slot still north-east.

One geometry for three outputs: ``app_icon()`` paints it at any size for the windows' title bars
and the taskbar (a ``QIconEngine``, so no image-format plugin is needed, as the tray does);
``tools/make_icon.py`` renders the same painter into ``assets/icon/morphwheel.ico`` for the
executables and the installer, and writes the SVG master from the same geometry (``mark``).
Fixed colours, unlike the tray: an icon can't follow the system.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from PySide6.QtCore import QPointF, QRect, QRectF, QSize, Qt
from PySide6.QtGui import (
    QBrush,
    QColor,
    QIcon,
    QIconEngine,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
)

DISC_TOP = "#30323B"  # the disc's gradient, lit from above
DISC_BOTTOM = "#15161A"
SLOT = "#ECEEF5"
ACCENT_FROM = "#4CC2FF"  # phase-3 §7's accent, into violet
ACCENT_TO = "#7A5CFF"
HUB = "#FFFFFF"
RIM = (255, 255, 255, 28)  # a hairline that holds the disc on a dark background
SHADOW_ALPHA = 90

SMALL_UP_TO = 24  # four slots at and under this size, eight above; the four-slot disc nearly
# fills the frame, the eight-slot one leaves room for the lifted slot (it stays inside)
LIFT_DEG = 45.0  # the lifted slot's centre: north-east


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


@dataclass(frozen=True)
class Mark:
    """The mark's geometry at one size, in pixels of a ``size`` square."""

    size: int
    disc_r: float
    hub_r: float
    slots: tuple[Wedge, ...]  # the light ones
    lifted: Wedge
    shadow: bool  # a soft shadow and the rim, at 48 px and over

    @property
    def centre(self) -> float:
        return self.size / 2


def mark(size: int) -> Mark:
    """The geometry for ``size``: the one place the design's numbers live."""
    s = float(size)
    small = size <= SMALL_UP_TO
    disc = s * (0.47 if small else 0.43)
    count = 4 if small else 8
    step = 360 / count
    r0 = disc * (0.36 if small else 0.33)
    r1 = disc * (0.84 if small else 0.82)
    gap = max(16.0 if small else 7.0, math.degrees(1.2 / ((r0 + r1) / 2)))
    span = step - gap
    k = min(s * 0.035, (r1 - r0) * 0.35) if size >= 32 else 0.0
    c = s / 2
    first = LIFT_DEG if small else 90.0  # slot 0's centre; then clockwise
    centres = [first - i * step for i in range(count)]
    slots = tuple(Wedge(c, c, r0, r1, a - span / 2, span, k) for a in centres if not _is_lift(a))
    off = disc * (0.1 if small else 0.14)
    lift = math.radians(LIFT_DEG)
    lifted = Wedge(
        c + off * math.cos(lift),
        c - off * math.sin(lift),
        r0,
        r1 * (1.12 if small else 1.18),
        LIFT_DEG - span / 2,
        span,
        k,
    )
    return Mark(size, disc, disc * (0.2 if small else 0.15), slots, lifted, size >= 48)


def _is_lift(angle_deg: float) -> bool:
    return abs(((angle_deg - LIFT_DEG) + 180) % 360 - 180) < 1e-6


# --------------------------------------------------------------------------- painting
def wedge_path(w: Wedge) -> QPainterPath:
    """The wedge's outline (inset by its rounding; the tray draws it sharp, as is)."""
    r0, r1, start, span = w.inset()
    path = QPainterPath()
    outer = QRectF(w.cx - r1, w.cy - r1, 2 * r1, 2 * r1)
    inner = QRectF(w.cx - r0, w.cy - r0, 2 * r0, 2 * r0)
    path.arcMoveTo(outer, start)
    path.arcTo(outer, start, span)
    path.arcTo(inner, start + span, -span)
    path.closeSubpath()
    return path


def _fill_wedge(painter: QPainter, w: Wedge, brush: QBrush) -> None:
    if w.round_px > 0:
        pen = QPen(brush, w.round_px)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
    else:
        painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(brush)
    painter.drawPath(wedge_path(w))


def _accent_line(m: Mark) -> tuple[float, float, float, float]:
    """The lifted slot's gradient, from its inner-left to its outer-right."""
    w = m.lifted
    return (w.cx - w.r1 * 0.2, w.cy + w.r1 * 0.3, w.cx + w.r1, w.cy - w.r1)


def _shadow_geometry(m: Mark) -> tuple[float, float, float, float]:
    """(cx, cy, radius, where the fade starts as a fraction of the radius)."""
    reach = m.size * 0.045
    radius = m.disc_r + reach
    return m.centre, m.centre + m.size * 0.022, radius, 0.98 * m.disc_r / radius


def paint_app_icon(painter: QPainter, rect: QRect) -> None:
    """Draw the mark into ``rect`` (device pixels). Pure: no Qt objects kept."""
    size = min(rect.width(), rect.height())
    m = mark(size)
    painter.save()
    painter.translate(rect.x() + (rect.width() - size) / 2, rect.y() + (rect.height() - size) / 2)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    c = QPointF(m.centre, m.centre)
    painter.setPen(Qt.PenStyle.NoPen)
    if m.shadow:  # under the disc, which is opaque: it shows only outside
        sx, sy, sr, fade = _shadow_geometry(m)
        glow = QRadialGradient(QPointF(sx, sy), sr)
        glow.setColorAt(fade, QColor(0, 0, 0, SHADOW_ALPHA))
        glow.setColorAt(1.0, QColor(0, 0, 0, 0))
        painter.setBrush(QBrush(glow))
        painter.drawEllipse(QPointF(sx, sy), sr, sr)
    base = QLinearGradient(0, m.centre - m.disc_r, 0, m.centre + m.disc_r)
    base.setColorAt(0, QColor(DISC_TOP))
    base.setColorAt(1, QColor(DISC_BOTTOM))
    painter.setBrush(QBrush(base))
    painter.drawEllipse(c, m.disc_r, m.disc_r)
    if m.shadow:
        width = max(1.0, size * 0.006)
        painter.setPen(QPen(QColor(*RIM), width))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawEllipse(c, m.disc_r - width / 2, m.disc_r - width / 2)
    slot = QBrush(QColor(SLOT))
    for w in m.slots:
        _fill_wedge(painter, w, slot)
    accent = QLinearGradient(*_accent_line(m))
    accent.setColorAt(0, QColor(ACCENT_FROM))
    accent.setColorAt(1, QColor(ACCENT_TO))
    _fill_wedge(painter, m.lifted, QBrush(accent))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(HUB))
    painter.drawEllipse(c, m.hub_r, m.hub_r)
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
def _point(cx: float, cy: float, r: float, deg: float) -> str:
    a = math.radians(deg)
    return f"{cx + r * math.cos(a):.3f} {cy - r * math.sin(a):.3f}"


def _svg_wedge(w: Wedge, paint: str) -> str:
    r0, r1, start, span = w.inset()
    end = start + span
    large = 1 if span > 180 else 0
    d = (
        f"M {_point(w.cx, w.cy, r1, start)} "
        f"A {r1:.3f} {r1:.3f} 0 {large} 0 {_point(w.cx, w.cy, r1, end)} "
        f"L {_point(w.cx, w.cy, r0, end)} "
        f"A {r0:.3f} {r0:.3f} 0 {large} 1 {_point(w.cx, w.cy, r0, start)} Z"
    )
    return (
        f'  <path d="{d}" fill="{paint}" stroke="{paint}" '
        f'stroke-width="{w.round_px:.3f}" stroke-linejoin="round"/>'
    )


def svg_document(size: int = 256) -> str:
    """The SVG master at ``size`` (the large-size geometry: eight slots, the shadow)."""
    m = mark(size)
    c = m.centre
    x1, y1, x2, y2 = _accent_line(m)
    sx, sy, sr, fade = _shadow_geometry(m)
    rim_w = max(1.0, size * 0.006)
    lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {size} {size}" '
        f'width="{size}" height="{size}">',
        "  <defs>",
        f'    <radialGradient id="shadow" gradientUnits="userSpaceOnUse" cx="{sx:.3f}" '
        f'cy="{sy:.3f}" r="{sr:.3f}">',
        f'      <stop offset="{fade:.4f}" stop-color="#000000" '
        f'stop-opacity="{SHADOW_ALPHA / 255:.4f}"/>',
        '      <stop offset="1" stop-color="#000000" stop-opacity="0"/>',
        "    </radialGradient>",
        f'    <linearGradient id="disc" gradientUnits="userSpaceOnUse" x1="0" '
        f'y1="{c - m.disc_r:.3f}" x2="0" y2="{c + m.disc_r:.3f}">',
        f'      <stop offset="0" stop-color="{DISC_TOP}"/>',
        f'      <stop offset="1" stop-color="{DISC_BOTTOM}"/>',
        "    </linearGradient>",
        f'    <linearGradient id="accent" gradientUnits="userSpaceOnUse" x1="{x1:.3f}" '
        f'y1="{y1:.3f}" x2="{x2:.3f}" y2="{y2:.3f}">',
        f'      <stop offset="0" stop-color="{ACCENT_FROM}"/>',
        f'      <stop offset="1" stop-color="{ACCENT_TO}"/>',
        "    </linearGradient>",
        "  </defs>",
    ]
    if m.shadow:
        lines.append(f'  <circle cx="{sx:.3f}" cy="{sy:.3f}" r="{sr:.3f}" fill="url(#shadow)"/>')
    lines.append(f'  <circle cx="{c}" cy="{c}" r="{m.disc_r:.3f}" fill="url(#disc)"/>')
    if m.shadow:
        r, g, b, a = RIM
        lines.append(
            f'  <circle cx="{c}" cy="{c}" r="{m.disc_r - rim_w / 2:.3f}" fill="none" '
            f'stroke="#{r:02X}{g:02X}{b:02X}" stroke-opacity="{a / 255:.4f}" '
            f'stroke-width="{rim_w:.3f}"/>'
        )
    lines.extend(_svg_wedge(w, SLOT) for w in m.slots)
    lines.append(_svg_wedge(m.lifted, "url(#accent)"))
    lines.append(f'  <circle cx="{c}" cy="{c}" r="{m.hub_r:.3f}" fill="{HUB}"/>')
    lines.append("</svg>")
    return "\n".join(lines) + "\n"
