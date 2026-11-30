"""Windows 11 controls for the settings window (RD-48, S8 file 15): a toggle switch, a segmented
picker and the wheel-size preview.

Rules:

- **Painted from the palette, never a stylesheet**, like the window's cards (RD-44): they follow
  Light, Dark and the Theme setting through ``PaletteChange``; under High Contrast they use the
  system roles (``Highlight``, ``HighlightedText``, ``WindowText``) with solid outlines.
- **The keyboard works as in Windows:** a toggle is one Tab stop that Space flips; a segmented
  picker is one Tab stop whose arrow keys move the choice (mirrored right to left), and each
  move is a click, so it writes once, like a pointer click. Focus draws a 2 px ring.
- **The same signals as the controls they replace:** ``Toggle`` is a checkable
  ``QAbstractButton`` (``clicked(bool)``, ``isChecked``, ``setChecked``); a ``Segmented`` keeps
  its segments in a ``QButtonGroup`` (``buttonClicked``, ``checkedId``, ``button(i).click()``).
- **Motion (S8 file 16):** a toggle's knob slides and its track blends between Off and On; a
  picker's selection card slides to the chosen segment; both on ``motion.CONTROL``. The state
  changes at once (``isChecked``, ``checkedId``): only the drawing moves. Without motion (the
  ``motion_enabled`` switch, read at each change) everything jumps, as before.
- Every string arrives translated; layouts mirror under RTL (D3a). No tooltips.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence

from PySide6.QtCore import QEvent, QRectF, QSize, Qt, QVariantAnimation
from PySide6.QtGui import (
    QColor,
    QEnterEvent,
    QFocusEvent,
    QFontMetrics,
    QGuiApplication,
    QImage,
    QKeyEvent,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPalette,
    QPen,
    QResizeEvent,
    QShowEvent,
)
from PySide6.QtWidgets import QAbstractButton, QButtonGroup, QHBoxLayout, QSizePolicy, QWidget

from morphwheel.core.catalog import SlotPos
from morphwheel.core.geometry import WheelGeometry
from morphwheel.settings.model import WHEEL_SIZES, WheelSize
from morphwheel.ui.motion import CONTROL, easing
from morphwheel.ui.theme import current_theme, luminance, text_on
from morphwheel.ui.wheel.renderer import Content, Frame, WheelRenderer, blank_layer

TRACK_W, TRACK_H = 40, 20  # Windows 11's ToggleSwitch
KNOB_OFF, KNOB_ON = 12, 14
TEXT_GAP = 12  # between a toggle's On/Off and its track
SEGMENT_H = 32
SEGMENT_PAD = 14  # each segment's text from its edges
SEGMENT_RADIUS = 6
PREVIEW_PX = 64  # the size preview's square
FOCUS_PX = 2


def _NO_MOTION() -> bool:
    return False


def high_contrast() -> bool:
    """Windows' High Contrast, as Qt reports it (both wrappers held, see ``settings_window``)."""
    style_hints = QGuiApplication.styleHints()
    accessibility = style_hints.accessibility()
    return accessibility.contrastPreference() == Qt.ContrastPreference.HighContrast


def _role(widget: QWidget, role: QPalette.ColorRole) -> QColor:
    return QColor(widget.palette().color(role))


def _faint(color: QColor, alpha: float) -> QColor:
    out = QColor(color)
    out.setAlphaF(alpha)
    return out


_KEYBOARD_REASONS = (
    Qt.FocusReason.TabFocusReason,
    Qt.FocusReason.BacktabFocusReason,
    Qt.FocusReason.ShortcutFocusReason,
)


def _focus_ring(p: QPainter, widget: QWidget, rect: QRectF, radius: float) -> None:
    """Windows draws the ring for keyboard focus only, never after a click."""
    if not widget.hasFocus() or not widget.property("keyboard_focus"):
        return
    p.setPen(QPen(_role(widget, QPalette.ColorRole.WindowText), FOCUS_PX))
    p.setBrush(Qt.BrushStyle.NoBrush)
    half = FOCUS_PX / 2
    p.drawRoundedRect(rect.adjusted(half, half, -half, -half), radius, radius)


