"""``WheelRenderer``: paints the wheel from a ``SessionView`` and a ``Frame`` (phase-3 §2, §3, §7).

Two calls per paint, in this order:

1. ``paint_floor``: a circle of radius ``halo_r`` filled with alpha 1, antialiasing off. **Every
   catching pixel comes from this call**, so the window paints it first, before anything that could
   fail (C2, C3). It never scales, fades or clips.
2. ``paint_content``: everything visible. The content is rendered once into a cached layer (a
   premultiplied ``QImage`` at physical resolution) and the layer is drawn as **one group** under
   the frame's opacity and scale. Fading one image avoids the double blending of per-primitive
   opacity and costs well under a millisecond per frame (M2 check 6). Everything is clipped to the
   floor's circle, so no shadow, bulge or antialiased edge can put a pixel with alpha > 0 outside
   the halo.

Rules:

- No window opacity, ever (C3). The floor is independent of ``Frame``.
- The renderer holds no theme and no geometry: both are arguments, so a size or scheme change can
  never leave it stale. The layer is regenerated whenever any input differs (compared by value),
  into the same buffer while the size and the pixel ratio hold.
- Strings arrive ready-made in ``Content`` (labels, the hub's two lines). The renderer translates
  nothing (D3); ``slot_labels`` and ``item_labels`` are the one place that maps a plan to labels,
  and ``slot_glyphs`` and ``item_glyphs`` the one place that maps it to icons.
- Icons (phase-3 §7, RD-36) sit above their label, in the label's color and fade, and are drawn
  only with a ``GlyphSet`` (the window's, loaded before any drag). Without one, or if an icon won't
  load, the label is drawn alone, where it always was.
- High Contrast (C7): opaque fills, 2 px borders in the system's text color, no shadow.
- Hover is shown three ways (phase-3 §7, color blindness): the accent fill, the 4 px bulge, and the
  hub's text (the window supplies the latter).
- **The look (RD-48, S8 file 15):** slots and arc items have softly rounded corners
  (``CORNER_PX``), drawn over the geometry's own sectors so the gaps keep their width at every
  radius and what catches a drop is unchanged; the shadow is one smooth radial falloff under the
  opaque disc (it shows only outside it); a hub line that doesn't fit steps its font down once
  before it elides.
- **The redesign (RD-56, S9):** a slot with nothing to offer (``EMPTY``) is not drawn at all; the
  file's own format (``SOURCE``) is an outlined slot with a readable label, not a greyed one; the
  hovered slot is ``accent_fill``, on which its label reads at 4.5:1 for any accent; the sentence
  the 60 px hub can't hold (the file's name, "Convert to JPG", a reason) is the **caption**, a
  pill under the disc and inside the halo; the text grows with the Large wheel (never below the
  type ramp's sizes).
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, field

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetricsF,
    QImage,
    QPainter,
    QPainterPath,
    QPen,
    QRadialGradient,
)

from morphwheel.core.catalog import MORE_SLOT, SLOT_ORDER, SlotPos, SlotState, SlotStatus, WheelPlan
from morphwheel.core.geometry import (
    MORE_ITEM_SPAN_DEG,
    SLOT_GAP_DEG,
    SLOT_SPAN_DEG,
    MoreArc,
    WheelGeometry,
    polar,
)
from morphwheel.core.wheel_session import HubKind, SessionView
from morphwheel.ui.theme import Theme
from morphwheel.ui.wheel.glyphs import GLYPH_PX, Glyph, GlyphSet, glyph_for

FLOOR = QColor(0, 0, 0, 1)  # the alpha floor: invisible, catches drops (C2)
BULGE_PX = 4.0  # the hovered slot stands this much proud (phase-3 §3)
SHADOW_SPREAD_PX = 22.0  # the falloff's reach past the disc, logical px at size M
SHADOW_OFFSET_PX = 5.0  # lit from above: the shadow sits a little low
CORNER_PX = 6.0  # the slots' rounded corners, logical px at size M
HUB_STEP_DOWN_PX = 3  # a hub line that doesn't fit shrinks by up to this much before eliding
SKELETON_BAR = (30.0, 6.0)  # the label placeholder while the plan is unknown
HUB_PADDING = 4.0
CAPTION_GAP = 8.0  # between the disc (a bulging slot included) and the caption, at size M
CAPTION_PAD = (10.0, 5.0)  # the pill's padding around its text: horizontal, vertical
CAPTION_MARGIN = 4.0  # kept clear between the pill and the halo's edge
SOURCE_OUTLINE_PX = 1.5  # the file's own format: an outlined slot
GLYPH_GAP = 1.0  # between an icon and its label, logical px at size M


@dataclass(frozen=True)
class HubText:
    top: str = ""
    bottom: str = ""
    glyph: Glyph | None = None  # drawn above the top line (Cancel)


@dataclass(frozen=True)
class Content:
    """What to draw, apart from time: the view and its ready-made strings."""

    view: SessionView | None
    hub: HubText = HubText()
    labels: Mapping[SlotPos, str] = field(default_factory=dict)
    item_labels: tuple[str, ...] = ()
    glyphs: Mapping[SlotPos, Glyph] = field(default_factory=dict)
    item_glyphs: tuple[Glyph | None, ...] = ()
    caption: str = ""  # one line under the disc: what the hub is too narrow to say


@dataclass(frozen=True)
class Frame:
    """The animator's output. ``opacity`` and ``scale`` apply to the layer; the rest is content."""

    opacity: float = 1.0
    scale: float = 1.0
    labels: float = 1.0  # 0 = skeleton, 1 = labels (the DragEnter crossfade)
    bulge: Mapping[SlotPos, float] = field(default_factory=dict)  # per slot, 0..1
    item_bulge: Mapping[int, float] = field(default_factory=dict)  # per arc item, 0..1
    arc: MoreArc | None = None  # the More arc as last open; drawn while it grows or shrinks
    more_arc: float = 0.0  # the arc's growth, 0..1
    halo_edge: float = 0.0  # the halo edge line (U1), 0..1
    flash: Mapping[SlotPos, float] = field(default_factory=dict)  # the dropped slot's flash

    def content_key(self) -> tuple[object, ...]:
        return (
            round(self.labels, 3),
            tuple(sorted((s.value, round(v, 2)) for s, v in self.bulge.items() if v > 0)),
            tuple(sorted((i, round(v, 2)) for i, v in self.item_bulge.items() if v > 0)),
            self.arc,
            round(self.more_arc, 2),
            round(self.halo_edge, 3),
            tuple(sorted((s.value, round(v, 3)) for s, v in self.flash.items() if v > 0)),
        )


