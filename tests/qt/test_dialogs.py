"""``ui.dialogs``: the elevated box (phase-3 §6.4), the Details window, the download consent (A6)
and the one bring-back helper."""

from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QLabel, QMessageBox
from pytestqt.qtbot import QtBot

from morphwheel.ui.dialogs import (
    DetailsWindow,
    HeicConsent,
    PluginTrustPrompt,
    bring_to_front,
    consent_box,
    elevated_box,
)

pytestmark = pytest.mark.usefixtures("qapp")


def test_the_elevated_box_offers_a_restart_and_a_quit(qtbot: QtBot) -> None:
    box = elevated_box()
    qtbot.addWidget(box)
    assert box.text() == "Morphwheel is running as administrator"
    assert box.informativeText() == "Dragging from File Explorer won't work in this mode."
    assert box.icon() == QMessageBox.Icon.Warning
    buttons = box.buttons()
    assert [b.text() for b in buttons] == ["Restart normally", "Quit"]
    assert box.buttonRole(buttons[0]) == QMessageBox.ButtonRole.AcceptRole
    assert box.buttonRole(buttons[1]) == QMessageBox.ButtonRole.RejectRole
    assert box.defaultButton() is buttons[0]  # Return restarts: the way out that keeps working
    assert box.isModal()  # on purpose: it runs before the controller starts


def test_the_details_window_shows_copies_and_hides(qtbot: QtBot) -> None:
    window = DetailsWindow()
    qtbot.addWidget(window)
    window.show_text(
        "C:\\x\\scan.tiff — The file couldn't be read. Check that it opens.\nC:\\x\\b.png — x"
    )
    assert window.isVisible()
    assert window.windowTitle() == "Details"
    assert window.text.isReadOnly()
    assert window.text.toPlainText().startswith("C:\\x\\scan.tiff")
    assert not window.isModal()
    assert not (window.windowFlags() & Qt.WindowType.WindowStaysOnTopHint)
    window.copy_button.click()
    assert QGuiApplication.clipboard().text().startswith("C:\\x\\scan.tiff")
    window.text.setFocus()
    QTest.keyClick(window.text, Qt.Key.Key_Escape)  # from inside the text too
    assert not window.isVisible()
    window.show_text("second")  # reused, with the new text
    assert window.isVisible()
    assert window.text.toPlainText() == "second"
    window.close_button.click()
    assert not window.isVisible()


def test_the_consent_names_the_download_and_defaults_to_cancel(qtbot: QtBot) -> None:
    consent = HeicConsent()
    confirmed: list[bool] = []
    consent.confirmed.connect(lambda: confirmed.append(True))
    assert not consent.is_open
    consent.ask("pillow_heif-1.8.1-cp312-cp312-win_amd64.whl", 6_604_108)
    assert consent.is_open
    box = consent.box
    assert box is not None
    qtbot.addWidget(box)
    assert box.text() == "Install HEIC support?"
    info = box.informativeText()
    assert "pillow_heif-1.8.1-cp312-cp312-win_amd64.whl" in info
    assert "6.3 MB" in info
    assert "PyPI" in info
    assert "GPLv2" in info
    assert not box.isModal()  # a modal box would block the toasts and the wheel
    assert box.windowModality() == Qt.WindowModality.NonModal
    by_text = {b.text(): b for b in box.buttons()}  # Qt orders buttons by role, not by call
    assert set(by_text) == {"Cancel", "Install"}
    assert box.defaultButton() is by_text["Cancel"]  # Return never starts a download unread
    assert box.escapeButton() is by_text["Cancel"]
    by_text["Cancel"].click()  # nothing
    assert confirmed == []
    assert not consent.is_open
    consent.ask("pillow_heif-1.8.1-cp312-cp312-win_amd64.whl", 6_604_108)  # the same box again
    assert consent.box is box
    assert consent.is_open
    by_text["Install"].click()
    assert confirmed == [True]
    assert not consent.is_open


def test_bring_to_front_shows_or_restores(qtbot: QtBot) -> None:
    window = DetailsWindow()
    qtbot.addWidget(window)
    bring_to_front(window)
    assert window.isVisible()
    window.hide()
    bring_to_front(window)
    assert window.isVisible()
    window.showMinimized()
    bring_to_front(window)
    assert window.isVisible()
    assert not window.isMinimized()
    window.hide()


