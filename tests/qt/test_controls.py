"""``ui.controls`` (RD-48, S8 file 15): the toggle, the segmented picker, the size preview."""

from __future__ import annotations

import pytest
from PySide6.QtCore import QEvent, QPoint, Qt
from PySide6.QtGui import QFocusEvent, QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget
from pytestqt.qtbot import QtBot

from morphwheel.ui.controls import Segmented, SizePreview, Toggle


def grab(widget: QWidget) -> QImage:
    return widget.grab().toImage()


def test_a_toggle_flips_on_click_and_space_and_says_its_state(qtbot: QtBot) -> None:
    toggle = Toggle("On", "Off")
    qtbot.addWidget(toggle)
    toggle.show()
    clicks: list[bool] = []
    toggle.clicked.connect(lambda checked: clicks.append(checked))  # the one-argument overload
    assert toggle.state_text == "Off"
    off = grab(toggle)
    QTest.mouseClick(toggle, Qt.MouseButton.LeftButton, pos=toggle.rect().center())
    assert toggle.isChecked()
    assert toggle.state_text == "On"
    assert grab(toggle) != off  # the knob and the track changed
    toggle.setFocus()
    QTest.keyClick(toggle, Qt.Key.Key_Space)
    assert not toggle.isChecked()
    assert clicks == [True, False]  # the user's gestures only
    toggle.setChecked(True)  # a refresh: no click
    assert clicks == [True, False]


def test_a_toggle_mirrors_right_to_left(qtbot: QtBot) -> None:
    toggle = Toggle("On", "Off")
    qtbot.addWidget(toggle)
    toggle.setChecked(True)
    toggle.resize(toggle.sizeHint())
    ltr = grab(toggle)
    toggle.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
    rtl = grab(toggle)
    # The track moved to the other side: the two renderings are each other's opposite, roughly.
    assert ltr != rtl
    assert ltr.flipped(Qt.Orientation.Horizontal) != ltr  # and the toggle isn't symmetric


def test_the_picker_is_one_stop_whose_arrows_choose_with_one_click_each(qtbot: QtBot) -> None:
    picker = Segmented(["Small", "Medium", "Large"])
    qtbot.addWidget(picker)
    picker.show()
    picked: list[int] = []
    picker.group.buttonClicked.connect(lambda b: picked.append(picker.group.id(b)))
    picker.group.button(1).click()
    assert all(b.focusPolicy() == Qt.FocusPolicy.NoFocus for b in picker.group.buttons())
    assert picker.focusPolicy() == Qt.FocusPolicy.StrongFocus
    picker.setFocus()
    QTest.keyClick(picker, Qt.Key.Key_Right)
    QTest.keyClick(picker, Qt.Key.Key_Right)  # already the last: nothing
    assert picker.group.checkedId() == 2
    picker.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
    QTest.keyClick(picker, Qt.Key.Key_Right)  # mirrored: right is back
    assert picker.group.checkedId() == 1
    assert picked == [1, 2, 1]


def test_a_click_on_a_segment_selects_it(qtbot: QtBot) -> None:
    picker = Segmented(["S", "M", "L"])
    qtbot.addWidget(picker)
    picker.show()
    small = picker.group.button(0)
    QTest.mouseClick(small, Qt.MouseButton.LeftButton, pos=QPoint(small.width() // 2, 5))
    assert picker.group.checkedId() == 0


def test_the_preview_keeps_the_sizes_proportions_and_draws_the_wheel(qtbot: QtBot) -> None:
    preview = SizePreview()
    qtbot.addWidget(preview)
    sizes = {s: preview.drawn_diameter(s) for s in ("S", "M", "L")}  # type: ignore[arg-type]
    assert sizes["S"] < sizes["M"] < sizes["L"] <= preview.width()

    def opaque_span(image: QImage) -> int:
        """The drawn wheel's width across the middle: pixels unlike the background."""
        row = image.height() // 2
        ground = image.pixelColor(0, 0)

        def drawn(x: int) -> bool:
            c = image.pixelColor(x, row)
            return abs(c.lightness() - ground.lightness()) > 6 or c.alpha() != ground.alpha()

        xs = [x for x in range(image.width()) if drawn(x)]
        return xs[-1] - xs[0] if xs else 0

    spans = {}
    for size in ("S", "M", "L"):
        preview.set_wheel_size(size)  # type: ignore[arg-type]
        spans[size] = opaque_span(grab(preview))
    assert 0 < spans["S"] < spans["M"] < spans["L"]
    assert spans["L"] == pytest.approx(sizes["L"], abs=3)


# --------------------------------------------------------------------------- motion (S8 file 16)
def test_the_knob_slides_with_motion_and_jumps_without(qtbot: QtBot) -> None:
    moving = Toggle("On", "Off", lambda: True)
    still = Toggle("On", "Off")
    for toggle in (moving, still):
        qtbot.addWidget(toggle)
        toggle.show()
        qtbot.waitExposed(toggle)
        toggle.click()
        assert toggle.isChecked()  # the state is at once; only the drawing moves
    assert still.knob == 1.0
    assert moving.knob < 1.0
    qtbot.waitUntil(lambda: moving.slide.state() != moving.slide.State.Running, timeout=2000)
    assert moving.knob == 1.0


def test_the_selection_card_slides_to_the_chosen_segment(qtbot: QtBot) -> None:
    picker = Segmented(["Small", "Medium", "Large"], lambda: True)
    qtbot.addWidget(picker)
    picker.group.button(0).setChecked(True)
    picker.show()
    qtbot.waitExposed(picker)
    first = picker.card
    assert first is not None
    assert first == picker.group.button(0).geometry()
    picker.group.button(2).click()
    assert picker.group.checkedId() == 2
    moving = picker.card
    assert moving is not None
    assert moving != picker.group.button(2).geometry()  # on its way
    qtbot.waitUntil(lambda: picker.slide.state() != picker.slide.State.Running, timeout=2000)
    assert picker.card == picker.group.button(2).geometry()


def test_arrows_home_end_and_down_choose_and_start_from_the_first(qtbot: QtBot) -> None:
    picker = Segmented(["S", "M", "L"])
    qtbot.addWidget(picker)
    picker.show()
    picker.setFocus()
    QTest.keyClick(picker, Qt.Key.Key_Right)  # nothing chosen yet: the first, not the second
    assert picker.group.checkedId() == 0
    QTest.keyClick(picker, Qt.Key.Key_End)
    assert picker.group.checkedId() == 2
    QTest.keyClick(picker, Qt.Key.Key_Up)
    assert picker.group.checkedId() == 1
    QTest.keyClick(picker, Qt.Key.Key_Home)
    assert picker.group.checkedId() == 0


def test_the_focus_ring_is_for_the_keyboard_only(qtbot: QtBot) -> None:
    holder = QWidget()
    qtbot.addWidget(holder)
    toggle = Toggle("On", "Off", parent=holder)
    holder.show()
    QApplication.sendEvent(
        toggle, QFocusEvent(QEvent.Type.FocusIn, Qt.FocusReason.MouseFocusReason)
    )
    assert not toggle.property("keyboard_focus")  # a click: no ring
    QApplication.sendEvent(toggle, QFocusEvent(QEvent.Type.FocusIn, Qt.FocusReason.TabFocusReason))
    assert toggle.property("keyboard_focus")  # Tab: the ring