def slot_labels(plan: WheelPlan | None, more_label: str) -> dict[SlotPos, str]:
    """The eight slot labels: the target's label, ``more_label`` for More, "" for an empty slot."""
    if plan is None:
        return {}
    out: dict[SlotPos, str] = {}
    for slot in SLOT_ORDER:
        state = plan.slots[slot]
        if slot is MORE_SLOT:
            out[slot] = more_label
        else:
            out[slot] = state.target.label if state.target is not None else ""
    return out


def item_labels(plan: WheelPlan | None) -> tuple[str, ...]:
    if plan is None:
        return ()
    return tuple(s.target.label if s.target is not None else "" for s in plan.more)


def slot_glyphs(plan: WheelPlan | None) -> dict[SlotPos, Glyph]:
    """The slots whose label carries an icon: More (as ``slot_labels`` labels it), Compress, PDF."""
    if plan is None:
        return {}
    out: dict[SlotPos, Glyph] = {}
    for slot in SLOT_ORDER:
        glyph = Glyph.MORE if slot is MORE_SLOT else glyph_for(plan.slots[slot].target)
        if glyph is not None:
            out[slot] = glyph
    return out


def item_glyphs(plan: WheelPlan | None) -> tuple[Glyph | None, ...]:
    if plan is None:
        return ()
    return tuple(glyph_for(s.target) for s in plan.more)


