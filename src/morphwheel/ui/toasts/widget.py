"""``ToastWidget``: one toast, drawn with the theme's tokens (phase-3 §5, §7, §8; U6).

Rules:

- **Never a focus change.** The window has ``WindowDoesNotAcceptFocus`` (``WS_EX_NOACTIVATE``: a
  click never activates it) and ``WA_ShowWithoutActivating``; every button has ``NoFocus``. The
  user keeps typing in Explorer while the buttons stay clickable (M2 check 7).
- **Our own surface.** The window is frameless and translucent, and ``paintEvent`` draws the
  rounded surface and its border. The kind speaks through a badge (RD-48, S8 file 15): its glyph
  on a circle tinted with the kind's colour, or a progress ring while working; the first action
  is the primary one, filled with the accent, the others quiet. In High Contrast (C7) the surface
  is the system ``Window`` color with a 2 px border, no transparency, and the badge an outline.
- **Glass (RD-52):** where Windows draws it (``Glass.available``), the toast is Acrylic: the
  surface is painted as a tint (``GLASS_TINT`` of its colour) over the blur of what is behind it.
  If Windows refuses, or under High Contrast, the surface is solid as above.
  ``WA_TranslucentBackground`` is set before the first ``show``, which is why a toast is built
  from a fresh theme and never re-themed.
- **Motion (§8, RD-48):** it appears rising 12 px on a spring (``motion.TOAST``) while fading in,
  glides on the same spring when the stack moves it (a toast above left), its batch bar slides
  between counts, and it leaves fading out over 167 ms; with animations off all of it is
  instant. The fade uses ``windowOpacity``: a toast is not a
  drop target, so the wheel's alpha-floor rule (C3) doesn't apply here. The animations are
  attributes with the widget as parent, so a fade can't be garbage-collected halfway and leave a
  ghost toast. ``hide()`` runs at the end of every dismiss.
- **The manager owns the position.** ``place`` sets the final spot; the rise is a scalar offset
  applied on each frame, so a relayout during the rise lands where the manager said.
- **Plain text only.** A file name that looks like markup is shown as is.
- **No tooltips.** Toasts never show a second window (C1 spirit); the ✕ has an accessible name.
- Leading alignment and ``QLayout``s throughout, so the layout mirrors under RTL (D3a).
"""

from __future__ import annotations

import logging

from PySide6.QtCore import QEvent, QPoint, QRectF, QSize, Qt, QTimer, QVariantAnimation, Signal
from PySide6.QtGui import (
    QColor,
    QEnterEvent,
    QFont,
    QFontMetrics,
    QGuiApplication,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
)
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPushButton,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from morphwheel.ui.motion import CONTROL, TOAST, easing
from morphwheel.ui.theme import (
    EASING,
    FAST_MS,
    NO_GLASS,
    Glass,
    Motion,
    Palette,
    Scheme,
    Theme,
    readable_fill,
)
from morphwheel.ui.toasts.model import ToastAction, ToastKind, ToastModel

log = logging.getLogger("morphwheel.ui.toasts")

WIDTH = 360  # logical px
RADIUS = 8.0
BADGE_PX = 24  # the kind's tinted circle
GLASS_TINT = 0.62  # the surface over Acrylic: enough to read, little enough to see the blur
BADGE_TINT = 0.16  # its fill: the kind's colour at this alpha
RISE_PX = 12
PADDING = (16, 14, 12, 14)
BUTTON_RADIUS = 4  # Windows 11's control corners
HEADER_SPACING = 10
BAR_HEIGHT = 4
MIN_PAUSE_MS = 1_000  # the time left after a hover never drops under this

_RUNNING = QVariantAnimation.State.Running
_FLAGS = (
    Qt.WindowType.Tool
    | Qt.WindowType.FramelessWindowHint
    | Qt.WindowType.WindowStaysOnTopHint
    | Qt.WindowType.WindowDoesNotAcceptFocus
)
_GLYPH = {
    ToastKind.WORKING: "◌",
    ToastKind.SUCCESS: "✓",
    ToastKind.INFO: "✓",
    ToastKind.WARNING: "!",
    ToastKind.ERROR: "✕",
    ToastKind.CRITICAL: "⚠",
    ToastKind.HINT: "◎",  # the wheel itself is speaking
}


def _hex(color: QColor) -> str:
    return color.name(QColor.NameFormat.HexArgb)


