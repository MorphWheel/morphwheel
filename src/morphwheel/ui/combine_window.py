"""The Combine window (DC-9 of RD-63, RD-70): the files of one PDF, in order, before it is made.

Rules:

- **Opened after the drop has ended,** never during a drag (the app waits for the wheel to hide,
  C1). A plain, focusable window; one instance, reused.
- **Nothing is written before the user confirms.** The window only arranges: it emits
  ``confirmed`` with the files in their final order, or ``cancelled``. Esc, Cancel and closing
  the window all cancel.
- **The first order is the natural order of the names** (``scan2`` before ``scan10``): the order
  of a selection in a drag is not something the user can see.
- **Whole files are ordered,** not single pages (RD-70). Each row shows the file's first page,
  its name and how many pages it brings.
- **The pictures come from outside.** This module never decodes a user's file and never talks to
  the workers (P2): it asks with ``preview_wanted`` and is answered with ``set_preview``. A file
  without a picture keeps a blank page and can still be combined.
- A row is moved by dragging it, with the two buttons, or with Alt+Up and Alt+Down. The list is
  vertical, so it reads the same under RTL. Painting uses the palette only (Light, Dark, High
  Contrast). Every string goes through ``translate("Combine", …)`` (D3a).
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QCloseEvent, QColor, QIcon, QKeyEvent, QPainter, QPalette, QPen, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from morphwheel.core.ordering import natural_order
from morphwheel.i18n import translate
from morphwheel.ui.dialogs import bring_to_front

PADDING = 20
THUMB = 72  # logical pixels: the picture's box in a row
PREVIEW_SIDE = 192  # what is asked for: sharp at 250 % too
WINDOW_SIZE = QSize(460, 520)
MIN_FILES = 2
_PATH_ROLE = Qt.ItemDataRole.UserRole
_PAGES_ROLE = Qt.ItemDataRole.UserRole + 1


class CombineWindow(QWidget):
    """Arrange the files of a combined PDF. Emits the order; makes nothing itself."""

    confirmed = Signal(object)  # tuple[Path, ...], in the order chosen
    cancelled = Signal()
    preview_wanted = Signal(object)  # Path

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent, Qt.WindowType.Window)
        self.setWindowTitle(translate("Combine", "Combine into one PDF"))
        self._open = False  # a set of files is waiting for an answer
        column = QVBoxLayout(self)
        column.setContentsMargins(PADDING, PADDING, PADDING, PADDING)
        column.setSpacing(12)

        self.heading = QLabel()
        self.heading.setWordWrap(True)
        column.addWidget(self.heading)

        self.list = QListWidget()
        self.list.setIconSize(QSize(THUMB, THUMB))
        self.list.setSpacing(2)
        self.list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.list.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.list.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.list.setDragDropOverwriteMode(False)
        self.list.setDropIndicatorShown(True)
        self.list.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.list.setAccessibleName(translate("Combine", "The files, in the order of their pages"))
        for moved in ("rowsMoved", "rowsInserted", "rowsRemoved"):  # a drag is one of these
            getattr(self.list.model(), moved).connect(self._renumber)
        self.list.currentRowChanged.connect(self._sync_buttons)
        self.list.installEventFilter(self)  # Alt+Up and Alt+Down, before the list
        column.addWidget(self.list, 1)

        self.note = QLabel(
            translate(
                "Combine",
                "The PDF is saved next to the first file and named after it. "
                "Your files are not changed.",
            )
        )
        self.note.setWordWrap(True)
        column.addWidget(self.note)

        self.up_button = QPushButton(translate("Combine", "Move up"))
        self.down_button = QPushButton(translate("Combine", "Move down"))
        self.cancel_button = QPushButton(translate("Combine", "Cancel"))
        self.combine_button = QPushButton(translate("Combine", "Combine"))
        self.combine_button.setDefault(True)
        for button in (
            self.up_button,
            self.down_button,
            self.cancel_button,
            self.combine_button,
        ):
            # Enter presses the button that has the focus (Cancel must cancel); without
            # this the key falls through to the window, which confirms.
            button.setAutoDefault(True)
        # Bound methods, never a lambda capturing ``self``: the connection would hold the window
        # from C++, so it would never be freed and Qt would destroy it while Python finalizes,
        # a crash at exit (see ``ui/tray.py``).
        self.up_button.clicked.connect(self._move_up)
        self.down_button.clicked.connect(self._move_down)
        self.cancel_button.clicked.connect(self.cancel)
        self.combine_button.clicked.connect(self.confirm)
        buttons = QHBoxLayout()
        buttons.addWidget(self.up_button)
        buttons.addWidget(self.down_button)
        buttons.addStretch(1)
        buttons.addWidget(self.cancel_button)
        buttons.addWidget(self.combine_button)
        column.addLayout(buttons)
        self.resize(WINDOW_SIZE)

    # ----------------------------------------------------------------- content
    def set_files(self, paths: Sequence[Path]) -> None:
        """Show these files, in natural name order. An earlier set that was never answered is
        dropped: the newest drop is the one the user means."""
        self.list.clear()
        blank = QIcon(self._blank_page())
        for path in natural_order(paths):
            item = QListWidgetItem(blank, "")
            item.setData(_PATH_ROLE, path)
            item.setData(_PAGES_ROLE, 0)
            item.setFlags(
                Qt.ItemFlag.ItemIsEnabled
                | Qt.ItemFlag.ItemIsSelectable
                | Qt.ItemFlag.ItemIsDragEnabled  # dragged, never dropped onto: rows only move
            )
            self.list.addItem(item)
        self._open = self.list.count() > 0
        self._renumber()
        self.list.setCurrentRow(0)
        self._sync_buttons()
        for path in self.order():
            self.preview_wanted.emit(path)

    def set_preview(self, path: Path, png: bytes | None, pages: int) -> None:
        """The picture of ``path`` has arrived (or there is none). Unknown paths are ignored: an
        answer for an earlier set may come late."""
        for row in range(self.list.count()):
            item = self.list.item(row)
            if item.data(_PATH_ROLE) != path:
                continue
            item.setData(_PAGES_ROLE, max(0, int(pages)))
            pixmap = QPixmap()
            if png and pixmap.loadFromData(png, "PNG") and not pixmap.isNull():
                item.setIcon(QIcon(self._framed(pixmap)))
        self._renumber()

    def order(self) -> tuple[Path, ...]:
        return tuple(self.list.item(row).data(_PATH_ROLE) for row in range(self.list.count()))

    # ----------------------------------------------------------------- moving
    def move_current(self, delta: int) -> None:
        """Move the selected row one place up (-1) or down (+1)."""
        row = self.list.currentRow()
        target = row + delta
        if row < 0 or not 0 <= target < self.list.count():
            return
        item = self.list.takeItem(row)
        self.list.insertItem(target, item)
        self.list.setCurrentRow(target)
        self._renumber()
        self._sync_buttons()

    def _move_up(self) -> None:
        self.move_current(-1)

    def _move_down(self) -> None:
        self.move_current(1)

    def _renumber(self, *_: object) -> None:
        count = self.list.count()
        for row in range(count):
            item = self.list.item(row)
            path: Path | None = item.data(_PATH_ROLE)
            if path is None:  # a row still being filled in
                continue
            pages = int(item.data(_PAGES_ROLE) or 0)
            text = f"{row + 1}.  {path.name}"
            if pages > 1:
                text += "\n" + translate("Combine", "%n page(s)", None, pages)
            item.setText(text)
        self.heading.setText(
            translate(
                "Combine",
                "One PDF from %n file(s), in this order. Drag a row to move it.",
                None,
                count,
            )
        )

    def _sync_buttons(self, *_: object) -> None:
        row, count = self.list.currentRow(), self.list.count()
        self.up_button.setEnabled(row > 0)
        self.down_button.setEnabled(0 <= row < count - 1)
        self.combine_button.setEnabled(count >= MIN_FILES)

    # ----------------------------------------------------------------- the answer
    def confirm(self) -> None:
        if not self._open or self.list.count() < MIN_FILES:
            return
        order = self.order()
        self._open = False
        self.hide()
        self.confirmed.emit(order)

    def cancel(self) -> None:
        was_open, self._open = self._open, False
        self.hide()
        if was_open:
            self.cancelled.emit()

    @property
    def waiting(self) -> bool:
        """A set of files is shown and not yet answered."""
        return self._open

    def open_and_raise(self) -> None:
        bring_to_front(self)
        self.list.setFocus()

    def closeEvent(self, event: QCloseEvent) -> None:
        self.cancel()
        event.accept()

    def _move_key(self, event: QKeyEvent) -> bool:
        """Alt+Up or Alt+Down: move the selected row. True when it was that key."""
        alt = bool(event.modifiers() & Qt.KeyboardModifier.AltModifier)
        if not alt or event.key() not in (Qt.Key.Key_Up, Qt.Key.Key_Down):
            return False
        self.move_current(-1 if event.key() == Qt.Key.Key_Up else 1)
        return True

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        # The list takes every arrow key for its selection, Alt or not: ask first.
        if (
            watched is self.list
            and event.type() == QEvent.Type.KeyPress
            and isinstance(event, QKeyEvent)
            and self._move_key(event)
        ):
            return True
        return super().eventFilter(watched, event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.cancel()
            return
        if self._move_key(event):
            return
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.confirm()
            return
        super().keyPressEvent(event)

    # ----------------------------------------------------------------- pictures
    def _canvas(self) -> QPixmap:
        dpr = self.devicePixelRatioF()
        canvas = QPixmap(round(THUMB * dpr), round(THUMB * dpr))
        canvas.setDevicePixelRatio(dpr)
        canvas.fill(Qt.GlobalColor.transparent)
        return canvas

    def _outline(self) -> QPen:
        color = QColor(self.palette().color(QPalette.ColorRole.Text))
        color.setAlphaF(0.35)
        return QPen(color, 1.0)

    def _blank_page(self) -> QPixmap:
        """A sheet with nothing on it: shown until the picture arrives, and when none does."""
        canvas = self._canvas()
        p = QPainter(canvas)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(self._outline())
        p.setBrush(self.palette().color(QPalette.ColorRole.Base))
        width = THUMB * 0.68
        p.drawRoundedRect(QRectF((THUMB - width) / 2, 3.0, width, THUMB - 6.0), 3.0, 3.0)
        p.end()
        return canvas

    def _framed(self, picture: QPixmap) -> QPixmap:
        """The picture, fitted in the row's box with a thin outline (a white page on a light
        window would have no edge)."""
        canvas = self._canvas()
        dpr = canvas.devicePixelRatio()
        box = round((THUMB - 4) * dpr)
        scaled = picture.scaled(
            box,
            box,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        scaled.setDevicePixelRatio(dpr)
        width, height = scaled.width() / dpr, scaled.height() / dpr
        x, y = (THUMB - width) / 2, (THUMB - height) / 2
        p = QPainter(canvas)
        p.drawPixmap(QPointF(round(x * dpr) / dpr, round(y * dpr) / dpr), scaled)
        p.setPen(self._outline())
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(QRectF(x, y, width, height))
        p.end()
        return canvas
