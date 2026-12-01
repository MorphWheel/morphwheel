"""The dialogs (phase-3 §6.4; RD-22): the elevated warning, the Details window, the download
consent, the plugin trust prompt (§6.5, S6), and the one "bring a window back" helper.

Rules:

- **Modal only before the controller starts.** The elevated warning runs from ``startup_checks``,
  before any drag can reach the app, so it may block. Everything else here is a non-modal window
  with signals: a modal box would block every toast's buttons and make the wheel refuse drags.
- **A consent before any network use (A6).** The download box names the file, its size, the
  source (PyPI) and the licence (GPLv2) and answers through a signal; its keyboard default is
  Cancel, as phase-3 §6.5 sets for the plugin trust prompt, so Return never starts a download
  the user hasn't read about.
- **A warning before any plugin runs (phase-2 §3, §6.5).** The trust prompt names the plugin,
  its version and its folder, says that plugins run with the user's permissions, and answers
  with the plugin's id through ``confirmed``; Cancel is the keyboard default. One prompt at a
  time: a second ask replaces the first, and the app dismisses a prompt whose plugin went away.
- **One window, reused.** ``DetailsWindow`` and the consent box are built once and brought back.
- **Windows 11's content dialog (RD-48, S8 file 15),** not the stock message box: a title, the
  text under it, and a footer band whose buttons share its width, the confirming ones first and
  the default drawn in the accent by the native style. No icon (Windows 11 dialogs carry none;
  ``icon()`` keeps the kind for the code). It answers like ``QMessageBox`` in the calls used
  here (roles, the default and escape buttons, ``buttonClicked``, ``exec``), so the rules above
  hold unchanged: Esc and the close box click the escape button.
- **Return presses the button that has the focus** (RD-59); the default button answers only
  when the focus is on none of them. Cancel stays the default of the two consents.
- Slots are bound methods or signals (see ``toasts/manager.py``); no lambda captures ``self``.
- Plain text wherever a file name can appear. Every string goes through ``translate("Dialogs", …)``.
  This package imports no Win32 (P2): the app owns the restart and the download themselves.
"""

from __future__ import annotations

import itertools
from collections.abc import Callable
from pathlib import Path
from typing import Literal

