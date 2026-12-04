"""``ui.combine_window`` (DC-9, RD-70): the order of the files, the pictures, the answer.

The window makes nothing: every test reads what it emits. The pictures are handed to it as PNG
bytes, the way the app hands a worker's answer on.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtCore import QBuffer, QIODevice, Qt
from PySide6.QtGui import QColor, QImage, QPalette
from PySide6.QtTest import QTest
from pytestqt.qtbot import QtBot

from morphwheel.ui.combine_window import MIN_FILES, PREVIEW_SIDE, THUMB, CombineWindow

pytestmark = pytest.mark.usefixtures("qapp")

FILES = [Path("C:/scans/scan10.png"), Path("C:/scans/scan2.png"), Path("C:/scans/Scan1.pdf")]
NATURAL = ["Scan1.pdf", "scan2.png", "scan10.png"]


def png(color: str, size: tuple[int, int] = (40, 60)) -> bytes:
    image = QImage(size[0], size[1], QImage.Format.Format_RGB32)
    image.fill(QColor(color))
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    assert image.save(buffer, "PNG")
    return bytes(buffer.data().data())


class Heard:
    """What the window emitted."""

    def __init__(self, window: CombineWindow) -> None:
        self.confirmed: list[tuple[Path, ...]] = []
        self.cancelled = 0
        self.wanted: list[Path] = []
        window.confirmed.connect(self.confirmed.append)
        window.cancelled.connect(self._cancel)
        window.preview_wanted.connect(self.wanted.append)

    def _cancel(self) -> None:
        self.cancelled += 1


@pytest.fixture
def window(qtbot: QtBot) -> CombineWindow:
    w = CombineWindow()
    qtbot.addWidget(w)
    return w


def names(window: CombineWindow) -> list[str]:
    return [p.name for p in window.order()]


def rows(window: CombineWindow) -> list[str]:
    return [window.list.item(i).text() for i in range(window.list.count())]


def test_the_files_come_in_natural_order_and_every_one_asks_for_its_picture(
    window: CombineWindow,
) -> None:
    heard = Heard(window)
    assert not window.waiting
    window.set_files(FILES)
    assert window.waiting
    assert names(window) == NATURAL  # scan2 before scan10, whatever the drag's order was
    assert rows(window) == ["1.  Scan1.pdf", "2.  scan2.png", "3.  scan10.png"]
    assert [p.name for p in heard.wanted] == NATURAL
    assert window.heading.text() == ("One PDF from 3 files, in this order. Drag a row to move it.")
    assert "not changed" in window.note.text()
    assert window.windowTitle() == "Combine into one PDF"
    assert window.list.currentRow() == 0
    assert (window.up_button.isEnabled(), window.down_button.isEnabled()) == (False, True)
    assert window.combine_button.isEnabled()
    assert window.combine_button.isDefault()
    assert PREVIEW_SIDE >= 2.5 * THUMB  # sharp at 250 % too
    assert heard.confirmed == []
    assert heard.cancelled == 0


def test_the_buttons_and_the_keys_move_the_selected_file(
    window: CombineWindow, qtbot: QtBot
) -> None:
    window.set_files(FILES)
    window.show()
    qtbot.waitExposed(window)
    window.down_button.click()
    assert names(window) == ["scan2.png", "Scan1.pdf", "scan10.png"]
    assert window.list.currentRow() == 1  # the selection travels with the file
    assert rows(window)[1] == "2.  Scan1.pdf"
    window.down_button.click()
    assert names(window) == ["scan2.png", "scan10.png", "Scan1.pdf"]
    assert (window.up_button.isEnabled(), window.down_button.isEnabled()) == (True, False)
    window.down_button.click()  # already last: nothing moves
    window.move_current(1)
    assert names(window) == ["scan2.png", "scan10.png", "Scan1.pdf"]

    window.list.setFocus()
    QTest.keyClick(window.list, Qt.Key.Key_Up, Qt.KeyboardModifier.AltModifier)
    assert names(window) == ["scan2.png", "Scan1.pdf", "scan10.png"]
    assert window.list.currentRow() == 1
    QTest.keyClick(window.list, Qt.Key.Key_Down, Qt.KeyboardModifier.AltModifier)
    assert names(window) == ["scan2.png", "scan10.png", "Scan1.pdf"]
    QTest.keyClick(window.list, Qt.Key.Key_Up)  # without Alt: the selection only
    assert names(window) == ["scan2.png", "scan10.png", "Scan1.pdf"]
    assert window.list.currentRow() == 1


def test_a_row_dragged_by_the_mouse_is_renumbered(window: CombineWindow) -> None:
    """What an internal move does to the model: one row leaves and comes back elsewhere."""
    window.set_files(FILES)
    model = window.list.model()
    assert model.moveRow(model.index(-1, -1), 2, model.index(-1, -1), 0)
    assert names(window) == ["scan10.png", "Scan1.pdf", "scan2.png"]
    assert rows(window) == ["1.  scan10.png", "2.  Scan1.pdf", "3.  scan2.png"]
    flags = window.list.item(0).flags()
    assert flags & Qt.ItemFlag.ItemIsDragEnabled
    assert not flags & Qt.ItemFlag.ItemIsDropEnabled  # a row is never dropped onto another
    assert not flags & Qt.ItemFlag.ItemIsEditable


def test_confirm_emits_the_order_once_and_hides(window: CombineWindow, qtbot: QtBot) -> None:
    heard = Heard(window)
    window.set_files(FILES)
    window.show()
    window.move_current(1)
    window.combine_button.click()
    assert [[p.name for p in order] for order in heard.confirmed] == [
        ["scan2.png", "Scan1.pdf", "scan10.png"]
    ]
    assert heard.confirmed[0][0] == Path("C:/scans/scan2.png")  # the whole paths
    assert not window.isVisible()
    assert not window.waiting
    window.confirm()  # answered already: a second Enter does nothing
    window.close()  # and closing an answered window cancels nothing
    assert len(heard.confirmed) == 1
    assert heard.cancelled == 0


def test_enter_confirms_and_esc_cancel_and_closing_cancel(
    window: CombineWindow, qtbot: QtBot
) -> None:
    heard = Heard(window)
    window.set_files(FILES)
    window.show()
    qtbot.waitExposed(window)
    window.list.setFocus()
    QTest.keyClick(window.list, Qt.Key.Key_Return)
    assert len(heard.confirmed) == 1

    for cancel in (
        lambda: QTest.keyClick(window.list, Qt.Key.Key_Escape),
        window.cancel_button.click,
        window.close,
    ):
        window.set_files(FILES)
        window.show()
        cancel()
        assert not window.isVisible()
        assert not window.waiting
    assert heard.cancelled == 3
    assert len(heard.confirmed) == 1
    window.cancel()  # nothing is waiting: no second signal
    assert heard.cancelled == 3


def test_fewer_than_two_files_cannot_be_combined(window: CombineWindow) -> None:
    heard = Heard(window)
    assert MIN_FILES == 2
    window.set_files(FILES[:1])
    assert not window.combine_button.isEnabled()
    assert window.heading.text().startswith("One PDF from 1 file,")
    window.confirm()
    assert heard.confirmed == []
    assert window.waiting
    window.set_files([])
    assert not window.waiting
    assert (window.up_button.isEnabled(), window.down_button.isEnabled()) == (False, False)
    window.move_current(1)  # no row: nothing to move


def test_a_newer_set_of_files_replaces_the_one_shown(window: CombineWindow) -> None:
    heard = Heard(window)
    window.set_files(FILES)
    window.move_current(1)
    newer = [Path("D:/b.jpg"), Path("D:/a.jpg")]
    window.set_files(newer)
    assert names(window) == ["a.jpg", "b.jpg"]
    assert heard.cancelled == 0  # one question, about the newest drop
    window.set_preview(FILES[0], png("#ff0000"), 9)  # an answer for the older set: ignored
    assert rows(window) == ["1.  a.jpg", "2.  b.jpg"]
    window.confirm()
    assert heard.confirmed == [(Path("D:/a.jpg"), Path("D:/b.jpg"))]


def _center(window: CombineWindow, row: int) -> QColor:
    pixmap = window.list.item(row).icon().pixmap(THUMB, THUMB)
    image = pixmap.toImage()
    return image.pixelColor(image.width() // 2, image.height() // 2)


def test_a_picture_and_a_page_count_arrive_later_and_travel_with_the_row(
    window: CombineWindow,
) -> None:
    window.set_files(FILES)
    base = window.palette().color(QPalette.ColorRole.Base)
    assert _center(window, 0).name() == base.name()  # a blank page until the picture comes
    pdf = Path("C:/scans/Scan1.pdf")
    window.set_preview(pdf, png("#c81e1e"), 12)
    window.set_preview(Path("C:/scans/scan2.png"), png("#1e1ec8"), 1)
    assert _center(window, 0).name() == "#c81e1e"
    assert _center(window, 1).name() == "#1e1ec8"
    assert rows(window) == ["1.  Scan1.pdf\n12 pages", "2.  scan2.png", "3.  scan10.png"]
    window.move_current(1)
    assert rows(window) == ["1.  scan2.png", "2.  Scan1.pdf\n12 pages", "3.  scan10.png"]
    assert _center(window, 1).name() == "#c81e1e"


def test_a_file_without_a_picture_keeps_its_blank_page_and_can_be_combined(
    window: CombineWindow,
) -> None:
    heard = Heard(window)
    window.set_files(FILES)
    base = window.palette().color(QPalette.ColorRole.Base).name()
    window.set_preview(FILES[0], None, 0)
    window.set_preview(FILES[1], b"not a picture", 0)
    window.set_preview(FILES[2], b"", -3)
    assert [_center(window, row).name() for row in range(3)] == [base] * 3
    assert rows(window) == ["1.  Scan1.pdf", "2.  scan2.png", "3.  scan10.png"]
    window.confirm()
    assert len(heard.confirmed) == 1


def test_a_wide_and_a_tall_picture_both_fit_the_rows_box(window: CombineWindow) -> None:
    window.set_files(FILES)
    window.set_preview(FILES[0], png("#00aa00", (300, 30)), 1)
    window.set_preview(FILES[1], png("#00aa00", (30, 300)), 1)
    for path in FILES[:2]:
        row = names(window).index(path.name)
        image = window.list.item(row).icon().pixmap(THUMB, THUMB).toImage()
        green = [
            (x, y)
            for x in range(image.width())
            for y in range(image.height())
            if image.pixelColor(x, y).name() == "#00aa00"
        ]
        assert green
        xs, ys = [x for x, _ in green], [y for _, y in green]
        wide = (max(xs) - min(xs)) > (max(ys) - min(ys))
        assert wide == (path == FILES[0])  # the shape is kept
        assert image.pixelColor(0, 0).alpha() == 0  # and the box around it is clear


def test_the_window_has_no_tooltips_and_names_its_list(window: CombineWindow) -> None:
    window.set_files(FILES)
    assert window.list.accessibleName() == "The files, in the order of their pages"
    assert all(not window.list.item(i).toolTip() for i in range(window.list.count()))
    for button in (
        window.up_button,
        window.down_button,
        window.cancel_button,
        window.combine_button,
    ):
        assert button.text()
        assert not button.toolTip()
    assert [b.text() for b in (window.cancel_button, window.combine_button)] == [
        "Cancel",
        "Combine",
    ]


@pytest.mark.usefixtures("rtl")
def test_rtl_mirrors_the_buttons_and_keeps_the_order_top_to_bottom(qtbot: QtBot) -> None:
    window = CombineWindow()
    qtbot.addWidget(window)
    window.set_files(FILES)
    window.show()
    qtbot.waitExposed(window)
    assert window.layoutDirection() == Qt.LayoutDirection.RightToLeft
    assert window.combine_button.x() < window.cancel_button.x() < window.up_button.x()
    first = window.list.visualItemRect(window.list.item(0))
    second = window.list.visualItemRect(window.list.item(1))
    assert first.bottom() < second.top() + 1
    assert names(window) == NATURAL


def test_high_contrast_colors_come_from_the_palette(qtbot: QtBot) -> None:
    window = CombineWindow()
    qtbot.addWidget(window)
    palette = window.palette()
    palette.setColor(QPalette.ColorRole.Base, QColor("#000000"))
    palette.setColor(QPalette.ColorRole.Text, QColor("#ffff00"))
    window.setPalette(palette)
    window.set_files(FILES)
    image = window.list.item(0).icon().pixmap(THUMB, THUMB).toImage()
    assert image.pixelColor(image.width() // 2, image.height() // 2).name() == "#000000"
    seen = {
        image.pixelColor(x, y).name()
        for x in range(image.width())
        for y in range(image.height())
        if image.pixelColor(x, y).alpha() > 0
    }
    assert all(c[1:3] == c[3:5] and c[5:7] == "00" for c in seen)  # only black to yellow


def test_enter_presses_the_button_that_has_the_focus(window: CombineWindow, qtbot: QtBot) -> None:
    """Review: Enter on a focused Cancel fell through to the window and combined the files."""
    heard = Heard(window)
    window.set_files(FILES)
    window.show()
    qtbot.waitExposed(window)
    window.down_button.setFocus()
    QTest.keyClick(window.down_button, Qt.Key.Key_Return)
    assert names(window) == ["scan2.png", "Scan1.pdf", "scan10.png"]  # it moved the row
    assert heard.confirmed == []
    assert window.waiting
    window.cancel_button.setFocus()
    QTest.keyClick(window.cancel_button, Qt.Key.Key_Enter)
    assert heard.confirmed == []
    assert heard.cancelled == 1
    assert not window.isVisible()

    window.set_files(FILES)
    window.show()
    window.combine_button.setFocus()
    QTest.keyClick(window.combine_button, Qt.Key.Key_Return)
    assert len(heard.confirmed) == 1  # once, not once by the button and once by the window


def test_a_window_nobody_holds_is_freed() -> None:
    """No slot keeps the window alive from C++ (a lambda capturing ``self`` would): a window that
    outlives its app is destroyed by Qt while Python finalizes, and the process crashes at exit
    (0xC0000409, seen on CI after S18). The no-lambda rule of ``ui/tray.py``."""
    import gc
    import weakref

    window = CombineWindow()
    window.set_files(FILES)
    gone = weakref.ref(window)
    del window
    gc.collect()
    assert gone() is None