# --------------------------------------------------------------------------- the toggle
class Toggle(QAbstractButton):
    """A switch with its state written beside it ("On" / "Off"), the track on the trailing side."""

    def __init__(
        self,
        on_text: str,
        off_text: str,
        motion_enabled: Callable[[], bool] = _NO_MOTION,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._on_text, self._off_text = on_text, off_text
        self._motion_enabled = motion_enabled
        self._pos = 0.0  # the knob: 0 at Off's end, 1 at On's (past 1 in the spring's overshoot)
        curve, self._slide_ms = easing(CONTROL)
        self.slide = QVariantAnimation(self)
        self.slide.setEasingCurve(curve)
        self.slide.valueChanged.connect(self._on_slide)
        self.setCheckable(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.toggled.connect(self._on_toggled)

    def focusInEvent(self, event: QFocusEvent) -> None:
        self.setProperty("keyboard_focus", event.reason() in _KEYBOARD_REASONS)
        super().focusInEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        self.setProperty("keyboard_focus", True)  # Space after a click: now it is the keyboard's
        super().keyPressEvent(event)

    @property
    def knob(self) -> float:
        """Where the knob is drawn, 0 (Off) to 1 (On)."""
        return self._pos

    def _on_toggled(self, checked: bool) -> None:
        target = 1.0 if checked else 0.0
        self.slide.stop()
        if self._motion_enabled() and self.isVisible():
            self.slide.setStartValue(self._pos)
            self.slide.setEndValue(target)
            self.slide.setDuration(self._slide_ms)
            self.slide.start()
        else:
            self._pos = target
            self.update()

    def _on_slide(self, value: object) -> None:
        if isinstance(value, (int, float)):
            self._pos = float(value)
            self.update()

    def sizeHint(self) -> QSize:
        metrics = QFontMetrics(self.font())
        text = max(
            metrics.horizontalAdvance(self._on_text), metrics.horizontalAdvance(self._off_text)
        )
        return QSize(text + TEXT_GAP + TRACK_W + 2 * FOCUS_PX, max(TRACK_H, metrics.height()) + 8)

    def minimumSizeHint(self) -> QSize:
        return self.sizeHint()

    @property
    def state_text(self) -> str:
        return self._on_text if self.isChecked() else self._off_text

    def paintEvent(self, event: QPaintEvent) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        rtl = self.layoutDirection() == Qt.LayoutDirection.RightToLeft
        rect = QRectF(self.rect())
        track = QRectF(0, 0, TRACK_W, TRACK_H)
        track.moveCenter(rect.center())
        if rtl:
            track.moveLeft(rect.left() + FOCUS_PX)
        else:
            track.moveRight(rect.right() - FOCUS_PX)
        text_rect = QRectF(rect)
        if rtl:
            text_rect.setLeft(track.right() + TEXT_GAP)
        else:
            text_rect.setRight(track.left() - TEXT_GAP)
        ink = _role(self, QPalette.ColorRole.WindowText)
        p.setPen(ink if self.isEnabled() else _faint(ink, 0.4))
        align = Qt.AlignmentFlag.AlignVCenter | (
            Qt.AlignmentFlag.AlignLeft if rtl else Qt.AlignmentFlag.AlignRight
        )
        p.drawText(text_rect, int(align), self.state_text)

        hc = high_contrast()
        pos = self._pos
        amount = min(1.0, max(0.0, pos))  # how much of On's look: the fill, the knob's colour
        accent = _role(self, QPalette.ColorRole.Highlight if hc else QPalette.ColorRole.Accent)
        radius = TRACK_H / 2
        inner = track.adjusted(0.5, 0.5, -0.5, -0.5)
        off_line = ink if hc else _faint(ink, 0.62)
        if amount < 1.0:  # Off's outline, fading as the fill comes in
            p.setPen(QPen(_faint(off_line, off_line.alphaF() * (1 - amount)), 1))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(inner, radius, radius)
        if amount > 0.0:
            p.setPen(Qt.PenStyle.NoPen if not hc else QPen(ink, 1))
            p.setBrush(_faint(accent, accent.alphaF() * amount))
            p.drawRoundedRect(inner, radius, radius)
        knob = KNOB_OFF + (KNOB_ON - KNOB_OFF) * amount
        # On, the knob sits at the trailing end of the track; mirrored right to left.
        start, end = track.left() + TRACK_H / 2, track.right() - TRACK_H / 2
        cx = start + (end - start) * (1 - pos if rtl else pos)
        p.setPen(Qt.PenStyle.NoPen)
        on_knob = _role(self, QPalette.ColorRole.HighlightedText) if hc else _on_accent(accent)
        off_knob = ink if hc else _faint(ink, 0.62)
        p.setBrush(on_knob if amount >= 0.5 else off_knob)
        p.drawEllipse(QRectF(cx - knob / 2, track.center().y() - knob / 2, knob, knob))
        _focus_ring(p, self, track.adjusted(-3, -3, 3, 3), radius + 3)
        p.end()


def _on_accent(accent: QColor) -> QColor:
    """White or black, whichever reads on ``accent`` (as the wheel's text on its accent)."""
    return text_on(accent)


# --------------------------------------------------------------------------- the segmented picker
class _Segment(QAbstractButton):
    def __init__(self, text: str) -> None:
        super().__init__()
        self.setText(text)
        self.setCheckable(True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)  # the picker is the one Tab stop
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def sizeHint(self) -> QSize:
        width = QFontMetrics(self.font()).horizontalAdvance(self.text())
        return QSize(width + 2 * SEGMENT_PAD, SEGMENT_H - 6)

    def paintEvent(self, event: QPaintEvent) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect())
        hc = high_contrast()
        ink = _role(self, QPalette.ColorRole.WindowText)
        if self.isChecked():
            pass  # the selection card is the picker's: it slides under the segments
        elif self.underMouse() and not hc:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(_faint(ink, 0.05))
            p.drawRoundedRect(rect, SEGMENT_RADIUS - 2, SEGMENT_RADIUS - 2)
        text = _role(self, QPalette.ColorRole.HighlightedText) if hc and self.isChecked() else ink
        p.setPen(text)
        font = self.font()
        font.setWeight(font.Weight.DemiBold if self.isChecked() else font.Weight.Normal)
        p.setFont(font)
        p.drawText(rect, Qt.AlignmentFlag.AlignCenter, self.text())
        p.end()

    def enterEvent(self, event: QEnterEvent) -> None:
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event: QEvent) -> None:
        self.update()
        super().leaveEvent(event)


