"""``platform.backdrop`` (RD-52): when glass is offered, and what Windows is asked for. The DWM
calls are replaced by a recorder: their real effect was checked by eye (the spike, C52)."""

from __future__ import annotations

import pytest

from morphwheel.platform import _win32 as w
from morphwheel.platform import backdrop


class _Dwm:
    def __init__(self, fail_on: int | None = None) -> None:
        self.calls: list[tuple[str, int, int]] = []
        self.fail_on = fail_on

    def DwmExtendFrameIntoClientArea(self, hwnd: int, margins: object) -> int:  # noqa: N802
        m = margins._obj  # type: ignore[attr-defined]  # byref's target
        self.calls.append(("extend", hwnd, m.cxLeftWidth))
        return 0

    def DwmSetWindowAttribute(self, hwnd: int, attr: int, data: object, size: int) -> int:  # noqa: N802
        value = data._obj.value  # type: ignore[attr-defined]
        self.calls.append(("attr", attr, value))
        return 1 if attr == self.fail_on else 0


@pytest.mark.parametrize(("kind", "expected"), [("mica", 2), ("acrylic", 3)])
def test_apply_asks_for_the_frame_the_scheme_the_corners_and_the_backdrop(
    monkeypatch: pytest.MonkeyPatch, kind: str, expected: int
) -> None:
    dwm = _Dwm()
    monkeypatch.setattr(w, "dwmapi", dwm)
    assert backdrop.apply(42, kind, dark=True)
    assert dwm.calls == [
        ("extend", 42, -1),  # the whole client area opened to the frame
        ("attr", w.DWMWA_USE_IMMERSIVE_DARK_MODE, 1),
        ("attr", w.DWMWA_WINDOW_CORNER_PREFERENCE, w.DWMWCP_ROUND),
        ("attr", w.DWMWA_SYSTEMBACKDROP_TYPE, expected),
    ]


def test_any_refusal_means_paint_solid(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(w, "dwmapi", _Dwm(fail_on=w.DWMWA_SYSTEMBACKDROP_TYPE))
    assert not backdrop.apply(42, "acrylic", dark=False)
    monkeypatch.setattr(w, "dwmapi", _Dwm())
    assert not backdrop.apply(42, "frosted", dark=False)  # not a kind we know
    assert not backdrop.apply(0, "mica", dark=False)  # no window


@pytest.mark.parametrize(
    ("build", "transparency", "high_contrast", "expected"),
    [
        (26300, 1, False, True),
        (22621, None, False, True),  # the value unset: Windows' default is on
        (22000, 1, False, False),  # Windows 11 21H2: no system backdrops
        (19045, 1, False, False),  # Windows 10
        (26300, 0, False, False),  # Transparency effects off
        (26300, 1, True, False),  # High Contrast
    ],
)
def test_glass_is_offered_only_where_windows_draws_it(
    monkeypatch: pytest.MonkeyPatch,
    build: int,
    transparency: int | None,
    high_contrast: bool,
    expected: bool,
) -> None:
    monkeypatch.setattr(backdrop, "windows_build", lambda: build)
    monkeypatch.setattr(backdrop.system, "hkcu_value", lambda key, name: transparency)
    monkeypatch.setattr(backdrop.system, "high_contrast", lambda: high_contrast)
    assert backdrop.supported() is expected


def test_the_margins_struct_has_the_sdk_layout() -> None:
    import ctypes

    assert ctypes.sizeof(w.MARGINS) == 16