def blank_layer(size: QSize, dpr: float) -> QImage:
    """A transparent, premultiplied image at physical resolution, in logical coordinates."""
    image = QImage(
        math.ceil(size.width() * dpr),
        math.ceil(size.height() * dpr),
        QImage.Format.Format_ARGB32_Premultiplied,
    )
    image.setDevicePixelRatio(dpr)
    image.fill(Qt.GlobalColor.transparent)
    return image


class WheelRenderer:
    def __init__(self, glyphs: GlyphSet | None = None) -> None:
        self._glyphs = glyphs  # None: labels only (and every icon-free test)
        self._layer: QImage | None = None
        self._layer_key: tuple[object, ...] | None = None
        self._shadow: QImage | None = None
        self._shadow_key: tuple[object, ...] | None = None
        self._floor: tuple[tuple[object, ...], QPainterPath] | None = None
        self._sectors: dict[tuple[float, ...], QPainterPath] = {}  # rounded, by geometry
        self.layer_builds = 0  # for tests: how often the layer was regenerated

    # ----------------------------------------------------------------- the floor (C2)
    def floor_path(self, size: QSize, geometry: WheelGeometry) -> QPainterPath:
        key: tuple[object, ...] = (size.width(), size.height(), geometry.scale)
        if self._floor is None or self._floor[0] != key:
            path = QPainterPath()
            path.addEllipse(_center(size), geometry.halo_r, geometry.halo_r)
            self._floor = (key, path)
        return self._floor[1]

    def paint_floor(self, painter: QPainter, size: QSize, geometry: WheelGeometry) -> None:
        """Alpha 1 over the whole halo, no antialiasing: the edge pixels are no exception."""
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        painter.fillPath(self.floor_path(size, geometry), FLOOR)
        painter.restore()

    # ----------------------------------------------------------------- the content
    def paint_content(
        self,
        painter: QPainter,
        size: QSize,
        dpr: float,
        theme: Theme,
        geometry: WheelGeometry,
        content: Content,
        frame: Frame,
    ) -> None:
        if frame.opacity <= 0.0:
            return
        layer = self._layer_for(size, dpr, theme, geometry, content, frame)
        c = _center(size)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        painter.setClipPath(self.floor_path(size, geometry))
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        painter.setOpacity(min(1.0, frame.opacity))
        painter.translate(c)
        painter.scale(frame.scale, frame.scale)
        painter.translate(-c)
        painter.drawImage(QPointF(0.0, 0.0), layer)
        painter.restore()

    # ----------------------------------------------------------------- the layer
    def _layer_for(
        self,
        size: QSize,
        dpr: float,
        theme: Theme,
        geometry: WheelGeometry,
        content: Content,
        frame: Frame,
    ) -> QImage:
        key: tuple[object, ...] = (
            (size.width(), size.height()),
            dpr,
            theme,
            geometry,
            content,
            frame.content_key(),
        )
        if self._layer is not None and key == self._layer_key:
            return self._layer
        same_buffer = (
            self._layer is not None
            and self._layer_key is not None
            and key[:2] == self._layer_key[:2]
        )
        if same_buffer and self._layer is not None:
            self._layer.fill(Qt.GlobalColor.transparent)  # same size and ratio: reuse the buffer
        else:
            self._layer = blank_layer(size, dpr)
        self._build_layer(self._layer, size, dpr, theme, geometry, content, frame)
        self._layer_key = key
        self.layer_builds += 1
        return self._layer

    def _build_layer(
        self,
        image: QImage,
        size: QSize,
        dpr: float,
        theme: Theme,
        geometry: WheelGeometry,
        content: Content,
        frame: Frame,
    ) -> None:
        p = QPainter(image)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        c = _center(size)
        g = geometry
        pal = theme.palette
        view = content.view
        plan = view.plan if view is not None else None
        dimmed = plan is not None and not plan.ok

        if theme.has_shadow:
            p.drawImage(QPointF(0.0, 0.0), self._shadow_for(size, dpr, theme, geometry))
        _fill_circle(p, c, g.slot_outer_r, pal.disc)
        self._paint_slots(p, c, theme, g, content, frame, dimmed)
        self._paint_more(p, c, theme, g, content, frame)
        # The disc's own outline, over the wedges so the bulge reads as "proud of the ring".
        p.setPen(QPen(pal.outline_surface, theme.border_width))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(c, g.slot_outer_r, g.slot_outer_r)
        if frame.halo_edge > 0.0:
            edge = QColor(pal.outline_surface)
            edge.setAlphaF(edge.alphaF() * frame.halo_edge)
            p.setPen(QPen(edge, 1.5))
            p.drawEllipse(c, g.halo_r - 1.5, g.halo_r - 1.5)
        self._paint_hub(p, c, theme, g, content, dimmed)
        self._paint_caption(p, c, theme, g, content.caption)
        p.end()

    # ----------------------------------------------------------------- slots
    def _paint_slots(
        self,
        p: QPainter,
        c: QPointF,
        theme: Theme,
        g: WheelGeometry,
        content: Content,
        frame: Frame,
        dimmed: bool,
    ) -> None:
        pal = theme.palette
        view = content.view
        plan = view.plan if view is not None else None
        font = _scaled(theme.fonts.slot_label, g.scale)
        p.setFont(font)
        metrics = QFontMetricsF(font)
        for slot in SLOT_ORDER:
            angle = WheelGeometry.slot_angle(slot)
            state: SlotState | None = plan.slots[slot] if plan is not None else None
            if state is not None and state.status is SlotStatus.EMPTY:
                continue  # nothing to offer: no dead slot, the disc shows through (RD-56)
            source = state is not None and state.status is SlotStatus.SOURCE and not dimmed
            bulge = frame.bulge.get(slot, 0.0)
            lit = max(bulge, frame.flash.get(slot, 0.0))
            outer = g.slot_outer_r + BULGE_PX * bulge
            wedge = self._rounded(
                c, g.slot_inner_r, outer, angle, SLOT_SPAN_DEG - SLOT_GAP_DEG, CORNER_PX * g.scale
            )
            fill = QColor(pal.surface)
            if dimmed or source:
                fill.setAlphaF(fill.alphaF() * (0.0 if source else 0.5))
            fill = _mix(fill, pal.accent_fill, lit)
            if source and lit < 0.5:  # the file's own format: outlined, so it reads as "this one"
                p.setPen(QPen(pal.text_secondary, max(SOURCE_OUTLINE_PX, theme.border_width)))
            else:
                p.setPen(QPen(pal.outline if lit < 0.5 else pal.accent_fill, theme.border_width))
            p.setBrush(fill)
            p.drawPath(wedge)

            mid = polar(angle, (g.slot_inner_r + outer) / 2)
            at = QPointF(c.x() + mid.x, c.y() + mid.y)
            if frame.labels < 1.0:
                bar = QColor(pal.skeleton)
                bar.setAlphaF(bar.alphaF() * (1.0 - frame.labels))
                w, h = SKELETON_BAR
                skeleton = QPainterPath()
                skeleton.addRoundedRect(QRectF(at.x() - w / 2, at.y() - h / 2, w, h), h / 2, h / 2)
                p.fillPath(skeleton, bar)
            label = content.labels.get(slot, "")
            if frame.labels > 0.0 and label:
                color = pal.text
                if source:
                    color = pal.text_secondary
                elif state is not None and (not state.enabled or dimmed):
                    color = pal.text_disabled
                color = _mix(color, pal.text_on_accent, lit)
                color.setAlphaF(color.alphaF() * frame.labels)
                self._draw_label(p, at, g, metrics, label, content.glyphs.get(slot), color)

    def _rounded(
        self, c: QPointF, inner: float, outer: float, center_deg: float, span_deg: float, r: float
    ) -> QPainterPath:
        """``_rounded_sector``, cached: a resting wheel's eight slots are built once per size; a
        bulging slot adds a few entries while it grows (the cache is cleared when it fills)."""
        key = tuple(round(v, 2) for v in (c.x(), c.y(), inner, outer, center_deg, span_deg, r))
        path = self._sectors.get(key)
        if path is None:
            if len(self._sectors) > 256:
                self._sectors.clear()
            path = _rounded_sector(c, inner, outer, center_deg, span_deg, r)
            self._sectors[key] = path
        return path

    # ----------------------------------------------------------------- the More arc (U3)
    def _paint_more(
        self,
        p: QPainter,
        c: QPointF,
        theme: Theme,
        g: WheelGeometry,
        content: Content,
        frame: Frame,
    ) -> None:
        arc = frame.arc
        if arc is None or frame.more_arc <= 0.0 or arc.count == 0:
            return
        pal = theme.palette
        outer = g.more_inner_r + (g.more_outer_r - g.more_inner_r) * frame.more_arc
        ring = _sector(c, g.more_inner_r, outer, arc.center_deg, arc.span_deg)
        p.setPen(QPen(pal.outline_surface, theme.border_width))
        p.setBrush(pal.disc)
        p.drawPath(ring)
        font = _scaled(theme.fonts.slot_label, g.scale)
        p.setFont(font)
        metrics = QFontMetricsF(font)
        view = content.view
        for index in range(arc.count):
            angle = arc.item_angle(index)
            lit = frame.item_bulge.get(index, 0.0)
            item = self._rounded(
                c,
                g.more_inner_r,
                outer,
                angle,
                MORE_ITEM_SPAN_DEG - SLOT_GAP_DEG,
                CORNER_PX * g.scale,
            )
            p.setPen(QPen(pal.outline if lit < 0.5 else pal.accent_fill, theme.border_width))
            p.setBrush(_mix(QColor(pal.surface), pal.accent_fill, lit))
            p.drawPath(item)
            label = content.item_labels[index] if index < len(content.item_labels) else ""
            if not label or frame.more_arc < 0.5:
                continue
            enabled = True
            if view is not None and view.plan is not None and index < len(view.plan.more):
                enabled = view.plan.more[index].enabled
            color = _mix(pal.text if enabled else pal.text_disabled, pal.text_on_accent, lit)
            color.setAlphaF(color.alphaF() * min(1.0, (frame.more_arc - 0.5) * 2.0))
            mid = polar(angle, (g.more_inner_r + outer) / 2)
            glyph = content.item_glyphs[index] if index < len(content.item_glyphs) else None
            self._draw_label(
                p, QPointF(c.x() + mid.x, c.y() + mid.y), g, metrics, label, glyph, color
            )

    def _draw_label(
        self,
        p: QPainter,
        at: QPointF,
        g: WheelGeometry,
        metrics: QFontMetricsF,
        label: str,
        glyph: Glyph | None,
        color: QColor,
    ) -> None:
        """A label centered on ``at``; with an icon, the icon above and the pair centered."""
        y = at.y()
        if glyph is not None and self._glyphs is not None:
            size = GLYPH_PX * g.scale
            half = (size + GLYPH_GAP * g.scale) / 2  # the label's center drops by this much
            icon_at = QPointF(at.x(), y - half - metrics.height() / 2 + size / 2)
            if self._glyphs.draw(p, glyph, icon_at, size, color):
                y += half
        width = max(metrics.horizontalAdvance(label), 1.0) + 8
        p.setPen(color)
        half = metrics.height() / 2 + 2
        box = QRectF(at.x() - width / 2, y - half, width, 2 * half)
        p.drawText(box, Qt.AlignmentFlag.AlignCenter, label)

    # ----------------------------------------------------------------- the hub (C5)
    def _paint_hub(
        self,
        p: QPainter,
        c: QPointF,
        theme: Theme,
        g: WheelGeometry,
        content: Content,
        dimmed: bool,
    ) -> None:
        pal = theme.palette
        view = content.view
        fill = pal.surface
        if view is not None and view.hub.kind is HubKind.CANCEL:  # the hub or the halo (U1)
            fill = _mix(QColor(pal.surface), pal.accent, 0.35)
        p.setPen(QPen(pal.outline_surface, theme.border_width))
        p.setBrush(fill)
        p.drawEllipse(c, g.hub_r, g.hub_r)
        if not content.hub.top:
            return
        width = 2 * g.hub_r - 2 * HUB_PADDING
        top_font = _fitting(_scaled(theme.fonts.hub_top, g.scale), content.hub.top, width)
        bottom_font = _scaled(theme.fonts.hub_bottom, g.scale)
        top_metrics, bottom_metrics = QFontMetricsF(top_font), QFontMetricsF(bottom_font)
        top = top_metrics.elidedText(content.hub.top, Qt.TextElideMode.ElideMiddle, width)
        bottom = bottom_metrics.elidedText(content.hub.bottom, Qt.TextElideMode.ElideMiddle, width)
        top_h = top_metrics.height()
        bottom_h = bottom_metrics.height() if bottom else 0.0
        glyph_h = 0.0
        if content.hub.glyph is not None and self._glyphs is not None:
            glyph_h = (GLYPH_PX + GLYPH_GAP) * g.scale
        y = c.y() - (glyph_h + top_h + bottom_h) / 2
        color = pal.text_disabled if dimmed else pal.text
        if glyph_h and content.hub.glyph is not None and self._glyphs is not None:
            size = GLYPH_PX * g.scale
            if self._glyphs.draw(p, content.hub.glyph, QPointF(c.x(), y + size / 2), size, color):
                y += glyph_h
            else:
                y += glyph_h / 2  # the icon didn't load: the text alone, centered again
        p.setFont(top_font)
        p.setPen(color)
        p.drawText(QRectF(c.x() - width / 2, y, width, top_h), Qt.AlignmentFlag.AlignCenter, top)
        if bottom:
            p.setFont(bottom_font)
            p.setPen(pal.text_secondary)
            p.drawText(
                QRectF(c.x() - width / 2, y + top_h, width, bottom_h),
                Qt.AlignmentFlag.AlignCenter,
                bottom,
            )

    # ----------------------------------------------------------------- the caption (RD-56)
    def _paint_caption(
        self, p: QPainter, c: QPointF, theme: Theme, g: WheelGeometry, text: str
    ) -> None:
        """One line in a pill under the disc. It lies inside the halo, so the floor is under every
        pixel of it, and it is clipped with everything else; too long a line is elided in the
        middle, which keeps a file name's extension."""
        if not text:
            return
        pal = theme.palette
        font = _scaled(theme.fonts.toast_body, g.scale)
        metrics = QFontMetricsF(font)
        pad_x, pad_y = CAPTION_PAD
        height = metrics.height() + 2 * pad_y
        top = g.slot_outer_r + BULGE_PX + CAPTION_GAP * g.scale
        reach = g.halo_r - CAPTION_MARGIN
        bottom = min(top + height, reach - 1.0)
        chord = 2 * math.sqrt(max(reach * reach - bottom * bottom, 0.0))  # the halo's width there
        room = chord - 2 * pad_x
        if room < metrics.averageCharWidth() * 4:
            return
        shown = metrics.elidedText(text, Qt.TextElideMode.ElideMiddle, room)
        width = min(metrics.horizontalAdvance(shown) + 1.0, room) + 2 * pad_x
        box = QRectF(c.x() - width / 2, c.y() + top, width, height)
        pill = QPainterPath()
        pill.addRoundedRect(box, height / 2, height / 2)
        p.setPen(QPen(pal.outline_surface, theme.border_width))
        p.setBrush(pal.surface)
        p.drawPath(pill)
        p.setFont(font)
        p.setPen(pal.text)
        p.drawText(box, Qt.AlignmentFlag.AlignCenter, shown)

    # ----------------------------------------------------------------- the shadow
    def _shadow_for(self, size: QSize, dpr: float, theme: Theme, geometry: WheelGeometry) -> QImage:
        """A soft shadow under the disc: one radial falloff from the disc's edge, a little low.
        The disc is opaque over it, so it shows only outside. Cached per size, dpr and theme."""
        key: tuple[object, ...] = (
            (size.width(), size.height()),
            dpr,
            geometry.scale,
            theme.palette.shadow.rgba(),
        )
        if self._shadow is not None and key == self._shadow_key:
            return self._shadow
        image = blank_layer(size, dpr)
        p = QPainter(image)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        c = _center(size)
        s = geometry.scale
        shadow_center = QPointF(c.x(), c.y() + SHADOW_OFFSET_PX * s)
        reach = geometry.slot_outer_r + SHADOW_SPREAD_PX * s
        falloff = QRadialGradient(shadow_center, reach)
        edge = geometry.slot_outer_r / reach
        dark = QColor(theme.palette.shadow)
        mid = QColor(dark)
        mid.setAlphaF(dark.alphaF() * 0.35)
        clear = QColor(dark)
        clear.setAlphaF(0.0)
        falloff.setColorAt(edge * 0.94, dark)
        falloff.setColorAt(edge + (1 - edge) * 0.35, mid)  # a gaussian-like tail
        falloff.setColorAt(1.0, clear)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(falloff)
        p.drawEllipse(shadow_center, reach, reach)
        p.end()
        self._shadow, self._shadow_key = image, key
        return image