class Segmented(QWidget):
    """Choices side by side on a track, one selected. One Tab stop; the arrow keys choose."""

    def __init__(
        self,
        labels: Sequence[str],
        motion_enabled: Callable[[], bool] = _NO_MOTION,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._motion_enabled = motion_enabled
        self._card: QRectF | None = None  # the selection card, where it is drawn
        curve, self._slide_ms = easing(CONTROL)
        self.slide = QVariantAnimation(self)
        self.slide.setEasingCurve(curve)
        self.slide.valueChanged.connect(self._on_slide)
        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        self.group.idToggled.connect(self._on_id_toggled)
        row = QHBoxLayout(self)
        row.setContentsMargins(3, 3, 3, 3)
        row.setSpacing(2)
        for index, label in enumerate(labels):
            segment = _Segment(label)
            self.group.addButton(segment, index)
            row.addWidget(segment)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

    @property
    def card(self) -> QRectF | None:
        """Where the selection card is drawn (``None`` before anything is chosen)."""
        return QRectF(self._card) if self._card is not None else None

    def _target(self) -> QRectF | None:
        button = self.group.checkedButton()
        return QRectF(button.geometry()) if button is not None else None

    def _on_id_toggled(self, index: int, checked: bool) -> None:
        if not checked:
            return
        button = self.group.button(index)
        if button is not None:  # what a screen reader says for the one Tab stop
            self.setAccessibleDescription(button.text())
        target = self._target()
        self.slide.stop()
        if (
            target is not None
            and self._card is not None
            and self._motion_enabled()
            and self.isVisible()
        ):
            self.slide.setStartValue(self._card)
            self.slide.setEndValue(target)
            self.slide.setDuration(self._slide_ms)
            self.slide.start()
        else:
            self._card = target
            self.update()

    def _on_slide(self, value: object) -> None:
        if isinstance(value, QRectF):
            self._card = QRectF(value)
            self.update()

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        if self.slide.state() != QVariantAnimation.State.Running:
            self._card = self._target()  # the layout moved the segments

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        if self.slide.state() != QVariantAnimation.State.Running:
            self._card = self._target()

    def focusInEvent(self, event: QFocusEvent) -> None:
        self.setProperty("keyboard_focus", event.reason() in _KEYBOARD_REASONS)
        super().focusInEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        key = event.key()
        buttons = self.group.buttons()
        if key in (Qt.Key.Key_Home, Qt.Key.Key_End) and buttons:
            self.setProperty("keyboard_focus", True)
            index = 0 if key == Qt.Key.Key_Home else len(buttons) - 1
            if index != self.group.checkedId():
                target_button = self.group.button(index)
                if target_button is not None:
                    target_button.click()
            event.accept()
            return
        if key not in (Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Up, Qt.Key.Key_Down):
            super().keyPressEvent(event)
            return
        self.setProperty("keyboard_focus", True)
        if key in (Qt.Key.Key_Up, Qt.Key.Key_Down):  # as a radio group: Down is next, Up back
            key = Qt.Key.Key_Right if key == Qt.Key.Key_Down else Qt.Key.Key_Left
            if self.layoutDirection() == Qt.LayoutDirection.RightToLeft:
                key = Qt.Key.Key_Left if key == Qt.Key.Key_Right else Qt.Key.Key_Right
        forward = (key == Qt.Key.Key_Right) != (
            self.layoutDirection() == Qt.LayoutDirection.RightToLeft
        )
        current = self.group.checkedId()
        if current < 0:  # nothing chosen yet: the first (or the last, going back)
            target = 0 if forward else len(buttons) - 1
        else:
            target = min(max(current + (1 if forward else -1), 0), len(buttons) - 1)
        if target != self.group.checkedId():
            button = self.group.button(target)
            if button is not None:
                button.click()  # a click: one write, as with the pointer
        event.accept()

    def paintEvent(self, event: QPaintEvent) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect())
        ink = _role(self, QPalette.ColorRole.WindowText)
        if high_contrast():
            p.setPen(QPen(ink, 1))
            p.setBrush(_role(self, QPalette.ColorRole.Window))
        else:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(_faint(ink, 0.06))
        p.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), SEGMENT_RADIUS, SEGMENT_RADIUS)
        if self._card is not None:
            if high_contrast():
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(_role(self, QPalette.ColorRole.Highlight))
            else:  # a raised card on the track, as iOS and Windows 11's selector bars do
                p.setPen(QPen(_faint(ink, 0.12), 1))
                window = _role(self, QPalette.ColorRole.Window)
                if luminance(window) < 0.5:  # Dark: raised means lighter, not the darker Base
                    p.setBrush(_faint(ink, 0.12))
                else:
                    p.setBrush(_role(self, QPalette.ColorRole.Base))
            card = SEGMENT_RADIUS - 2
            p.drawRoundedRect(self._card.adjusted(0.5, 0.5, -0.5, -0.5), card, card)
        _focus_ring(p, self, rect, SEGMENT_RADIUS)
        p.end()


