"""``ui.help_window`` (RD-57): the three steps, the checks, the pictures, Esc."""

from __future__ import annotations

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QImage, QPalette
from PySide6.QtTest import QTest
from pytestqt.qtbot import QtBot

from morphwheel.ui.help_window import (
    HelpWindow,
    StepKind,
    StepPicture,
    step_texts,
    trouble_texts,
)

pytestmark = pytest.mark.usefixtures("qapp")


def test_the_three_steps_say_the_whole_gesture(qtbot: QtBot) -> None:
    window = HelpWindow("shift")
    qtbot.addWidget(window)
    assert window.windowTitle() == "How to use Morphwheel"
    assert [s.caption.text() for s in window.steps] == [
        "1. Start dragging an image, a PDF or an Office file in File Explorer.",
        "2. Press Shift. The wheel opens at the pointer.",
        "3. Drop it on a slice. A new file appears next to it.",
    ]
    assert [s.picture.kind for s in window.steps] == ["drag", "key", "drop"]
    assert window.steps[1].picture.key_label == "Shift"
    assert "never changed" in window.safe.text()  # the safety promise, said once
    assert "your own Microsoft Office" in window.office.text()  # S19: no Office, no PDF slice
    assert "grayed out" in window.office.text()


def test_every_silent_case_is_named() -> None:
    """Audit F3 and F4: the key before the drag, another app's drag, the pause, the overflow."""
    first, source, paused, tray = trouble_texts("Shift")
    assert first == "Start the drag first, then press Shift."
    assert "File Explorer" in source
    assert "paused" in paused
    assert "restart" in paused
    assert "^" in tray
    assert len(step_texts("Shift")) == 3


def _render(kind: StepKind, ink: str, back: str) -> QImage:
    picture = StepPicture(kind, "Shift")
    palette = picture.palette()
    palette.setColor(QPalette.ColorRole.WindowText, QColor(ink))
    palette.setColor(QPalette.ColorRole.Window, QColor(back))
    palette.setColor(QPalette.ColorRole.Highlight, QColor("#0078D4"))
    picture.setPalette(palette)
    return picture.grab().toImage()


def _colors(image: QImage) -> set[str]:
    return {
        image.pixelColor(x, y).name()
        for y in range(image.height())
        for x in range(image.width())
        if image.pixelColor(x, y).alpha() == 255
    }


@pytest.mark.parametrize("kind", ["drag", "key", "drop"])
@pytest.mark.parametrize(("ink", "back"), [("#1b1b1b", "#f3f3f3"), ("#ffffff", "#202020")])
def test_each_picture_is_drawn_in_the_windows_own_ink(kind: StepKind, ink: str, back: str) -> None:
    colors = _colors(_render(kind, ink, back))
    assert ink in colors  # the palette's text colour, so Light, Dark and High Contrast follow
    if kind == "drop":
        assert "#0078d4" in colors  # the lit slot, in the accent
    else:
        assert "#0078d4" not in colors


def test_esc_and_close_hide_it_and_it_comes_back(qtbot: QtBot) -> None:
    window = HelpWindow()
    qtbot.addWidget(window)
    window.open_and_raise()
    assert window.isVisible()
    QTest.keyClick(window, Qt.Key.Key_Escape)
    assert not window.isVisible()
    window.open_and_raise()
    window.close_button.click()
    assert not window.isVisible()
