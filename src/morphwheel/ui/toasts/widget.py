"""``ToastWidget``: one toast, drawn with the theme's tokens (phase-3 §5, §7, §8; U6; RD-60).

Rules:

- **Never a focus change.** The window has ``WindowDoesNotAcceptFocus`` (``WS_EX_NOACTIVATE``: a
  click never activates it) and ``WA_ShowWithoutActivating``; every button has ``NoFocus``. The
  user keeps typing in Explorer while the buttons stay clickable (M2 check 7).
- **Our own surface.** The window is frameless and translucent, and ``paintEvent`` draws the
  rounded surface and its border. The kind speaks through a badge drawn as shapes, never as font
  glyphs (RD-60): a solid disc in the kind's colour with a check or an exclamation mark, a
  triangle for the critical alert, a turning ring while working, and the app's own mark for a
  note from the app. The first action is the primary one, a pill in the mark's coral with its
  dark ink; the others are quiet. In High Contrast (C7) the surface is the system ``Window``
  color with a 2 px border, no transparency, and everything is an outline in the text colour.
- **Glass (RD-52):** where Windows draws it (``Glass.available``), the toast is Acrylic: the
  surface is painted as a tint (``GLASS_TINT`` of its colour) over the blur of what is behind it.
  If Windows refuses, or under High Contrast, the surface is solid as above.
  ``WA_TranslucentBackground`` is set before the first ``show``, which is why a toast is built
  from a fresh theme and never re-themed.
- **The countdown is on the close button (RD-60).** A toast that closes by itself shows a ring
  around its ✕ that empties as the time runs out; the pointer over the toast stops it, and it
  goes on from where it was (never under ``MIN_PAUSE_MS``). A Leave while the pointer is still
  inside (Qt sends one when the buttons under it are swapped) doesn't count. A sticky toast
  has no ring. The ring is redrawn every ``COUNTDOWN_FRAME_MS`` whatever the Animations
  setting says (RD-64): it is a clock, not decoration, and a clock that jumps once a second
  reads as broken. Both of its timers are precise ones, so the ring is empty exactly when the
  toast leaves.
- **Undo asks first, inside the toast (RD-60).** An action that carries a ``ToastConfirm`` turns
  the toast into its question: the title and body change, the buttons become the two answers,
  and a ``CONFIRM_MS`` countdown runs. The accepting answer fires the action and closes the
  toast; the other answer, or no answer, brings the result back with its time started again.
  No second window, no focus.
- **Motion (§8, RD-48, RD-60):** it appears rising 12 px on a spring (``motion.TOAST``) while
  fading in, glides on the same spring when the stack moves it (a toast above left), its batch
  bar slides between counts, a change of content fades in, and it leaves sinking ``EXIT_PX``
  while fading out over ``EXIT_MS`` on an ease-in; with animations off all of it is instant.
  The fade uses ``windowOpacity``: a toast is not a drop target, so the wheel's alpha-floor rule
  (C3) doesn't apply here. The animations are attributes with the widget as parent, so a fade
  can't be garbage-collected halfway and leave a ghost toast. ``hide()`` runs at the end of
  every dismiss.
- **The manager owns the position.** ``place`` sets the final spot; the rise is a scalar offset
  applied on each frame, so a relayout during the rise lands where the manager said. A toast
  whose own height changed (the question) says ``resized`` and is put at its new spot at once.
- **Plain text only.** A file name that looks like markup is shown as is.
- **No tooltips.** Toasts never show a second window (C1 spirit); the ✕ has an accessible name.
- Leading alignment and ``QLayout``s throughout, so the layout mirrors under RTL (D3a).
"""

from __future__ import annotations

import logging