_KIND_ROLE = {  # phase-3 §7: success, caution, critical; the accent while working
    ToastKind.WORKING: "accent",
    ToastKind.SUCCESS: "success",
    ToastKind.INFO: "text_secondary",
    ToastKind.WARNING: "caution",
    ToastKind.ERROR: "critical",
    ToastKind.CRITICAL: "critical",
    ToastKind.HINT: "accent",
}


def kind_color(kind: ToastKind, palette: Palette) -> QColor:
    """The kind's color role, from the palette: the badge's glyph and tint, the bar's fill."""
    color: QColor = getattr(palette, _KIND_ROLE[kind])
    return color


class ToastWidget(QWidget):
    dismissed = Signal(object)  # self, after hide()
    action_clicked = Signal(object)  # ToastAction; once per toast, then the toast is dismissed

    def __init__(
        self, model: ToastModel, theme: Theme, motion: Motion, glass: Glass = NO_GLASS
    ) -> None:
        super().__init__(None, _FLAGS)
        self.model = model
        self.key: str | None = None
        self.theme = theme
        self._motion = motion
        self._final = QPoint()
        self._target = QPoint()  # where the manager put it; _final glides toward it
        self._dismissing = False
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        if not theme.high_contrast:
            self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.glass = False  # Acrylic under the surface (RD-52)
        if not theme.high_contrast and glass.available():
            dark = theme.scheme is Scheme.DARK
            self.glass = glass.apply(int(self.winId()), "acrylic", dark)
        self.setFixedWidth(WIDTH)
        self._build(theme)
        self.update_model(model)
        self.adjustSize()

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.dismiss)
        self._remaining_ms = model.duration_ms

        spring, self._spring_ms = easing(TOAST)
        self._rise = QVariantAnimation(self)  # 1 → 0: the fraction of the rise still to go
        self._rise.setStartValue(1.0)
        self._rise.setEndValue(0.0)
        self._rise.setEasingCurve(spring)
        self._rise.valueChanged.connect(self._on_rise)
        self._glide = QVariantAnimation(self)  # the spot, when the stack moves a shown toast
        self._glide.setEasingCurve(spring)
        self._glide.valueChanged.connect(self._on_glide)
        self._fade = QVariantAnimation(self)  # 1 → 0: the opacity while leaving
        self._fade.setStartValue(1.0)
        self._fade.setEndValue(0.0)
        self._fade.setEasingCurve(EASING)
        self._fade.valueChanged.connect(self._on_fade)
        self._fade.finished.connect(self._finish)

    # ----------------------------------------------------------------- building
    def _build(self, theme: Theme) -> None:
        p = theme.palette
        fonts = theme.fonts
        self._kind_color = kind_color(self.model.kind, p)
        self._surface = p.critical_bg if self.model.kind is ToastKind.CRITICAL else p.surface
        border_px = int(theme.border_width)
        text, secondary = _hex(p.text), _hex(p.text_secondary)
        on_accent, outline = _hex(p.text_on_accent), _hex(p.outline_surface)
        hover = _hex(_tinted(p.text, 0.08))  # a quiet button's hover: the text, faintly
        pressed = _hex(_tinted(p.text, 0.04))
        hover_text = text
        if theme.high_contrast:  # the system's selection colours, as High Contrast expects
            hover, pressed, hover_text = _hex(p.accent), _hex(p.accent), _hex(p.text_on_accent)
        fill = readable_fill(p.accent, p.text_on_accent, theme.scheme)  # AA on the button
        self.primary_fill = fill
        accent = _hex(fill)
        accent_hover = _hex(fill.lighter(108) if theme.scheme is Scheme.DARK else fill.darker(108))
        radius, pad = BUTTON_RADIUS, "5px 12px"
        self.setStyleSheet(
            f"QLabel {{ color: {text}; background: transparent; }}"
            f" QLabel#body {{ color: {secondary}; }}"
            " QToolButton { background: transparent; border: none; padding: 0;"
            f" color: {secondary}; }}"
            f" QToolButton:hover {{ color: {text}; }}"
            f" QPushButton {{ color: {text}; background: transparent;"
            f" border: {border_px}px solid {outline}; border-radius: {radius}px; padding: {pad}; }}"
            f" QPushButton:hover {{ background: {hover}; color: {hover_text}; }}"
            f" QPushButton:pressed {{ background: {pressed}; }}"
            f" QPushButton#primary {{ color: {on_accent}; background: {accent};"
            f" border-color: {accent}; }}"
            f" QPushButton#primary:hover {{ background: {accent_hover};"
            f" border-color: {accent_hover}; }}"
        )
        left, top, right, bottom = PADDING
        outer = QVBoxLayout(self)
        outer.setContentsMargins(left, top, right, bottom)
        outer.setSpacing(4)

        # A QLabel aligns "leading" by its own text's script, so a Latin file name would sit
        # left under a right-to-left title (D3a): the edge is the layout's, absolutely.
        rtl = self.layoutDirection() == Qt.LayoutDirection.RightToLeft
        lead = (
            (Qt.AlignmentFlag.AlignRight if rtl else Qt.AlignmentFlag.AlignLeft)
            | Qt.AlignmentFlag.AlignAbsolute
            | Qt.AlignmentFlag.AlignTop
        )
        header = QHBoxLayout()
        header.setSpacing(HEADER_SPACING)
        self.badge = _Badge(self.model.kind, self._kind_color, theme)
        header.addWidget(self.badge, 0, Qt.AlignmentFlag.AlignTop)
        self._title = QLabel()
        self._title.setTextFormat(Qt.TextFormat.PlainText)  # file names are never markup
        self._title.setFont(fonts.toast_title)
        self._title.setWordWrap(True)
        self._title.setAlignment(lead)
        header.addWidget(self._title, 1)
        self.close_button = QToolButton()
        self.close_button.setText("✕")
        self.close_button.setAccessibleName(self.tr("Dismiss"))
        self.close_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.close_button.setAutoRaise(True)
        self.close_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.close_button.clicked.connect(self.dismiss)
        header.addWidget(self.close_button, 0, Qt.AlignmentFlag.AlignTop)
        outer.addLayout(header)
        indent = BADGE_PX + header.spacing()  # the body sits under the title
        line = QFontMetrics(fonts.toast_title).height()
        self._title.setContentsMargins(0, max(0, (BADGE_PX - line) // 2), 0, 0)  # on the badge

        self._body = QLabel()
        self._body.setObjectName("body")
        self._body.setTextFormat(Qt.TextFormat.PlainText)
        self._body.setFont(fonts.toast_body)
        self._body.setWordWrap(True)
        self._body.setAlignment(lead)
        self._body.setContentsMargins(0 if rtl else indent, 0, indent if rtl else 0, 0)
        outer.addWidget(self._body)

        self.bar = _Bar(
            self._kind_color, p.outline, p.text if theme.high_contrast else None, self._motion
        )
        self.bar.setContentsMargins(0 if rtl else indent, 2, indent if rtl else 0, 2)
        outer.addWidget(self.bar)

        self.buttons: list[_ActionButton] = []
        if self.model.actions:
            row = QHBoxLayout()
            row.setSpacing(8)
            row.setContentsMargins(indent, 8, 0, 0)
            for index, action in enumerate(self.model.actions):
                button = _ActionButton(action)
                if index == 0 and not theme.high_contrast:
                    button.setObjectName("primary")  # the first action is the one to take
                button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
                button.setCursor(Qt.CursorShape.PointingHandCursor)
                button.setFont(fonts.toast_body)
                button.clicked.connect(self._on_button)  # bound, no lambda: see ``manager.py``
                row.addWidget(button, 0)
                self.buttons.append(button)
            row.addStretch(1)
            outer.addLayout(row)

    def sizeHint(self) -> QSize:
        """The height the content needs at the toast's fixed width. The layout's plain size hint
        takes each wrapping label's guess (the body's 64 px for its 48), and the spare height went
        to the title row: a tall gap under every title (seen 2026-11-29)."""
        layout = self.layout()
        if layout is None or not layout.hasHeightForWidth():
            return super().sizeHint()
        return QSize(WIDTH, layout.totalHeightForWidth(WIDTH))

    # ----------------------------------------------------------------- content
    def update_model(self, model: ToastModel) -> None:
        """Replace the text in place (a working toast's progress). The manager re-lays out."""
        self.model = model
        self._title.setText(model.title)
        self._body.setText(model.body)
        self._body.setVisible(bool(model.body))
        progress = model.progress
        # A batch shows its bar with or without animations (RD-43, S8-6): it fills in steps,
        # which isn't motion, and the "5 / 12" text stays beside it.
        self.bar.setVisible(progress is not None)
        if progress is not None:
            self.bar.set_progress(progress.done, progress.total)

    def _on_button(self) -> None:
        button = self.sender()
        if not isinstance(button, _ActionButton) or self._dismissing:
            return  # a second click during the fade would act twice (Undo: "Not undone")
        log.debug("toast action: %s", button.action.kind.value)
        self.action_clicked.emit(button.action)
        self.dismiss()

    # ----------------------------------------------------------------- placing and motion
    def place(self, final: QPoint) -> None:
        """The manager's spot for this toast. During the rise the offset is still applied; a
        toast already shown glides there (RD-48), one not yet shown is put there."""
        target = QPoint(final)
        if self._glide.state() == _RUNNING and target == self._target:
            return  # already on its way there: don't restart the spring
        start = self._glide.currentValue() if self._glide.state() == _RUNNING else self._final
        same_screen = isinstance(start, QPoint) and QGuiApplication.screenAt(
            start
        ) is QGuiApplication.screenAt(target)
        if self.isVisible() and self._motion.enabled and target != self._final and same_screen:
            self._glide.stop()
            self._glide.setStartValue(start)
            self._glide.setEndValue(target)
            self._glide.setDuration(self._spring_ms)
            self._target = target
            self._glide.start()
            return
        self._glide.stop()
        self._final = target
        self._target = target
        self._apply_rise(self._rise_fraction())

    @property
    def target(self) -> QPoint:
        """Where the manager put it (``pos`` reaches it when the glide and the rise end)."""
        return QPoint(self._target)

    def _rise_fraction(self) -> float:
        if self._rise.state() != _RUNNING:
            return 0.0
        value = self._rise.currentValue()
        return float(value) if isinstance(value, (int, float)) else 0.0

    def _on_glide(self, value: object) -> None:
        if isinstance(value, QPoint):
            self._final = QPoint(value)
            self._apply_rise(self._rise_fraction())

    def appear(self) -> None:
        """Show at the final spot, rising and fading in (instant when animations are off)."""
        ms = self._spring_ms if self._motion.enabled else 0
        self._apply_rise(1.0 if ms else 0.0)
        self.show()
        if ms:
            self._rise.setDuration(ms)
            self._rise.start()

    def _on_rise(self, value: object) -> None:
        self._apply_rise(float(value))  # type: ignore[arg-type]

    def _apply_rise(self, fraction: float) -> None:
        self.move(self._final + QPoint(0, round(RISE_PX * fraction)))
        if not self._dismissing:  # the spring's overshoot never makes it more than opaque
            self.setWindowOpacity(min(1.0, max(0.0, 1.0 - fraction)))

    @property
    def settled(self) -> bool:
        animations = (self._rise, self._fade, self._glide, self.bar.slide)
        return all(a.state() != _RUNNING for a in animations)

    def settle(self) -> None:
        """Jump to the end of any running animation (for tests)."""
        for animation in (self._rise, self._fade, self._glide, self.bar.slide):
            if animation.state() == _RUNNING:
                animation.setCurrentTime(animation.duration())  # emits the end value

    # ----------------------------------------------------------------- timing
    def start_countdown(self) -> None:
        if self._remaining_ms > 0 and not self._dismissing:
            self._timer.start(self._remaining_ms)

    @property
    def counting_down(self) -> bool:
        return self._timer.isActive()

    def enterEvent(self, event: QEnterEvent) -> None:  # hover pauses
        if self._timer.isActive():
            self._remaining_ms = max(MIN_PAUSE_MS, self._timer.remainingTime())
            self._timer.stop()
        super().enterEvent(event)

    def leaveEvent(self, event: QEvent) -> None:
        self.start_countdown()
        super().leaveEvent(event)

    # ----------------------------------------------------------------- leaving
    @property
    def dismissing(self) -> bool:
        return self._dismissing

    def dismiss(self) -> None:
        """Fade out, then ``hide()`` and ``dismissed``. A second call is a no-op."""
        if self._dismissing:
            return
        self._stop_motion()
        for button in self.buttons:
            button.setEnabled(False)
        ms = self._motion.ms(FAST_MS)
        if ms == 0:
            self._finish()
            return
        self._fade.setDuration(ms)
        self._fade.setStartValue(self.windowOpacity())
        self._fade.start()

    def drop(self) -> None:
        """Hide at once, with no fade and no signal (the manager removes it itself)."""
        self._stop_motion()
        self._fade.stop()
        self.hide()

    def _stop_motion(self) -> None:
        self._dismissing = True
        self._timer.stop()
        self._rise.stop()
        self._glide.stop()

    def _on_fade(self, value: object) -> None:
        self.setWindowOpacity(float(value))  # type: ignore[arg-type]

    def _finish(self) -> None:
        self.hide()
        self.dismissed.emit(self)

    # ----------------------------------------------------------------- painting
    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        width = self.theme.border_width
        inset = width / 2
        rect = QRectF(self.rect()).adjusted(inset, inset, -inset, -inset)
        path = QPainterPath()
        if self.theme.high_contrast:
            path.addRect(rect)  # opaque window: no transparent corners to show
        else:
            path.addRoundedRect(rect, RADIUS, RADIUS)
        surface = QColor(self._surface)
        if self.glass:  # a tint over the blur
            surface.setAlphaF(GLASS_TINT)
        painter.fillPath(path, surface)
        painter.setPen(QPen(self.theme.palette.outline_surface, width))
        painter.drawPath(path)
        painter.end()


class _Badge(QWidget):
    """The kind's mark: its glyph on a tinted circle, or a progress ring while working. In High
    Contrast the circle is an outline in the text colour and nothing is tinted."""

    def __init__(self, kind: ToastKind, color: QColor, theme: Theme) -> None:
        super().__init__()
        self.kind = kind
        self._color = color
        self._theme = theme
        self.setFixedSize(BADGE_PX, BADGE_PX)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    @property
    def glyph(self) -> str:
        return _GLYPH[self.kind]

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        hc = self._theme.high_contrast
        ink = self._theme.palette.text if hc else self._color
        if hc:
            painter.setPen(QPen(ink, 1.0))
            painter.setBrush(Qt.BrushStyle.NoBrush)
        else:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(_tinted(self._color, BADGE_TINT))
        painter.drawEllipse(rect)
        if self.kind is ToastKind.WORKING:  # a ring with a gap: progress, not a result
            ring = rect.adjusted(6.0, 6.0, -6.0, -6.0)
            pen = QPen(ink, 2.0)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawArc(ring, 90 * 16, -270 * 16)
        else:
            painter.setPen(ink)
            font = QFont(self._theme.fonts.toast_title)
            font.setPixelSize(13)
            painter.setFont(font)
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, self.glyph)
        painter.end()


def _tinted(color: QColor, alpha: float) -> QColor:
    out = QColor(color)
    out.setAlphaF(alpha)
    return out


class _ActionButton(QPushButton):
    def __init__(self, action: ToastAction) -> None:
        super().__init__(action.label)
        self.action = action


class _Bar(QWidget):
    """The batch progress bar (phase-3 §8): a track with a fill, no shimmer. The fill slides to
    each new count on a spring (RD-48); with animations off it steps."""

    def __init__(self, fill: QColor, track: QColor, outline: QColor | None, motion: Motion) -> None:
        super().__init__()
        self._fill = fill
        self._track = track
        self._outline = outline  # High Contrast: a visible edge instead of a faint track
        self._motion = motion
        self._done = 0
        self._total = 1
        self._shown = 0.0  # the fraction drawn, which the slide moves toward done / total
        curve, self._slide_ms = easing(CONTROL)
        self.slide = QVariantAnimation(self)
        self.slide.setEasingCurve(curve)
        self.slide.valueChanged.connect(self._on_slide)
        self.setFixedHeight(BAR_HEIGHT + 4)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    @property
    def progress(self) -> tuple[int, int]:
        return self._done, self._total

    @property
    def shown_fraction(self) -> float:
        return self._shown

    def set_progress(self, done: int, total: int) -> None:
        first = self._done == 0 and self._shown == 0.0
        self._done, self._total = done, max(total, 1)
        target = min(1.0, self._done / self._total)
        if not self._motion.enabled or first or not self.isVisible():
            self.slide.stop()
            self._shown = target
            self.update()
            return
        self.slide.stop()
        self.slide.setStartValue(self._shown)
        self.slide.setEndValue(target)
        self.slide.setDuration(self._slide_ms)
        self.slide.start()

    def _on_slide(self, value: object) -> None:
        if isinstance(value, (int, float)):
            self._shown = min(1.0, max(0.0, float(value)))
            self.update()

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        area = self.contentsRect()
        track = QRectF(area.x(), area.center().y() - BAR_HEIGHT / 2, area.width(), BAR_HEIGHT)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(self._track)
        painter.drawRoundedRect(track, BAR_HEIGHT / 2, BAR_HEIGHT / 2)
        fill = QRectF(track)
        if self.layoutDirection() == Qt.LayoutDirection.RightToLeft:
            fill.setLeft(track.right() - track.width() * self._shown)
        else:
            fill.setWidth(track.width() * self._shown)
        painter.setBrush(self._fill)
        painter.drawRoundedRect(fill, BAR_HEIGHT / 2, BAR_HEIGHT / 2)
        if self._outline is not None:
            painter.setPen(QPen(self._outline, 1))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(track, BAR_HEIGHT / 2, BAR_HEIGHT / 2)
        painter.end()
