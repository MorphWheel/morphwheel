"""The "How to use" window (RD-57; audit F1 to F4): the gesture in three drawn steps, and what to
check when the wheel doesn't appear.

Rules:

- **A plain, focusable window,** never shown during a drag (the app refuses while the wheel is
  up, C1): activating a window would end Explorer's drag. Esc and Close hide it; one window,
  reused.
- **The pictures are painted, the words are labels.** Each step is a small picture drawn from the
  window's palette (so it follows Light, Dark and High Contrast) over a caption a screen reader
  can read; the pictures carry no text of their own except the key's name.
- **Reached from three places:** the first-run bubble, the tray menu and Settings' About page.
- The steps sit in a row that mirrors under RTL by itself. Every string goes through
  ``translate("Help", …)`` (D3a).
"""

from __future__ import annotations

from typing import Literal

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QKeyEvent,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPalette,
    QPen,
    QPolygonF,
)
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from morphwheel.i18n import translate
from morphwheel.settings.model import TriggerKey
from morphwheel.ui.dialogs import bring_to_front
from morphwheel.ui.icon import Wedge, wedge_path
from morphwheel.ui.text import trigger_key_label

StepKind = Literal["drag", "key", "drop"]

PICTURE = QSize(132, 96)
WINDOW_WIDTH = 520
PADDING = 24
WHEEL_SLOTS = 8
# The pointer's outline, from its tip, in pixels.
_POINTER = ((0, 0), (0, 16), (4.5, 12), (7.5, 18.5), (10, 17.3), (7, 11), (12, 11))


def _faint(color: QColor, alpha: float) -> QColor:
    out = QColor(color)
    out.setAlphaF(alpha)
    return out


