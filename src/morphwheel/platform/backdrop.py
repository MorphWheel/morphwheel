"""The windows' glass (RD-52, S8 file 17): Windows 11's Mica and Acrylic, through DWM. No Qt.

Rules:

- **Only where Windows draws it.** ``supported`` is Windows 11 22H2 or later (build 22621, where
  ``DWMWA_SYSTEMBACKDROP_TYPE`` exists), *Transparency effects* on, and no High Contrast theme.
  It is read again at each window's creation, so a change in Settings reaches the next window.
- **``apply`` says whether Windows took every attribute.** The client area is opened to the frame
  (``DwmExtendFrameIntoClientArea``, all -1), the title bar follows the window's scheme, the
  corners are rounded and the backdrop is set. A window paints its own solid surface whenever
  ``apply`` returns ``False``: never a transparent or black one.
- **Spike 2026-11-29 (build 26300, over Remote Desktop):** every attribute returned ``S_OK`` on a
  framed Qt window and on a frameless, layered one (a toast), and Yuval saw Acrylic's blur over
  RDP. A screen grab from the session showed none of it, so it is checked by eye (C52).
- The caller passes a native window handle as an ``int``; this module never sees Qt (P1).
"""

from __future__ import annotations

import ctypes
import logging
import sys
from ctypes import byref
from typing import Literal

from morphwheel.platform import _win32 as w
from morphwheel.platform import system

log = logging.getLogger(__name__)

MIN_BUILD = 22621  # Windows 11 22H2: system backdrops
_PERSONALIZE = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
Kind = Literal["mica", "acrylic"]
_BACKDROP: dict[str, int] = {
    "mica": w.DWMSBT_MAINWINDOW,
    "acrylic": w.DWMSBT_TRANSIENTWINDOW,
}


def windows_build() -> int:
    return int(sys.getwindowsversion().build)


def transparency_enabled() -> bool:
    """Settings → Personalization → Colors → *Transparency effects*. Unknown → on (the default)."""
    value = system.hkcu_value(_PERSONALIZE, "EnableTransparency")
    return value != 0


def supported() -> bool:
    return windows_build() >= MIN_BUILD and transparency_enabled() and not system.high_contrast()


def _set(hwnd: int, attribute: int, value: int) -> bool:
    data = ctypes.c_int(value)
    result = w.dwmapi.DwmSetWindowAttribute(hwnd, attribute, byref(data), ctypes.sizeof(data))
    return int(result) == 0


def apply(hwnd: int, kind: str, dark: bool) -> bool:
    """Give the window ``kind`` of glass; ``False`` if anything wasn't accepted (paint solid)."""
    backdrop = _BACKDROP.get(kind)
    if backdrop is None or not hwnd:
        return False
    try:
        margins = w.MARGINS(-1, -1, -1, -1)
        ok = int(w.dwmapi.DwmExtendFrameIntoClientArea(hwnd, byref(margins))) == 0
        ok = _set(hwnd, w.DWMWA_USE_IMMERSIVE_DARK_MODE, 1 if dark else 0) and ok
        ok = _set(hwnd, w.DWMWA_WINDOW_CORNER_PREFERENCE, w.DWMWCP_ROUND) and ok
        ok = _set(hwnd, w.DWMWA_SYSTEMBACKDROP_TYPE, backdrop) and ok
    except OSError as e:  # a call Windows refused outright (an HRESULT raised by ctypes)
        log.info("glass: %s refused (%s)", kind, e)
        return False
    if not ok:
        log.info("glass: %s not accepted for this window; painting it solid", kind)
    return ok


def clear(hwnd: int) -> bool:
    """No backdrop again (High Contrast came on while the window was open): it paints solid."""
    try:
        return _set(hwnd, w.DWMWA_SYSTEMBACKDROP_TYPE, w.DWMSBT_NONE)
    except OSError:
        return False


def set_dark(hwnd: int, dark: bool) -> bool:
    """The title bar's scheme after a Light/Dark switch (the backdrop follows it)."""
    try:
        return _set(hwnd, w.DWMWA_USE_IMMERSIVE_DARK_MODE, 1 if dark else 0)
    except OSError:
        return False