from PySide6.QtCore import (
    QEasingCurve,
    QEvent,
    QPoint,
    QPointF,
    QRectF,
    QSize,
    Qt,
    QTimer,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QCursor,
    QEnterEvent,
    QFont,
    QFontMetrics,
    QGuiApplication,
    QHideEvent,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
    QShowEvent,
)
from PySide6.QtWidgets import (
    QAbstractButton,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from morphwheel.ui.icon import LOWER, PLATE, paint_app_icon
from morphwheel.ui.motion import CONTROL, TOAST, easing
from morphwheel.ui.theme import (
    FAST_MS,
    NO_GLASS,
    Glass,
    Motion,
    Scheme,
    Theme,
    text_on,
)
from morphwheel.ui.toasts.model import CONFIRM_MS, ToastAction, ToastKind, ToastModel

log = logging.getLogger("morphwheel.ui.toasts")

WIDTH = 360  # logical px
RADIUS = 12.0
GLASS_RADIUS = 8.0  # Windows rounds an Acrylic window itself, at this radius
BADGE_PX = 28  # the kind's mark
GLASS_TINT = 0.62  # the surface over Acrylic: enough to read, little enough to see the blur
RISE_PX = 12
EXIT_PX = 8  # how far it sinks while it leaves
EXIT_MS = 200
PADDING = (16, 16, 12, 16)
BUTTON_HEIGHT = 28
HEADER_SPACING = 12
TITLE_PX = 15
BODY_PX = 13
BAR_HEIGHT = 6
MIN_PAUSE_MS = 1_000  # the time left after a hover never drops under this
RING_FRAME_MS = 33  # the working ring, while animations are on
COUNTDOWN_FRAME_MS = 16  # the countdown ring, always (RD-64): about a frame of a 60 Hz screen
SPIN_DEG = 12.0  # the working ring's turn per frame: a turn in about a second

_RUNNING = QVariantAnimation.State.Running
_FLAGS = (
    Qt.WindowType.Tool
    | Qt.WindowType.FramelessWindowHint
    | Qt.WindowType.WindowStaysOnTopHint
    | Qt.WindowType.WindowDoesNotAcceptFocus
)
CLOSE_PX = 28
QUESTION = "?"  # the badge while the toast asks
_GLYPH = {  # the badge's meaning, as a character (tests and the accessible text)
    ToastKind.WORKING: "◌",
    ToastKind.SUCCESS: "✓",
    ToastKind.INFO: "✓",
    ToastKind.WARNING: "!",
    ToastKind.ERROR: "!",  # never an ✕: the close button is one
    ToastKind.CRITICAL: "⚠",
    ToastKind.HINT: "i",  # a note from the app: drawn as the app's mark
}


def _hex(color: QColor) -> str:
    return color.name(QColor.NameFormat.HexArgb)


_KIND_ROLE = {  # phase-3 §7: success, caution, critical; the brand while working (RD-60)
    ToastKind.WORKING: "brand",
    ToastKind.SUCCESS: "success",
    ToastKind.INFO: "text_secondary",
    ToastKind.WARNING: "caution",
    ToastKind.ERROR: "critical",
    ToastKind.CRITICAL: "critical",
    ToastKind.HINT: "brand",
}


def brand_color(theme: Theme) -> QColor:
    """The mark's coral; the system's highlight in High Contrast."""
    return QColor(theme.palette.accent) if theme.high_contrast else QColor(PLATE)


def kind_color(kind: ToastKind, theme: Theme) -> QColor:
    """The kind's colour: the badge's fill, the bar's fill."""
    role = _KIND_ROLE[kind]
    if role == "brand":
        return brand_color(theme)
    color: QColor = getattr(theme.palette, role)
    return QColor(color)


class ToastWidget(QWidget):
    dismissed = Signal(object)  # self, after hide()
    action_clicked = Signal(object)  # ToastAction; once per toast, then the toast is dismissed
    resized = Signal()  # its own height changed (the question came or went)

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
        self._hovered = False
        self._snap = False  # the next ``place`` jumps: the toast itself changed size
        self._asking: ToastAction | None = None  # the action whose question is showing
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
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)  # a coarse one may be 5 % late
        self._timer.timeout.connect(self._on_timeout)
        self._total_ms = model.duration_ms  # the countdown now running: the toast's or CONFIRM_MS
        self._remaining_ms = model.duration_ms
        self._ring = QTimer(self)  # redraws the countdown ring while the time runs
        self._ring.setInterval(COUNTDOWN_FRAME_MS)
        self._ring.setTimerType(Qt.TimerType.PreciseTimer)
        self._ring.timeout.connect(self._show_countdown)
        self._show_countdown()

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
        self._fade.setEasingCurve(QEasingCurve.Type.InQuad)  # leaves slowly, then faster
        self._fade.valueChanged.connect(self._on_fade)
        self._fade.finished.connect(self._finish)
        self._leave_opacity = 1.0
        self._swap = QVariantAnimation(self)  # 0 → 1: new content fading in
        self._swap.setStartValue(0.0)
        self._swap.setEndValue(1.0)
        self._swap.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._swap.valueChanged.connect(self._on_swap)
        self._swap.finished.connect(self._end_swap)

    # ----------------------------------------------------------------- building
    def _build(self, theme: Theme) -> None:
        p = theme.palette
        hc = theme.high_contrast
        self._kind_color = kind_color(self.model.kind, theme)
        self._surface = p.critical_bg if self.model.kind is ToastKind.CRITICAL else p.surface
        self._radius = 0.0 if hc else (GLASS_RADIUS if self.glass else RADIUS)
        text, secondary = _hex(p.text), _hex(p.text_secondary)
        self.primary_fill = brand_color(theme)  # the mark's coral under its own dark ink
        self.primary_text = QColor(p.text_on_accent) if hc else QColor(LOWER)
        radius = BUTTON_HEIGHT // 2
        if hc:  # the system's colours and 2 px outlines, as High Contrast expects
            buttons = (
                f" QPushButton {{ color: {text}; background: transparent;"
                f" border: 2px solid {_hex(p.outline_surface)}; border-radius: {radius}px;"
                " padding: 0 9px; }"
                f" QPushButton:hover, QPushButton:pressed {{ background: {_hex(p.accent)};"
                f" color: {_hex(p.text_on_accent)}; }}"
            )
        else:
            fill = _hex(self.primary_fill)
            fill_hover = _hex(self.primary_fill.lighter(110))
            buttons = (
                f" QPushButton {{ color: {text}; background: {_hex(_tinted(p.text, 0.07))};"
                f" border: none; border-radius: {radius}px; padding: 0 11px; }}"
                f" QPushButton:hover {{ background: {_hex(_tinted(p.text, 0.12))}; }}"
                f" QPushButton:pressed {{ background: {_hex(_tinted(p.text, 0.05))}; }}"
                f" QPushButton#primary {{ color: {_hex(self.primary_text)}; background: {fill}; }}"
                f" QPushButton#primary:hover {{ background: {fill_hover}; }}"
                f" QPushButton#primary:pressed {{ background: {fill}; }}"
            )
        self.setStyleSheet(
            f"QLabel {{ color: {text}; background: transparent; }}"
            f" QLabel#body {{ color: {secondary}; }}" + buttons
        )
        self._title_font = QFont(theme.fonts.toast_title)
        self._title_font.setPixelSize(TITLE_PX)
        self._body_font = QFont(theme.fonts.toast_body)
        self._body_font.setPixelSize(BODY_PX)
        self._button_font = QFont(theme.fonts.toast_title)
        self._button_font.setPixelSize(BODY_PX - 1)

        frame = QVBoxLayout(self)
        frame.setContentsMargins(0, 0, 0, 0)
        self._content = QWidget(self)  # everything but the surface: what a content change fades
        frame.addWidget(self._content)
        left, top, right, bottom = PADDING
        outer = QVBoxLayout(self._content)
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
        self.badge = _Badge(self.model.kind, self._kind_color, theme, self._motion)
        header.addWidget(self.badge, 0, Qt.AlignmentFlag.AlignTop)
        self._title = QLabel()
        self._title.setTextFormat(Qt.TextFormat.PlainText)  # file names are never markup
        self._title.setFont(self._title_font)
        self._title.setWordWrap(True)
        self._title.setAlignment(lead)
        header.addWidget(self._title, 1)
        ring = p.text if hc else brand_color(theme)
        self.close_button = _CloseButton(p.text_secondary, p.text, ring)
        self.close_button.setAccessibleName(self.tr("Dismiss"))
        self.close_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.close_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.close_button.clicked.connect(self.dismiss)
        header.addWidget(self.close_button, 0, Qt.AlignmentFlag.AlignTop)
        outer.addLayout(header)
        indent = BADGE_PX + header.spacing()  # the body sits under the title
        self._indent = indent
        line = QFontMetrics(self._title_font).height()
        self._title.setContentsMargins(0, max(0, (BADGE_PX - line) // 2), 0, 0)  # on the badge

        self._body = QLabel()
        self._body.setObjectName("body")
        self._body.setTextFormat(Qt.TextFormat.PlainText)
        self._body.setFont(self._body_font)
        self._body.setWordWrap(True)
        self._body.setAlignment(lead)
        self._body.setContentsMargins(0 if rtl else indent, 0, indent if rtl else 0, 0)
        outer.addWidget(self._body)

        track = _tinted(p.text, 0.12)
        self.bar = _Bar(self._kind_color, track, p.text if hc else None, self._motion)
        self.bar.setContentsMargins(0 if rtl else indent, 4, indent if rtl else 4, 2)
        outer.addWidget(self.bar)

        self._actions_row = self._row(self.model.actions)
        self.buttons: list[_ActionButton] = list(self._actions_row.findChildren(_ActionButton))
        self._actions_row.setVisible(bool(self.model.actions))
        outer.addWidget(self._actions_row)
        self.confirm_buttons: list[_ActionButton] = []
        self._confirm_row: QWidget | None = None

    def _row(self, actions: tuple[ToastAction, ...]) -> QWidget:
        """A row of buttons under the body: the first one is the one to take."""
        holder = QWidget()
        row = QHBoxLayout(holder)
        row.setSpacing(6)
        wanted = 0
        for index, action in enumerate(actions):
            button = _ActionButton(action)
            if index == 0 and not self.theme.high_contrast:
                button.setObjectName("primary")
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setFont(self._button_font)
            button.setFixedHeight(BUTTON_HEIGHT)
            button.clicked.connect(self._on_button)  # bound, no lambda: see ``manager.py``
            row.addWidget(button, 0)
            button.ensurePolished()
            wanted += button.sizeHint().width() + row.spacing()
        row.addStretch(1)
        # Under the title, like the body; a row too wide for that (three buttons, a longer
        # language) starts at the toast's edge instead of cutting a label.
        left, _, right, _ = PADDING
        indent = self._indent if wanted <= WIDTH - left - right - self._indent else 0
        rtl = self.layoutDirection() == Qt.LayoutDirection.RightToLeft
        row.setContentsMargins(0 if rtl else indent, 10, indent if rtl else 0, 0)
        return holder

    def sizeHint(self) -> QSize:
        """The height the content needs at the toast's fixed width. The layout's plain size hint
        takes each wrapping label's guess (the body's 64 px for its 48), and the spare height went
        to the title row: a tall gap under every title (seen 2026-11-29)."""
        layout = self._content.layout() if hasattr(self, "_content") else None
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
        action = button.action
        if button in self.confirm_buttons:
            if action.confirm is None or self._asking is None:
                self._stop_asking()  # the answer that keeps things as they are
                return
            action = self._asking  # the answer that goes ahead: the action that asked
        elif action.confirm is not None:
            self._ask(action)
            return
        log.debug("toast action: %s", action.kind.value)
        self.action_clicked.emit(action)
        self.dismiss()

    # ----------------------------------------------------------------- the question (RD-60)
    @property
    def asking(self) -> bool:
        """Whether the toast shows an action's question instead of its result."""
        return self._asking is not None

    def _ask(self, action: ToastAction) -> None:
        confirm = action.confirm
        if confirm is None:
            return
        self._asking = action
        self._title.setText(confirm.title)
        self._body.setText(confirm.body)
        self._body.setVisible(bool(confirm.body))
        self.badge.set_kind(ToastKind.WARNING, kind_color(ToastKind.WARNING, self.theme), QUESTION)
        answers = (
            ToastAction(action.kind, confirm.accept, action.payload, confirm),
            ToastAction(action.kind, confirm.cancel, action.payload),
        )
        self._confirm_row = self._row(answers)
        self.confirm_buttons = list(self._confirm_row.findChildren(_ActionButton))
        self._actions_row.hide()
        layout = self._content.layout()
        if layout is not None:
            layout.addWidget(self._confirm_row)
        self._confirm_row.show()  # a layout shows a late child only on the next loop turn
        self._restart_countdown(CONFIRM_MS)
        self._changed()

    def _stop_asking(self) -> None:
        """Back to the result: nothing was done, and its time starts again."""
        if self._asking is None:
            return
        self._asking = None
        if self._confirm_row is not None:
            self._confirm_row.hide()
            self._confirm_row.deleteLater()
            self._confirm_row = None
        self.confirm_buttons = []
        self.badge.set_kind(self.model.kind, self._kind_color)
        self.update_model(self.model)
        self._actions_row.setVisible(bool(self.model.actions))
        self._restart_countdown(self.model.duration_ms)
        self._changed()

    def _changed(self) -> None:
        """The content changed under the user's eyes: resize, tell the manager, fade it in."""
        self._snap = True
        layout = self._content.layout()
        if layout is not None:  # the labels' new text must be measured before the resize
            layout.invalidate()
            layout.activate()
        self.adjustSize()
        self.resized.emit()
        self._snap = False
        ms = self._motion.ms(FAST_MS)
        if ms == 0 or not self.isVisible():
            return
        self._swap.stop()
        effect = QGraphicsOpacityEffect(self._content)
        effect.setOpacity(0.0)
        self._content.setGraphicsEffect(effect)
        self._swap.setDuration(ms)
        self._swap.start()

    def _on_swap(self, value: object) -> None:
        effect = self._content.graphicsEffect()
        if isinstance(effect, QGraphicsOpacityEffect) and isinstance(value, (int, float)):
            effect.setOpacity(min(1.0, max(0.0, float(value))))

    def _end_swap(self) -> None:
        # an effect left on would cost every repaint
        self._content.setGraphicsEffect(None)  # type: ignore[arg-type]

    # ----------------------------------------------------------------- placing and motion
    def place(self, final: QPoint) -> None:
        """The manager's spot for this toast. During the rise the offset is still applied; a
        toast already shown glides there (RD-48), one not yet shown is put there, and so is one
        whose own size just changed (its bottom edge must not dip)."""
        target = QPoint(final)
        if self._glide.state() == _RUNNING and target == self._target and not self._snap:
            return  # already on its way there: don't restart the spring
        start = self._glide.currentValue() if self._glide.state() == _RUNNING else self._final
        same_screen = isinstance(start, QPoint) and QGuiApplication.screenAt(
            start
        ) is QGuiApplication.screenAt(target)
        moving = self.isVisible() and self._motion.enabled and target != self._final
        if moving and same_screen and not self._snap:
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
        if self._dismissing:
            return  # the leaving animation owns the spot and the opacity now
        self.move(self._final + QPoint(0, round(RISE_PX * fraction)))
        # the spring's overshoot never makes it more than opaque
        self.setWindowOpacity(min(1.0, max(0.0, 1.0 - fraction)))

    @property
    def _animations(self) -> tuple[QVariantAnimation, ...]:
        return (self._rise, self._fade, self._glide, self._swap, self.bar.slide)

    @property
    def settled(self) -> bool:
        return all(a.state() != _RUNNING for a in self._animations)

    def settle(self) -> None:
        """Jump to the end of any running animation (for tests)."""
        for animation in self._animations:
            if animation.state() == _RUNNING:
                animation.setCurrentTime(animation.duration())  # emits the end value

    # ----------------------------------------------------------------- timing
    def start_countdown(self) -> None:
        if self._remaining_ms > 0 and not self._dismissing and not self._hovered:
            self._timer.start(self._remaining_ms)
            self._ring.start()
        self._show_countdown()

    def _restart_countdown(self, total_ms: int) -> None:
        """A new countdown from the top (the question's, or the result's again)."""
        self._timer.stop()
        self._ring.stop()
        self._total_ms = total_ms
        self._remaining_ms = total_ms
        self.start_countdown()

    @property
    def counting_down(self) -> bool:
        return self._timer.isActive()

    @property
    def countdown_fraction(self) -> float | None:
        """The part of the time still left, 1 to 0; ``None`` for a toast that stays."""
        if self._total_ms <= 0:
            return None
        left = self._timer.remainingTime() if self._timer.isActive() else self._remaining_ms
        return min(1.0, max(0.0, left / self._total_ms))

    def _show_countdown(self) -> None:
        self.close_button.set_fraction(None if self._dismissing else self.countdown_fraction)

    def _on_timeout(self) -> None:
        self._ring.stop()
        self._remaining_ms = 0
        if self._asking is not None:  # nobody answered: nothing is done, the result is back
            self._stop_asking()
            return
        self.dismiss()

    def enterEvent(self, event: QEnterEvent) -> None:  # hover pauses
        self._hovered = True
        if self._timer.isActive():
            self._remaining_ms = max(MIN_PAUSE_MS, self._timer.remainingTime())
            self._timer.stop()
            self._ring.stop()
            self._show_countdown()
        super().enterEvent(event)

    def leaveEvent(self, event: QEvent) -> None:
        # Swapping the buttons under a resting pointer (Undo -> the question -> the result) hides
        # the widget it was on, and Qt then sends this window a Leave although the pointer never
        # left (seen on Windows, 2026-12-05). Only a pointer that is really outside resumes the
        # countdown.
        if not self.frameGeometry().contains(QCursor.pos()):
            self._hovered = False
            self.start_countdown()
        super().leaveEvent(event)

    # ----------------------------------------------------------------- leaving
    @property
    def dismissing(self) -> bool:
        return self._dismissing

    def dismiss(self) -> None:
        """Sink and fade out, then ``hide()`` and ``dismissed``. A second call is a no-op."""
        if self._dismissing:
            return
        self._stop_motion()
        for button in (*self.buttons, *self.confirm_buttons):
            button.setEnabled(False)
        ms = self._motion.ms(EXIT_MS)
        if ms == 0:
            self._finish()
            return
        self._leave_opacity = self.windowOpacity()
        self._fade.setDuration(ms)
        self._fade.start()

    def drop(self) -> None:
        """Hide at once, with no fade and no signal (the manager removes it itself)."""
        self._stop_motion()
        self._fade.stop()
        self.hide()

    def _stop_motion(self) -> None:
        self._dismissing = True
        self._timer.stop()
        self._ring.stop()
        self._rise.stop()
        self._glide.stop()
        self._swap.stop()
        self._end_swap()
        self._show_countdown()

    def _on_fade(self, value: object) -> None:
        if not isinstance(value, (int, float)):
            return
        left = min(1.0, max(0.0, float(value)))
        self.setWindowOpacity(self._leave_opacity * left)
        self.move(self._final + QPoint(0, round(EXIT_PX * (1.0 - left))))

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
            path.addRoundedRect(rect, self._radius, self._radius)
        surface = QColor(self._surface)
        if self.glass:  # a tint over the blur
            surface.setAlphaF(GLASS_TINT)
        painter.fillPath(path, surface)
        painter.setPen(QPen(self.theme.palette.outline_surface, width))
        painter.drawPath(path)
        painter.end()


def _round_pen(color: QColor, width: float) -> QPen:
    pen = QPen(color, width)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    return pen


class _Badge(QWidget):
    """The kind's mark, drawn as shapes (RD-60): a solid disc with a check or an exclamation
    mark, a triangle for the critical alert, a ring that turns while working, the app's mark for
    a note from the app. In High Contrast everything is an outline in the text colour."""

    def __init__(self, kind: ToastKind, color: QColor, theme: Theme, motion: Motion) -> None:
        super().__init__()
        self.kind = kind
        self._color = color
        self._theme = theme
        self._override = ""  # a glyph that replaces the kind's (the question mark)
        self._angle = 0.0
        self._spin = QTimer(self)  # turns the working ring, only while shown with animations on
        self._spin.setInterval(RING_FRAME_MS)
        self._spin.timeout.connect(self._turn)
        self._spins = motion.enabled
        self.setFixedSize(BADGE_PX, BADGE_PX)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    @property
    def glyph(self) -> str:
        return self._override or _GLYPH[self.kind]

    @property
    def spinning(self) -> bool:
        return self._spin.isActive()

    def set_kind(self, kind: ToastKind, color: QColor, glyph: str = "") -> None:
        self.kind = kind
        self._color = color
        self._override = glyph
        self._sync_spin()
        self.update()

    def showEvent(self, event: QShowEvent) -> None:
        self._sync_spin()
        super().showEvent(event)

    def hideEvent(self, event: QHideEvent) -> None:
        self._spin.stop()
        super().hideEvent(event)

    def _sync_spin(self) -> None:
        if self._spins and self.kind is ToastKind.WORKING and self.isVisible():
            self._spin.start()
        else:
            self._spin.stop()

    def _turn(self) -> None:
        self._angle = (self._angle + SPIN_DEG) % 360.0
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        hc = self._theme.high_contrast
        s = float(BADGE_PX)
        rect = QRectF(0.0, 0.0, s, s)
        glyph = self.glyph
        if glyph == "i" and not hc:
            paint_app_icon(painter, self.rect())  # a note from the app wears its mark
            painter.end()
            return
        if glyph == "◌":
            self._paint_working(painter, rect, hc)
            painter.end()
            return
        fill = QColor(self._color)
        if fill.alpha() < 255:  # the neutral kind's colour is a translucent text colour
            fill = _over(fill, self._theme.palette.surface)
        ink = self._theme.palette.text if hc else text_on(fill)
        shape = QPainterPath()
        if glyph == "⚠":
            shape.moveTo(s * 0.50, s * 0.14)
            shape.lineTo(s * 0.90, s * 0.82)
            shape.lineTo(s * 0.10, s * 0.82)
            shape.closeSubpath()
        else:
            shape.addEllipse(rect.adjusted(1.0, 1.0, -1.0, -1.0))
        if hc:
            painter.setPen(_round_pen(ink, 1.5))
            painter.setBrush(Qt.BrushStyle.NoBrush)
        else:  # the stroke rounds the triangle's corners
            painter.setPen(_round_pen(fill, 3.0 if glyph == "⚠" else 0.0))
            painter.setBrush(fill)
        painter.drawPath(shape)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(_round_pen(ink, 2.2))
        cx = s / 2
        if glyph == "✓":
            check = QPainterPath()
            check.moveTo(s * 0.30, s * 0.52)
            check.lineTo(s * 0.44, s * 0.66)
            check.lineTo(s * 0.71, s * 0.36)
            painter.drawPath(check)
        elif glyph == "i":  # High Contrast only
            painter.drawLine(QPointF(cx, s * 0.47), QPointF(cx, s * 0.70))
            painter.drawPoint(QPointF(cx, s * 0.30))
        elif glyph == QUESTION:
            font = QFont(self._theme.fonts.toast_title)
            font.setPixelSize(17)
            painter.setFont(font)
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, QUESTION)
        else:  # "!" on the disc, a little lower inside the triangle
            drop = s * 0.07 if glyph == "⚠" else 0.0
            painter.drawLine(QPointF(cx, s * 0.29 + drop), QPointF(cx, s * 0.53 + drop))
            painter.drawPoint(QPointF(cx, s * 0.70 + drop))
        painter.end()

    def _paint_working(self, painter: QPainter, rect: QRectF, hc: bool) -> None:
        ink = self._theme.palette.text if hc else self._color
        ring = rect.adjusted(4.0, 4.0, -4.0, -4.0)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(_tinted(ink, 0.22), 3.0))
        painter.drawEllipse(ring)
        painter.setPen(_round_pen(ink, 3.0))
        painter.drawArc(ring, round((90.0 - self._angle) * 16), -100 * 16)