class StepPicture(QWidget):
    """One step, drawn: a file under the pointer, the key, or the wheel with one slot lit."""

    def __init__(self, kind: StepKind, key_label: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.kind: StepKind = kind
        self.key_label = key_label
        self.setFixedSize(PICTURE)

    def sizeHint(self) -> QSize:
        return PICTURE

    def paintEvent(self, event: QPaintEvent) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        ink = self.palette().color(QPalette.ColorRole.WindowText)
        accent = self.palette().color(QPalette.ColorRole.Highlight)
        centre = QRectF(self.rect()).center()
        if self.kind == "drag":
            self._paint_file(p, centre + QPointF(-6, -2), ink)
            self._paint_pointer(p, centre + QPointF(8, 8), ink)
        elif self.kind == "key":
            self._paint_key(p, centre, ink)
        else:
            self._paint_wheel(p, centre, ink, accent)
            self._paint_pointer(p, centre + QPointF(-3, -36), ink)
        p.end()

    def _paint_file(self, p: QPainter, c: QPointF, ink: QColor) -> None:
        w, h, fold = 44.0, 56.0, 12.0
        x, y = c.x() - w / 2, c.y() - h / 2
        sheet = QPainterPath()
        sheet.moveTo(x, y)
        sheet.lineTo(x + w - fold, y)
        sheet.lineTo(x + w, y + fold)
        sheet.lineTo(x + w, y + h)
        sheet.lineTo(x, y + h)
        sheet.closeSubpath()
        p.setPen(QPen(ink, 1.5))
        p.setBrush(_faint(ink, 0.08))
        p.drawPath(sheet)
        p.drawLine(QPointF(x + w - fold, y), QPointF(x + w - fold, y + fold))
        p.drawLine(QPointF(x + w - fold, y + fold), QPointF(x + w, y + fold))
        # A picture on the sheet: a sun and a hill.
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(_faint(ink, 0.45))
        p.drawEllipse(QPointF(x + 13, y + 22), 4, 4)
        hill = QPolygonF([QPointF(x + 6, y + 46), QPointF(x + 20, y + 30), QPointF(x + 38, y + 46)])
        p.drawPolygon(hill)
        # Three short strokes behind it: it is moving.
        p.setPen(QPen(_faint(ink, 0.45), 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        for i, length in enumerate((12.0, 18.0, 12.0)):
            yy = c.y() - 14 + i * 14
            p.drawLine(QPointF(x - 10 - length, yy), QPointF(x - 10, yy))

    def _paint_pointer(self, p: QPainter, tip: QPointF, ink: QColor) -> None:
        shape = QPolygonF([QPointF(tip.x() + dx, tip.y() + dy) for dx, dy in _POINTER])
        back = self.palette().color(QPalette.ColorRole.Window)
        pen = QPen(back, 2.0)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        p.setBrush(ink)
        p.drawPolygon(shape)

    def _paint_key(self, p: QPainter, c: QPointF, ink: QColor) -> None:
        w, h = 92.0, 46.0
        cap = QRectF(c.x() - w / 2, c.y() - h / 2 - 2, w, h)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(_faint(ink, 0.35))
        p.drawRoundedRect(cap.translated(0, 4), 8, 8)  # the key's side
        p.setPen(QPen(ink, 1.5))
        p.setBrush(self.palette().color(QPalette.ColorRole.Window))
        p.drawRoundedRect(cap, 8, 8)
        font = QFont(self.font())
        font.setWeight(QFont.Weight.DemiBold)
        font.setPixelSize(16)
        p.setFont(font)
        p.setPen(ink)
        p.drawText(cap, Qt.AlignmentFlag.AlignCenter, self.key_label)

    def _paint_wheel(self, p: QPainter, c: QPointF, ink: QColor, accent: QColor) -> None:
        r0, r1 = 13.0, 40.0
        step = 360 / WHEEL_SLOTS
        span = step - 7.0
        for i in range(WHEEL_SLOTS):
            mid = 90.0 - i * step  # the first one north, then clockwise
            lit = i == 0
            path = wedge_path(Wedge(c.x(), c.y(), r0, r1, mid - span / 2, span, 0.0))
            p.setPen(QPen(accent if lit else _faint(ink, 0.55), 1.2))
            p.setBrush(accent if lit else _faint(ink, 0.08))
            p.drawPath(path)


class _Step(QWidget):
    def __init__(self, number: int, picture: StepPicture, text: str) -> None:
        super().__init__()
        self.picture = picture
        self.caption = QLabel(f"{number}. {text}")
        self.caption.setWordWrap(True)
        self.caption.setAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(8)
        column.addWidget(picture, 0, Qt.AlignmentFlag.AlignHCenter)
        column.addWidget(self.caption, 1)


def step_texts(key: str) -> tuple[str, str, str]:
    """The three steps, in order: start the drag, press the key, drop on a format."""
    return (
        translate("Help", "Start dragging an image, a PDF or an Office file in File Explorer."),
        translate("Help", "Press %1. The wheel opens at the pointer.").replace("%1", key),
        translate("Help", "Drop it on a slice. A new file appears next to it."),
    )


def trouble_texts(key: str) -> tuple[str, ...]:
    """What to check when the wheel doesn't appear (audit F3, F4): each silent case, said."""
    return (
        translate("Help", "Start the drag first, then press %1.").replace("%1", key),
        translate("Help", "Drag from File Explorer. Drags from other apps aren't supported."),
        translate(
            "Help",
            "Check that Morphwheel isn't paused: right-click its tray icon. "
            "Pause stays on after a restart.",
        ),
        translate(
            "Help",
            "The tray icon is next to the clock and may be under the ^ arrow. "
            "Drag it onto the taskbar to keep it in view.",
        ),
    )


class HelpWindow(QWidget):
    """How to use Morphwheel: three steps, then what to check. Esc hides it."""

    def __init__(self, trigger_key: TriggerKey = "shift", parent: QWidget | None = None) -> None:
        super().__init__(parent, Qt.WindowType.Window)
        self.setWindowTitle(translate("Help", "How to use Morphwheel"))
        key = trigger_key_label(trigger_key)
        column = QVBoxLayout(self)
        column.setContentsMargins(PADDING, PADDING, PADDING, PADDING)
        column.setSpacing(16)

        self.heading = self._heading(translate("Help", "Convert a file in one drag"))
        column.addWidget(self.heading)
        row = QHBoxLayout()
        row.setSpacing(12)
        kinds: tuple[StepKind, ...] = ("drag", "key", "drop")
        self.steps: list[_Step] = []
        for number, (kind, text) in enumerate(zip(kinds, step_texts(key), strict=True), 1):
            step = _Step(number, StepPicture(kind, key), text)
            self.steps.append(step)
            row.addWidget(step, 1)
        column.addLayout(row)
        self.safe = QLabel(
            translate(
                "Help",
                "Your original file is never changed. Drop on the center, or press Esc, to cancel.",
            )
        )
        self.safe.setWordWrap(True)
        column.addWidget(self.safe)

        self.combine = QLabel(
            translate(
                "Help",
                "Drag several images or PDFs and drop them on Combine to make one PDF. "
                "A window shows them first, so you can set their order.",
            )
        )
        self.combine.setWordWrap(True)
        column.addWidget(self.combine)
        self.office = QLabel(
            translate(
                "Help",
                "Word, Excel and PowerPoint files are saved as PDF by your own Microsoft Office. "
                "Without it, their PDF slice is grayed out.",
            )
        )
        self.office.setWordWrap(True)
        column.addWidget(self.office)

        column.addWidget(self._heading(translate("Help", "If the wheel doesn't appear")))
        self.troubles: list[QLabel] = []
        for text in trouble_texts(key):
            label = QLabel("• " + text)
            label.setWordWrap(True)
            self.troubles.append(label)
            column.addWidget(label)

        column.addWidget(self._heading(translate("Help", "After a conversion")))
        self.after = QLabel(
            translate(
                "Help",
                "The tray menu has Undo last conversion and Show last result, "
                "so you don't have to catch the notification.",
            )
        )
        self.after.setWordWrap(True)
        column.addWidget(self.after)

        column.addStretch(1)
        self.close_button = QPushButton(translate("Help", "Close"))
        self.close_button.setDefault(True)
        self.close_button.clicked.connect(self.hide)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        buttons.addWidget(self.close_button)
        column.addLayout(buttons)
        self.setFixedWidth(WINDOW_WIDTH)

    def _heading(self, text: str) -> QLabel:
        label = QLabel(text)
        font = QFont(label.font())
        font.setWeight(QFont.Weight.DemiBold)
        font.setPointSizeF(font.pointSizeF() * 1.15)
        label.setFont(font)
        return label

    def open_and_raise(self) -> None:
        bring_to_front(self)
        self.close_button.setFocus()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.hide()
            return
        super().keyPressEvent(event)
