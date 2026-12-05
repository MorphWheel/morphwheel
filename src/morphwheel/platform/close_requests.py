"""Telling Windows' polite close apart from a window's own close (RD-47, extended 2026-12-05).

``taskkill`` without ``/F``, Task Manager's *End task* and similar tools post ``WM_CLOSE`` to a
process's windows to ask the *app* to close. They send it only to the visible windows when there
are any, and to the hidden ones otherwise (proven with a probe window, 2026-12-05). So with
Settings, Combine or Help open, the request reached that window and not the hidden wheel, and
the app closed the window and kept running.

A window's own close comes another way. The ✕, Alt+F4, the window menu and the taskbar's *Close
window* go through ``WM_SYSCOMMAND``, and ``DefWindowProc`` then *sends* ``WM_CLOSE`` straight
to the window procedure. A *posted* ``WM_CLOSE`` comes through the message queue instead, and
Qt's native event filter sees it twice in a row: once when the event dispatcher takes it from
the queue, and again, unchanged, in the window procedure. A sent one is seen once. Logged with a
probe window and real input, 2026-12-05: ✕ once, Alt+F4 once, ``taskkill`` twice. (The
``SC_CLOSE`` itself doesn't reliably reach the filter: a real click on ✕ showed none.)

So a ``WM_CLOSE`` that is the same message as the one the filter saw just before is a request
to close the app. If Qt ever stops showing queued messages twice, nothing is recognized, and the
app falls back to closing only the window: never the other way round.

This module is pure: ``message_of`` reads the ``MSG`` a native event filter is given, and
``CloseRequests`` decides. The filter itself is the app's (only the app wires layers).
"""

from __future__ import annotations

from ctypes import wintypes as wt
from dataclasses import dataclass

WM_CLOSE = 0x0010

Message = tuple[int, int, int, int, int]  # hwnd, message, wParam, lParam, time


def message_of(address: int) -> Message:
    """``(hwnd, message, wParam, lParam, time)`` of the ``MSG`` at ``address``."""
    msg = wt.MSG.from_address(address)
    return int(msg.hWnd or 0), int(msg.message), int(msg.wParam), int(msg.lParam), int(msg.time)


@dataclass
class CloseRequests:
    """Fed every message the filter sees; says when one is Windows asking the app to close."""

    _last: Message | None = None

    def seen(self, message: Message) -> bool:
        """True for a ``WM_CLOSE`` seen a second time in a row: one that came through the queue."""
        previous, self._last = self._last, message
        return message[1] == WM_CLOSE and message == previous