# --------------------------------------------------------------------------- the size preview
LIT = Frame(bulge={SlotPos.N: 1.0})


class SizePreview(QWidget):
    """The wheel at the chosen size, drawn by the wheel's own renderer and scaled so that the
    three sizes keep their real proportions (Large fills the square). No labels: at this scale
    they would be a blur; the slots and the hub carry the shape, and the top slot is lit as if
    hovered, so the wheel holds on a card of its own colour (the dark disc on a dark card)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._size: WheelSize = "M"
        self._renderer = WheelRenderer()
        self._cached: tuple[tuple[object, ...], QImage] | None = None  # (key, image)
        self.setFixedSize(PREVIEW_PX, PREVIEW_PX)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    @property
    def wheel_size(self) -> WheelSize:
        return self._size

    def set_wheel_size(self, size: WheelSize) -> None:
        if size != self._size:
            self._size = size
            self.update()

    def changeEvent(self, event: QEvent) -> None:
        if event.type() == QEvent.Type.PaletteChange:
            self._cached = None  # the scheme changed: draw the wheel in the new one
            self.update()
        super().changeEvent(event)

    def drawn_diameter(self, size: WheelSize | None = None) -> float:
        """The disc's diameter in this widget for ``size`` (the tests' measure)."""
        largest = max(WheelGeometry.for_size(s).slot_outer_r for s in WHEEL_SIZES)
        g = WheelGeometry.for_size(size or self._size)
        return (PREVIEW_PX - 4) * g.slot_outer_r / largest

    def paintEvent(self, event: QPaintEvent) -> None:
        g = WheelGeometry.for_size(self._size)
        theme = current_theme(high_contrast())
        k = self.drawn_diameter() / (2 * g.slot_outer_r)
        dpr = self.devicePixelRatioF()
        key: tuple[object, ...] = (self._size, theme, round(dpr, 2))  # compared, not hashed
        image = self._cached[1] if self._cached is not None and self._cached[0] == key else None
        if image is None:
            side = QSize(g.window_size, g.window_size)
            image = blank_layer(side, dpr * k)
            painter = QPainter(image)
            self._renderer.paint_content(painter, side, dpr * k, theme, g, Content(None), LIT)
            painter.end()
            self._cached = (key, image)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        target = QRectF(0, 0, g.window_size * k, g.window_size * k)
        target.moveCenter(QRectF(self.rect()).center())
        clip = QPainterPath()
        clip.addRect(QRectF(self.rect()))
        p.setClipPath(clip)
        p.drawImage(target, image)
        p.end()