# --------------------------------------------------------------------------- helpers


def _center(size: QSize) -> QPointF:
    return QPointF(size.width() / 2, size.height() / 2)


def _fill_circle(p: QPainter, c: QPointF, r: float, color: QColor) -> None:
    path = QPainterPath()
    path.addEllipse(c, r, r)
    p.fillPath(path, color)


def _sector(
    c: QPointF, inner: float, outer: float, center_deg: float, span_deg: float
) -> QPainterPath:
    """An annular sector around the compass angle ``center_deg`` (0 = N, clockwise)."""
    # QPainterPath.arcTo counts degrees counter-clockwise from 3 o'clock.
    start = 90.0 - (center_deg + span_deg / 2)
    path = QPainterPath()
    outer_rect = QRectF(c.x() - outer, c.y() - outer, 2 * outer, 2 * outer)
    inner_rect = QRectF(c.x() - inner, c.y() - inner, 2 * inner, 2 * inner)
    path.arcMoveTo(outer_rect, start)
    path.arcTo(outer_rect, start, span_deg)
    path.arcTo(inner_rect, start + span_deg, -span_deg)
    path.closeSubpath()
    return path


def _rounded_sector(
    c: QPointF, inner: float, outer: float, center_deg: float, span_deg: float, r: float
) -> QPainterPath:
    """``_sector`` with its four corners rounded by ``r``, inside the sharp sector.

    Built from geometry, no path boolean ops (they cost about 2.5 ms a frame while a slot's bulge
    springs, RD-48): each corner is an arc of radius ``r`` around a point ``r`` from both of its
    edges. On a radial edge that point lies on the edge's line moved ``r`` inward, at
    ``sqrt(R**2 - r**2)`` from the centre for a circle of radius ``R`` (``outer - r`` or
    ``inner + r``), so the gap between neighbours keeps its width at every radius. The outline:
    the outer arc and the inner arc between the corners' tangent points, the two edges, the four
    corners. Traversed clockwise on screen.
    """
    half = span_deg / 2
    r = min(r, (outer - inner) / 2 - 0.01)  # a thin sector (the arc growing): smaller corners
    if r <= 0.25 or (outer - r) <= r or (inner + r) <= r:
        return _sector(c, inner, outer, center_deg, span_deg)

    def at(angle_deg: float, radius: float) -> tuple[float, float]:
        p = polar(angle_deg, radius)
        return p.x, p.y

    a1, a2 = center_deg - half, center_deg + half  # the edges, compass degrees
    d1, d2 = at(a1, 1.0), at(a2, 1.0)  # outward along each edge
    n1, n2 = at(a1 + 90.0, 1.0), at(a2 - 90.0, 1.0)  # each edge's inward normal

    def corner(d: tuple[float, float], n: tuple[float, float], radius: float) -> QPointF:
        t = math.sqrt(radius * radius - r * r)
        return QPointF(c.x() + n[0] * r + d[0] * t, c.y() + n[1] * r + d[1] * t)

    q1o, q2o = corner(d1, n1, outer - r), corner(d2, n2, outer - r)
    q2i, q1i = corner(d2, n2, inner + r), corner(d1, n1, inner + r)

    def on_circle(q: QPointF, radius: float) -> QPointF:
        dx, dy = q.x() - c.x(), q.y() - c.y()
        k = radius / math.hypot(dx, dy)
        return QPointF(c.x() + dx * k, c.y() + dy * k)

    def off_edge(q: QPointF, n: tuple[float, float]) -> QPointF:
        return QPointF(q.x() - n[0] * r, q.y() - n[1] * r)

    def qt_angle(centre: QPointF, point: QPointF) -> float:
        return math.degrees(math.atan2(-(point.y() - centre.y()), point.x() - centre.x()))

    def arc(
        path: QPainterPath, centre: QPointF, radius: float, to: QPointF, clockwise: bool
    ) -> None:
        start = qt_angle(centre, path.currentPosition())
        sweep = (qt_angle(centre, to) - start) % 360.0
        if clockwise:
            sweep -= 360.0  # clockwise on screen is a negative sweep in Qt's sense
        box = QRectF(centre.x() - radius, centre.y() - radius, 2 * radius, 2 * radius)
        path.arcTo(box, start, sweep)

    path = QPainterPath()
    path.moveTo(off_edge(q1o, n1))
    arc(path, q1o, r, on_circle(q1o, outer), clockwise=True)
    arc(path, c, outer, on_circle(q2o, outer), clockwise=True)
    arc(path, q2o, r, off_edge(q2o, n2), clockwise=True)
    path.lineTo(off_edge(q2i, n2))
    arc(path, q2i, r, on_circle(q2i, inner), clockwise=True)
    arc(path, c, inner, on_circle(q1i, inner), clockwise=False)
    arc(path, q1i, r, off_edge(q1i, n1), clockwise=True)
    path.closeSubpath()
    return path


