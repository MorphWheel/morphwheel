"""Windows' polite close reaching an open window quits the app (RD-47, app/close_filter.py)."""

from __future__ import annotations

import ctypes
from ctypes import wintypes as wt

import pytest
from PySide6.QtWidgets import QApplication, QWidget
from pytestqt.qtbot import QtBot

from morphwheel.app.close_filter import CloseFilter
from morphwheel.platform.close_requests import WM_CLOSE

WINDOWS_MSG = b"windows_generic_MSG"


WM_NCLBUTTONDOWN, HTCLOSE = 0x00A1, 0x14


def feed(f: CloseFilter, hwnd: int, message: int, wparam: int = 0, time: int = 500) -> bool:
    msg = wt.MSG(wt.HWND(hwnd), message, wparam, 0, time)
    handled, _ = f.nativeEventFilter(WINDOWS_MSG, ctypes.addressof(msg))
    return bool(handled)


@pytest.fixture
def window(qtbot: QtBot) -> QWidget:
    w = QWidget()
    qtbot.addWidget(w)
    w.show()
    return w


def test_a_close_from_outside_is_stopped_and_asks_the_app_to_quit(window: QWidget) -> None:
    f = CloseFilter()
    asked: list[int] = []
    f.requested.connect(lambda: asked.append(1))
    hwnd = int(window.winId())
    assert not feed(f, hwnd, WM_CLOSE)  # taken from the queue
    assert feed(f, hwnd, WM_CLOSE)  # in the window procedure: stopped, the window never sees it
    assert not feed(f, hwnd, WM_CLOSE, time=600)
    assert feed(f, hwnd, WM_CLOSE, time=600)
    assert asked == [1]  # once, however many windows Windows asks
    assert window.isVisible()


def test_the_windows_own_close_goes_through(window: QWidget) -> None:
    f = CloseFilter()
    asked: list[int] = []
    f.requested.connect(lambda: asked.append(1))
    hwnd = int(window.winId())
    assert not feed(f, hwnd, WM_NCLBUTTONDOWN, HTCLOSE)
    assert not feed(f, hwnd, WM_CLOSE)  # the ✕ or Alt+F4, sent once: Qt closes the window
    assert asked == []


def test_a_window_that_isnt_ours_is_left_alone(window: QWidget) -> None:
    f = CloseFilter()
    asked: list[int] = []
    f.requested.connect(lambda: asked.append(1))
    others = {int(w.winId()) for w in QApplication.topLevelWidgets()}
    stranger = max(others) + 4096
    assert not feed(f, stranger, WM_CLOSE)
    assert not feed(f, stranger, WM_CLOSE)  # a window Qt or COM made for itself
    assert asked == []


def test_a_broken_message_never_raises_into_qt(caplog: pytest.LogCaptureFixture) -> None:
    f = CloseFilter()
    assert f.nativeEventFilter(WINDOWS_MSG, "not an address") == (False, 0)
    assert f.nativeEventFilter(WINDOWS_MSG, None) == (False, 0)
    assert sum("close filter failed" in r.message for r in caplog.records) == 1  # said once