class _CloseButton(QAbstractButton):
    """The ✕, drawn, with the countdown as a ring around it (RD-60): the ring empties as the
    toast's time runs out, and isn't there for a toast that stays."""

    def __init__(self, ink: QColor, hover_ink: QColor, ring: QColor) -> None:
        super().__init__()
        self._ink = ink
        self._hover_ink = hover_ink
        self._ring = ring
        self._fraction: float | None = None
        self.setFixedSize(CLOSE_PX, CLOSE_PX)  # a target a pointer can hit (T5)

    @property
    def fraction(self) -> float | None:
        return self._fraction

    def set_fraction(self, fraction: float | None) -> None:
        if fraction != self._fraction:
            self._fraction = fraction
            self.update()

    def enterEvent(self, event: QEnterEvent) -> None:
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event: QEvent) -> None:
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        ring = QRectF(self.rect()).adjusted(3.0, 3.0, -3.0, -3.0)
        hovered = self.underMouse() and self.isEnabled()
        if hovered:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(_tinted(self._hover_ink, 0.10))
            painter.drawEllipse(ring)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        if self._fraction is not None:
            painter.setPen(QPen(_tinted(self._hover_ink, 0.14), 2.0))
            painter.drawEllipse(ring)
            if self._fraction > 0.0:
                painter.setPen(_round_pen(self._ring, 2.0))
                painter.drawArc(ring, 90 * 16, round(360 * 16 * self._fraction))
        painter.setPen(_round_pen(self._hover_ink if hovered else self._ink, 1.5))
        c, r = ring.center(), 3.5
        painter.drawLine(QPointF(c.x() - r, c.y() - r), QPointF(c.x() + r, c.y() + r))
        painter.drawLine(QPointF(c.x() - r, c.y() + r), QPointF(c.x() + r, c.y() - r))
        painter.end()


def _tinted(color: QColor, alpha: float) -> QColor:
    out = QColor(color)
    out.setAlphaF(alpha)
    return out


def _over(color: QColor, under: QColor) -> QColor:
    """``color`` composited on ``under``, opaque."""
    a = color.alphaF()
    return QColor(
        round(color.red() * a + under.red() * (1 - a)),
        round(color.green() * a + under.green() * (1 - a)),
        round(color.blue() * a + under.blue() * (1 - a)),
    )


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
        self.setFixedHeight(BAR_HEIGHT + 6)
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