def test_the_trust_prompt_names_the_plugin_and_defaults_to_cancel(qtbot: QtBot) -> None:
    """Phase-3 §6.5: the plugin, its folder, the warning; Cancel is the keyboard default."""
    prompt = PluginTrustPrompt()
    confirmed: list[str] = []
    prompt.confirmed.connect(confirmed.append)
    assert not prompt.is_open
    assert prompt.plugin_id is None
    folder = Path("C:/Users/someone/AppData/Roaming/Morphwheel/plugins/heic_pro")
    prompt.ask("heic_pro", "HEIC Pro", "1.2", folder)
    assert prompt.is_open
    assert prompt.plugin_id == "heic_pro"
    box = prompt.box
    assert box is not None
    qtbot.addWidget(box)
    assert box.text() == "Turn on this plugin?"
    info = box.informativeText()
    assert info.startswith("HEIC Pro 1.2\n")
    assert str(folder) in info
    assert "Python code and run with your permissions" in info
    assert box.windowModality() == Qt.WindowModality.NonModal
    by_text = {b.text(): b for b in box.buttons()}
    assert set(by_text) == {"Cancel", "Turn on"}
    assert box.defaultButton() is by_text["Cancel"]  # Return never enables a plugin unread
    assert box.escapeButton() is by_text["Cancel"]
    by_text["Cancel"].click()
    assert confirmed == []
    assert not prompt.is_open
    assert prompt.plugin_id is None

    prompt.ask("heic_pro", "HEIC Pro", "1.2", folder)
    prompt.ask("other", "Other", "0.1", folder.with_name("other"))  # replaces the first
    assert prompt.plugin_id == "other"
    assert "Other 0.1" in box.informativeText()
    by_text["Turn on"].click()
    assert confirmed == ["other"]  # the plugin the prompt was about when answered
    assert prompt.plugin_id is None

    prompt.ask("heic_pro", "HEIC Pro", "1.2", folder)
    prompt.dismiss()  # a rescan removed it: the question is moot
    assert not prompt.is_open
    assert prompt.plugin_id is None


def test_the_trust_prompt_shows_a_manifest_name_as_plain_text(qtbot: QtBot) -> None:
    """A third-party name is untrusted: markup in it must not render or link."""
    prompt = PluginTrustPrompt()
    prompt.ask("evil", '<a href="https://example.invalid">Evil</a>', "1", Path("C:/p/evil"))
    box = prompt.box
    assert box is not None
    qtbot.addWidget(box)
    assert box.textFormat() == Qt.TextFormat.PlainText
    label = box.findChild(QLabel, "informative")
    assert label is not None
    assert label.textFormat() == Qt.TextFormat.PlainText
    assert '<a href="https://example.invalid">Evil</a> 1' in label.text()
    prompt.dismiss()


def test_the_content_dialog_answers_esc_enter_and_close_like_a_message_box(qtbot: QtBot) -> None:
    """RD-48: Windows 11's dialog keeps the safety rules: Esc and the close box click the escape
    button (Cancel), Return the default one; the confirming button comes first in the footer."""
    clicked: list[str] = []
    box, install = consent_box("Install?", "Install", lambda b: clicked.append(b.text()))
    qtbot.addWidget(box)
    box.show()
    qtbot.waitExposed(box)
    assert [b.text() for b in sorted(box.buttons(), key=lambda b: b.x())] == ["Install", "Cancel"]
    assert install.width() == box.escapeButton().width()  # an equal share each
    for key in (Qt.Key.Key_Escape, Qt.Key.Key_Return):
        box.show()
        QTest.keyClick(box, key)
        assert not box.isVisible()
    box.show()
    box.close()  # the title bar's ✕
    assert clicked == ["Cancel", "Cancel", "Cancel"]  # Return is Cancel too: the default
    assert box.clickedButton() is box.escapeButton()


def test_return_presses_the_button_that_has_the_focus(qtbot: QtBot) -> None:
    """RD-59 (audit T2): the user tabbed to Install; Return used to press Cancel, the default."""
    clicked: list[str] = []
    box, install = consent_box(
        "Install HEIC support?", "Install", lambda b: clicked.append(b.text())
    )
    qtbot.addWidget(box)
    box.show()
    qtbot.waitExposed(box)
    install.setFocus()
    QTest.keyClick(box, Qt.Key.Key_Return)
    assert clicked == ["Install"]
    box.show()
    box.setFocus()  # no button has the focus: the default answers, and the default is Cancel
    QTest.keyClick(box, Qt.Key.Key_Return)
    assert clicked == ["Install", "Cancel"]
