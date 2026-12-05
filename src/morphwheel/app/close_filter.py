"""A native event filter that turns Windows' polite close into the app's quit (RD-47).

``platform.close_requests`` decides which ``WM_CLOSE`` is Windows asking the app to close. This
filter feeds it, and only for our own top-level windows (the hidden wheel among them): a window
Qt or COM makes for itself is not ours to judge. When it is such a request, the message goes no
further, so the window it reached stays as it is until the app's quit closes everything, and
``requested`` is emitted once.
"""

from __future__ import annotations

import logging
from typing import Any

from PySide6.QtCore import QAbstractNativeEventFilter, QObject, Qt, Signal
from PySide6.QtWidgets import QApplication

from morphwheel.platform.close_requests import CloseRequests, message_of

log = logging.getLogger(__name__)


class _Notifier(QObject):
    requested = Signal()


class CloseFilter(QAbstractNativeEventFilter):
    """Install with ``QApplication.installNativeEventFilter``; connect to ``requested``."""

    def __init__(self) -> None:
        super().__init__()
        self._notifier = _Notifier()
        self.requested = self._notifier.requested
        self._requests = CloseRequests()
        self._sent = False
        self._failed = False

    def nativeEventFilter(self, event_type: Any, message: Any) -> Any:  # noqa: N802
        try:
            seen = message_of(int(message))
            if self._requests.seen(seen) and _ours(seen[0]):
                if not self._sent:
                    self._sent = True
                    self.requested.emit()
                return True, 0
        except Exception:
            if not self._failed:  # never raise into Qt's loop; say it once
                self._failed = True
                log.exception("the close filter failed; Windows' close request is left to Qt")
        return False, 0


def _ours(hwnd: int) -> bool:
    return any(
        int(widget.winId()) == hwnd
        for widget in QApplication.topLevelWidgets()
        # winId() on a widget that has no native window yet would make one
        if widget.testAttribute(Qt.WidgetAttribute.WA_WState_Created)
    )