from PySide6.QtCore import QEvent, QObject, QSize, Qt, Signal
from PySide6.QtGui import QFont, QGuiApplication, QKeyEvent, QPalette
from PySide6.QtWidgets import (
    QAbstractButton,
    QDialog,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from morphwheel.i18n import translate
from morphwheel.ui.controls import high_contrast
from morphwheel.ui.theme import Scheme, luminance, readable_fill, text_on
from morphwheel.ui.toasts.model import human_size

ElevatedChoice = Literal["restart", "quit"]
Role = QMessageBox.ButtonRole

DIALOG_PADDING = 24  # Windows 11's ContentDialog
DIALOG_MIN_WIDTH = 400
DIALOG_MAX_WIDTH = 548
TITLE_PX = 20
BUTTON_SPACING = 8
BUTTON_HEIGHT = 32


# --------------------------------------------------------------------------- the content dialog
class ContentDialog(QDialog):
    """A Windows 11 content dialog with the parts of ``QMessageBox``'s API this module uses."""

    buttonClicked = Signal(object)  # the button, as QMessageBox  # noqa: N815 (Qt's name)

    def __init__(
        self, icon: QMessageBox.Icon = QMessageBox.Icon.NoIcon, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Morphwheel")
        self._icon = icon
        self._buttons: list[tuple[QPushButton, Role]] = []
        self._default: QPushButton | None = None
        self._escape: QPushButton | None = None
        self._clicked: QAbstractButton | None = None
        self._answering = False

        body = QWidget()
        body.setBackgroundRole(QPalette.ColorRole.Base)
        body.setAutoFillBackground(True)
        text = QVBoxLayout(body)
        pad = DIALOG_PADDING
        text.setContentsMargins(pad, pad, pad, pad)
        text.setSpacing(12)
        self.title = QLabel()
        self.title.setObjectName("title")
        font = QFont(self.title.font())
        font.setPixelSize(TITLE_PX)
        font.setWeight(QFont.Weight.DemiBold)
        self.title.setFont(font)
        self.title.setWordWrap(True)
        self.info = QLabel()
        self.info.setObjectName("informative")
        self.info.setWordWrap(True)
        self.info.hide()
        text.addWidget(self.title)
        text.addWidget(self.info)
        text.addStretch(1)

        footer = QWidget()
        footer.setBackgroundRole(QPalette.ColorRole.Window)
        footer.setAutoFillBackground(True)
        self._row = QHBoxLayout(footer)
        self._row.setContentsMargins(pad, pad, pad, pad)
        self._row.setSpacing(BUTTON_SPACING)

        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        column.addWidget(body, 1)
        column.addWidget(footer, 0)
        self.setMinimumWidth(DIALOG_MIN_WIDTH)
        self.setMaximumWidth(DIALOG_MAX_WIDTH)
        self.setTextFormat(Qt.TextFormat.PlainText)

    def sizeHint(self) -> QSize:
        """The height its wrapped text needs at the width it will have: the plain hint takes each
        label's two-line guess, and a two-line title was cut off (seen 2026-11-29)."""
        hint = super().sizeHint()
        layout = self.layout()
        width = min(max(hint.width(), DIALOG_MIN_WIDTH), DIALOG_MAX_WIDTH)
        if layout is None or not layout.hasHeightForWidth():
            return QSize(width, hint.height())
        return QSize(width, layout.totalHeightForWidth(width))

    # ----------------------------------------------------------------- QMessageBox's calls
    def icon(self) -> QMessageBox.Icon:
        return self._icon

    def setText(self, text: str) -> None:
        self.title.setText(text)

    def text(self) -> str:
        return self.title.text()

    def setInformativeText(self, text: str) -> None:
        self.info.setText(text)
        self.info.setVisible(bool(text))
        self.adjustSize()

    def informativeText(self) -> str:
        return self.info.text()

    def setTextFormat(self, fmt: Qt.TextFormat) -> None:
        self.title.setTextFormat(fmt)
        self.info.setTextFormat(fmt)

    def textFormat(self) -> Qt.TextFormat:
        return self.title.textFormat()

    def addButton(self, text: str, role: Role) -> QPushButton:
        button = QPushButton(text)
        button.setAutoDefault(False)
        button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        button.setFixedHeight(BUTTON_HEIGHT)
        button.clicked.connect(self._on_button)
        self._buttons.append((button, role))
        self._lay_out_buttons()
        return button

    def buttons(self) -> list[QPushButton]:
        return [b for b, _ in self._buttons]

    def buttonRole(self, button: QAbstractButton | None) -> Role:
        return next((r for b, r in self._buttons if b is button), Role.InvalidRole)

    def setDefaultButton(self, button: QPushButton) -> None:
        self._default = button
        for b, _ in self._buttons:
            b.setDefault(b is button)
        self._style_default()

    def _style_default(self) -> None:
        """Windows 11 fills the default button with the accent (the native style only outlines
        it), its text kept readable; High Contrast keeps the system's own look."""
        for b, _ in self._buttons:
            b.setStyleSheet("")
        if self._default is None or high_contrast():
            return
        palette = QGuiApplication.palette()
        accent = palette.color(QPalette.ColorRole.Accent)
        ink = text_on(accent)
        fill = readable_fill(accent, ink, Scheme.LIGHT)
        dark = luminance(palette.color(QPalette.ColorRole.Window)) < 0.5
        hover = fill.lighter(108) if dark else fill.darker(108)
        self._default.setStyleSheet(
            f"QPushButton {{ background: {fill.name()}; color: {ink.name()};"
            f" border: 1px solid {fill.name()}; border-radius: 4px; }}"
            f" QPushButton:hover {{ background: {hover.name()}; border-color: {hover.name()}; }}"
            f" QPushButton:pressed {{ background: {fill.name()}; }}"
        )

    def changeEvent(self, event: QEvent) -> None:
        if event.type() == QEvent.Type.PaletteChange:  # Light, Dark, the accent
            self._style_default()
        super().changeEvent(event)

    def defaultButton(self) -> QPushButton | None:
        return self._default

    def setEscapeButton(self, button: QPushButton) -> None:
        self._escape = button

    def escapeButton(self) -> QPushButton | None:
        return self._escape

    def clickedButton(self) -> QAbstractButton | None:
        return self._clicked

    # ----------------------------------------------------------------- behaviour
    def _lay_out_buttons(self) -> None:
        """Confirming buttons first, then the rest (Windows' order), each an equal share."""
        while self._row.count():
            self._row.takeAt(0)
        ordered = sorted(self._buttons, key=lambda pair: pair[1] != Role.AcceptRole)
        for button, _ in ordered:
            self._row.addWidget(button, 1)
        for (first, _), (second, _) in itertools.pairwise(ordered):
            QWidget.setTabOrder(first, second)  # Tab walks the buttons as they are drawn

    def _on_button(self) -> None:
        button = self.sender()
        if not isinstance(button, QPushButton):
            return
        self._clicked = button
        self._answering = True
        try:
            self.buttonClicked.emit(button)
            accepted = self.buttonRole(button) == Role.AcceptRole
            self.done(QDialog.DialogCode.Accepted if accepted else QDialog.DialogCode.Rejected)
        finally:
            self._answering = False

    def reject(self) -> None:
        """Esc and the close box: the escape button's answer, as a message box gives."""
        if self._escape is not None and not self._answering:
            self._escape.click()
            return
        super().reject()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            # The button the user tabbed to answers, as in every Windows dialog (RD-59; the
            # audit's T2): the default button answers only while no button has the focus.
            focused = self.focusWidget()
            chosen = focused if focused in self.buttons() else self._default
            if isinstance(chosen, QPushButton):
                chosen.click()
                return
        super().keyPressEvent(event)


# --------------------------------------------------------------------------- windows
def bring_to_front(window: QWidget) -> None:
    """Show a window, or bring the one that exists back: hidden, minimized or behind others."""
    if window.isMinimized():
        window.showNormal()
    else:
        window.show()
    window.raise_()
    window.activateWindow()


def consent_box(
    question: str, confirm: str, on_clicked: Callable[[QAbstractButton], None]
) -> tuple[ContentDialog, QAbstractButton]:
    """A non-modal question with Cancel and one confirming button (phase-3 §6.5): Cancel is
    the keyboard default and the escape, so Return never confirms unread; the texts are plain,
    since a file name or a manifest's name can land in them. Returns the box and the button."""
    box = ContentDialog(QMessageBox.Icon.Question)
    box.setWindowModality(Qt.WindowModality.NonModal)
    box.setText(question)
    box.setTextFormat(Qt.TextFormat.PlainText)
    cancel = box.addButton(translate("Dialogs", "Cancel"), Role.RejectRole)
    button = box.addButton(confirm, Role.AcceptRole)
    box.setDefaultButton(cancel)
    box.setEscapeButton(cancel)
    box.buttonClicked.connect(on_clicked)
    return box, button


# --------------------------------------------------------------------------- elevated (§6.4)
def elevated_box() -> ContentDialog:
    """⚠ "Morphwheel is running as administrator": Restart normally (accept) or Quit (reject)."""
    box = ContentDialog(QMessageBox.Icon.Warning)
    box.setModal(True)
    box.setText(translate("Dialogs", "Morphwheel is running as administrator"))
    box.setInformativeText(
        translate("Dialogs", "Dragging from File Explorer won't work in this mode.")
    )
    restart = box.addButton(translate("Dialogs", "Restart normally"), Role.AcceptRole)
    quit_button = box.addButton(translate("Dialogs", "Quit"), Role.RejectRole)
    box.setDefaultButton(restart)
    box.setEscapeButton(quit_button)
    return box


def ask_elevated() -> ElevatedChoice:
    """Modal, on purpose: it runs before the controller starts (``startup_checks``)."""
    box = elevated_box()
    box.exec()
    accepted = box.buttonRole(box.clickedButton()) == Role.AcceptRole
    return "restart" if accepted else "quit"


def explain_failed_restart() -> None:
    """Only Quit remains (phase-3 §6.4): say why, modally, still before the controller starts."""
    box = ContentDialog(QMessageBox.Icon.Critical)
    box.setModal(True)
    box.setText(translate("Dialogs", "Couldn't restart Morphwheel"))
    box.setInformativeText(
        translate(
            "Dialogs",
            "Morphwheel couldn't restart itself. Quit, then start it from the Start menu.",
        )
    )
    ok = box.addButton(translate("Dialogs", "OK"), Role.AcceptRole)
    box.setDefaultButton(ok)
    box.setEscapeButton(ok)
    box.exec()


# --------------------------------------------------------------------------- details
class DetailsWindow(QWidget):
    """The full failure list behind a toast's Details button, or a tray alert: a plain window
    with a read-only, selectable text, Copy and Close. Esc hides it."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent, Qt.WindowType.Window)
        self.setWindowTitle(translate("Dialogs", "Details"))
        self.setMinimumSize(520, 320)
        self.text = QPlainTextEdit()
        self.text.setReadOnly(True)
        self.text.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)  # paths read better whole
        self.copy_button = QPushButton(translate("Dialogs", "Copy"))
        self.copy_button.clicked.connect(self._copy)
        self.close_button = QPushButton(translate("Dialogs", "Close"))
        self.close_button.clicked.connect(self.hide)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        buttons.addWidget(self.copy_button)
        buttons.addWidget(self.close_button)
        column = QVBoxLayout(self)
        column.addWidget(self.text, 1)
        column.addLayout(buttons)

    def show_text(self, text: str) -> None:
        self.text.setPlainText(text)
        bring_to_front(self)

    def _copy(self) -> None:
        QGuiApplication.clipboard().setText(self.text.toPlainText())

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.hide()
            return
        super().keyPressEvent(event)


# --------------------------------------------------------------------------- the download consent
class HeicConsent(QObject):
    """ "Install HEIC support?": the file, the size, the source and the licence (A6), answered
    through ``confirmed``. Non-modal; Cancel is the keyboard default."""

    confirmed = Signal()

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.box: ContentDialog | None = None  # built at the first ask, then reused
        self.install_button: QAbstractButton | None = None

    @property
    def is_open(self) -> bool:
        return self.box is not None and self.box.isVisible()

    def ask(self, wheel_name: str, size: int) -> None:
        if self.box is None:
            self.box, self.install_button = consent_box(
                translate("Dialogs", "Install HEIC support?"),
                translate("Dialogs", "Install"),
                self._on_clicked,
            )
        self.box.setInformativeText(
            translate(
                "Dialogs",
                "Morphwheel downloads %1 (%2) from PyPI, the Python package site, and keeps "
                "it in your user folder. "
                "It is separate open-source software under the GPLv2 license.",
            )
            .replace("%1", wheel_name)
            .replace("%2", human_size(size))
        )
        bring_to_front(self.box)

    def _on_clicked(self, button: QAbstractButton) -> None:
        if button is self.install_button:
            self.confirmed.emit()


class PluginTrustPrompt(QObject):
    """ "Enable plugin?" (phase-3 §6.5): the plugin, its folder, the warning. Non-modal; Cancel is
    the keyboard default; ``confirmed`` carries the plugin id. The folder path is shown as plain
    text and never leaves the machine."""

    confirmed = Signal(str)  # the plugin id

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.box: ContentDialog | None = None  # built at the first ask, then reused
        self.enable_button: QAbstractButton | None = None
        self._plugin_id: str | None = None

    @property
    def is_open(self) -> bool:
        return self.box is not None and self.box.isVisible()

    @property
    def plugin_id(self) -> str | None:
        """The plugin the open prompt is about; ``None`` once answered or dismissed."""
        return self._plugin_id if self.is_open else None

    def ask(self, plugin_id: str, name: str, version: str, directory: Path) -> None:
        if self.box is None:
            self.box, self.enable_button = consent_box(
                translate("Dialogs", "Enable plugin?"),
                translate("Dialogs", "Enable"),
                self._on_clicked,
            )
        self._plugin_id = plugin_id
        warning = translate(
            "Dialogs",
            "Plugins run Python code with your user permissions. Only enable plugins from "
            "sources you trust.",
        )
        self.box.setInformativeText(f"{name} {version}\n{directory}\n\n{warning}")
        bring_to_front(self.box)

    def dismiss(self) -> None:
        """The plugin went away (a rescan) or was enabled elsewhere: the question is moot."""
        self._plugin_id = None
        if self.box is not None:
            self.box.hide()

    def _on_clicked(self, button: QAbstractButton) -> None:
        plugin_id, self._plugin_id = self._plugin_id, None
        if button is self.enable_button and plugin_id is not None:
            self.confirmed.emit(plugin_id)