def _scaled(font: QFont, scale: float) -> QFont:
    """``font`` grown with the wheel (size L); never smaller than the type ramp's own size, so
    the Small wheel keeps readable text."""
    if scale <= 1.0:
        return font
    out = QFont(font)
    out.setPixelSize(round(font.pixelSize() * scale))
    return out


def _fitting(font: QFont, text: str, width: float) -> QFont:
    """``font``, or the first size up to ``HUB_STEP_DOWN_PX`` smaller at which ``text`` fits."""
    out = font
    for step in range(1, HUB_STEP_DOWN_PX + 1):
        if not text or QFontMetricsF(out).horizontalAdvance(text) <= width:
            break
        out = QFont(font)
        out.setPixelSize(max(1, font.pixelSize() - step))
    return out


def _mix(a: QColor, b: QColor, t: float) -> QColor:
    """Linear blend from ``a`` (t = 0) to ``b`` (t = 1), alpha included."""
    if t <= 0.0:
        return QColor(a)
    if t >= 1.0:
        return QColor(b)
    return QColor.fromRgbF(
        a.redF() + (b.redF() - a.redF()) * t,
        a.greenF() + (b.greenF() - a.greenF()) * t,
        a.blueF() + (b.blueF() - a.blueF()) * t,
        a.alphaF() + (b.alphaF() - a.alphaF()) * t,
    )
