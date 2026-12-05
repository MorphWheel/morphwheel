"""Windows' polite close vs a window's own close (RD-47, platform/close_requests.py).

The message sequences are the ones logged with a probe window and real input on 2026-12-05.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes as wt

from morphwheel.platform.close_requests import WM_CLOSE, CloseRequests, message_of

WM_NCLBUTTONDOWN, WM_SYSKEYDOWN, WM_SYSCOMMAND = 0x00A1, 0x0104, 0x0112
HTCLOSE, VK_MENU, VK_F4, SC_CLOSE = 0x14, 0x12, 0x73, 0xF060


def close(time: int, hwnd: int = 7) -> tuple[int, int, int, int, int]:
    return (hwnd, WM_CLOSE, 0, 0, time)


def test_a_posted_close_seen_twice_in_a_row_is_a_request_to_close_the_app() -> None:
    requests = CloseRequests()
    assert not requests.seen(close(500))  # the event dispatcher takes it from the queue
    assert requests.seen(close(500))  # the window procedure: the same message again (taskkill)


def test_the_x_and_alt_f4_are_not() -> None:
    requests = CloseRequests()
    assert not requests.seen((7, WM_NCLBUTTONDOWN, HTCLOSE, 0, 100))  # the ✕
    assert not requests.seen(close(100))  # sent by DefWindowProc: seen once
    assert not requests.seen((7, WM_SYSKEYDOWN, VK_MENU, 0, 200))  # Alt+F4
    assert not requests.seen((7, WM_SYSKEYDOWN, VK_F4, 0, 210))
    assert not requests.seen((7, WM_SYSCOMMAND, SC_CLOSE, 0, 210))
    assert not requests.seen(close(210))


def test_two_closes_that_differ_are_two_own_closes() -> None:
    requests = CloseRequests()
    assert not requests.seen(close(100))
    assert not requests.seen(close(300))  # another time
    assert not requests.seen(close(300, hwnd=8))  # another window
    assert not requests.seen((8, 0x000F, 0, 0, 300))  # a repeated non-close is nothing
    assert not requests.seen((8, 0x000F, 0, 0, 300))


def test_message_of_reads_a_real_msg() -> None:
    msg = wt.MSG(wt.HWND(0x1234), WM_CLOSE, 2, 3, 99)
    assert message_of(ctypes.addressof(msg)) == (0x1234, WM_CLOSE, 2, 3, 99)
    assert message_of(ctypes.addressof(wt.MSG())) == (0, 0, 0, 0, 0)  # a null hwnd reads as 0
