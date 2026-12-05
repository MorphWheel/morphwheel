"""``ui.tray``: the four states and their icons, the tooltips, the menu's signals, the click
routing, and the working animation (phase-3 §6.1, §8)."""

from __future__ import annotations

import pytest
from PySide6.QtCore import QSize
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QSystemTrayIcon
from pytestqt.qtbot import QtBot

from morphwheel.ui.icon import CUT_DEG, half_centre, split_disc
from morphwheel.ui.tray import (
    ALERT_COLOR,
    DISC_R,
    FRAMES,
    SLIDE,
    TrayIcon,
    TrayState,
    tray_icon,
)

pytestmark = pytest.mark.usefixtures("qapp")

Trigger = QSystemTrayIcon.ActivationReason.Trigger


def image(
    state: TrayState, size: int = 32, *, frame: int = 0, light: bool = False, motion: bool = True
) -> QImage:
    icon = tray_icon(state, frame=frame, light=light, motion=motion)
    return icon.pixmap(QSize(size, size)).toImage()


def halves(size: int) -> tuple[tuple[int, int], tuple[int, int]]:
    """A pixel well inside the upper half and one well inside the lower (RD-58: the split disc,
    cut on the north-east diagonal)."""
    upper, lower = split_disc(size / 2, size / 2, size * DISC_R, size * SLIDE, CUT_DEG)
    a, b = half_centre(upper), half_centre(lower)
    return (int(a.x()), int(a.y())), (int(b.x()), int(b.y()))


@pytest.mark.parametrize("size", [16, 20, 24, 25, 32, 40, 48])
def test_the_icon_paints_at_any_requested_size(size: int) -> None:
    img = image(TrayState.NORMAL, size)
    assert img.width() == size
    assert img.height() == size
    up, low = halves(size)
    assert img.pixelColor(*up).alpha() == 255  # the upper half, solid
    assert 100 < img.pixelColor(*low).alpha() < 200  # the lower one lighter: two halves, one ink
    assert img.pixelColor(0, 0).alpha() == 0  # no plate in the tray


def test_the_ink_follows_the_taskbar() -> None:
    up, _ = halves(32)
    assert image(TrayState.NORMAL, light=False).pixelColor(*up).lightness() > 200  # on dark
    assert image(TrayState.NORMAL, light=True).pixelColor(*up).lightness() < 60  # on light


def test_paused_dims_the_disc_and_marks_the_centre() -> None:
    normal = image(TrayState.NORMAL)
    paused = image(TrayState.PAUSED)
    up, low = halves(32)
    assert 0 < paused.pixelColor(*up).alpha() < normal.pixelColor(*up).alpha()
    assert 0 < paused.pixelColor(*low).alpha() < normal.pixelColor(*low).alpha()
    c = paused.width() // 2
    assert paused.pixelColor(c - 3, c).alpha() == 255  # the ‖ bars, at full strength
    assert paused.pixelColor(c + 2, c).alpha() == 255


def test_alert_adds_a_red_badge() -> None:
    img = image(TrayState.ALERT)
    s = img.width()
    probe = int(s * 0.9)  # inside the badge, outside the disc
    badge = img.pixelColor(probe, probe)
    assert badge.alpha() == 255
    assert badge.name() == ALERT_COLOR.name()
    assert image(TrayState.NORMAL).pixelColor(probe, probe).alpha() == 0


def test_working_turns_the_cut_with_motion_and_shows_a_dot_without() -> None:
    frames = [image(TrayState.WORKING, frame=i, motion=True) for i in range(FRAMES)]
    assert len({f.constBits().tobytes() for f in frames}) == FRAMES  # eight different frames
    assert frames[0].constBits().tobytes() == image(TrayState.NORMAL).constBits().tobytes()
    still = [image(TrayState.WORKING, frame=i, motion=False) for i in range(FRAMES)]
    assert len({f.constBits().tobytes() for f in still}) == 1  # nothing moves (C7)
    up, _ = halves(32)
    c = still[0].width() // 2
    assert still[0].pixelColor(c, c).alpha() == 255  # the fixed dot
    assert still[0].pixelColor(*up).alpha() < 255  # over a dimmed disc


# ----------------------------------------------------------------------------- the tray object
def test_tooltips_and_precedence(qtbot: QtBot) -> None:
    tray = TrayIcon(motion_enabled=lambda: False)
    assert tray.state is TrayState.NORMAL
    assert tray.tooltip == "Morphwheel: drag a file, then press Shift"
    tray.set_paused(True)
    assert tray.state is TrayState.PAUSED
    assert tray.tooltip == "Morphwheel is paused"
    tray.set_working(5, 12)
    assert tray.state is TrayState.WORKING  # a paused app can still finish a job
    assert tray.tooltip == "Converting 5 / 12…"
    tray.add_alert("a")
    tray.add_alert("b")
    assert tray.state is TrayState.ALERT  # an alert must be seen
    assert tray.tooltip == "2 problems. Click for details."
    tray.clear_alerts()
    tray.clear_working()
    assert tray.state is TrayState.PAUSED
    tray.set_paused(False)
    assert tray.state is TrayState.NORMAL


def test_the_menu_asks_and_pause_does_not_loop(qtbot: QtBot) -> None:
    tray = TrayIcon(motion_enabled=lambda: False)
    pause, settings, about, quit_ = tray.actions
    assert [a.text() for a in tray.actions] == [
        "Pause Morphwheel",
        "Settings…",
        "About Morphwheel",
        "Quit",
    ]
    assert not pause.isCheckable()  # RD-59: a command that names what a click does, no tick
    assert tray.menu.actions()[0] is tray.update_item  # first, hidden until an update waits
    assert not tray.update_item.isVisible()
    # RD-57: the last conversion first, then the app's own items, with How to use among them.
    assert [a.text() for a in tray.menu.actions() if not a.isSeparator()][1:] == [
        "Undo last conversion",
        "Show last result",
        "Pause Morphwheel",
        "Settings…",
        "How to use",
        "About Morphwheel",
        "Quit",
    ]  # RD-59: no log folder here; it is on Settings' About page
    assert [i for i, a in enumerate(tray.menu.actions()) if a.isSeparator()] == [3, 7]
    asked: list[object] = []
    tray.pause_toggled.connect(lambda v: asked.append(("pause", v)))
    tray.settings_requested.connect(lambda: asked.append("settings"))
    tray.about_requested.connect(lambda: asked.append("about"))
    tray.quit_requested.connect(lambda: asked.append("quit"))
    pause.trigger()  # a user click
    assert asked == [("pause", True)]
    assert not tray.paused  # nothing changes here: the store answers with set_paused
    tray.set_paused(True)  # the store's answer: no second ask
    assert tray.paused
    assert pause.text() == "Resume Morphwheel"  # what a click does now
    pause.trigger()
    assert asked == [("pause", True), ("pause", False)]
    tray.set_paused(False)
    assert pause.text() == "Pause Morphwheel"
    assert not tray.paused
    asked.clear()
    for action in (settings, about, quit_):
        action.trigger()
    assert asked == ["settings", "about", "quit"]


def test_a_click_shows_the_alerts_or_asks_for_the_settings(qtbot: QtBot) -> None:
    tray = TrayIcon(motion_enabled=lambda: False)
    seen: list[object] = []
    tray.settings_requested.connect(lambda: seen.append("settings"))
    tray.alert_clicked.connect(seen.append)
    tray._on_activated(Trigger)
    assert seen == ["settings"]
    tray.add_alert("first")
    tray.add_alert("second")
    tray._on_activated(
        QSystemTrayIcon.ActivationReason.DoubleClick
    )  # ignored (Windows: after a Trigger)
    assert seen == ["settings"]
    tray._on_activated(Trigger)
    assert seen == ["settings", "first\n\nsecond"]
    assert tray.alerts == ()
    assert tray.state is TrayState.NORMAL


def test_the_animation_runs_only_while_working_shown_and_moving(qtbot: QtBot) -> None:
    motion = [True]
    tray = TrayIcon(motion_enabled=lambda: motion[0])
    tray.set_working(0, 4)
    assert not tray.animating  # not shown yet
    tray.show()
    assert tray.visible
    assert tray.animating
    qtbot.waitUntil(lambda: tray.frame >= 2, timeout=2000)  # the arc walks
    painted: list[object] = []
    tray._icon.setIcon = painted.append  # type: ignore[method-assign]
    tray.set_working(1, 4)  # a progress tick doesn't restart the timer…
    tray.set_working(2, 4)
    assert painted == []  # …and doesn't hand the shell an unchanged icon
    assert tray.animating
    before = tray.frame
    qtbot.waitUntil(lambda: tray.frame != before, timeout=2000)
    tray.add_alert("x")
    assert not tray.animating  # the alert covers the arc: nothing to animate
    tray.clear_alerts()
    assert tray.animating
    tray.hide()
    assert not tray.animating
    assert not tray.visible
    tray.show()
    assert tray.animating
    tray.clear_working()
    assert not tray.animating
    motion[0] = False
    tray.set_working(0, 4)
    assert not tray.animating  # C7: a fixed dot, no timer
    tray.hide()


def test_the_update_item_shows_while_an_update_waits(qtbot: QtBot) -> None:
    tray = TrayIcon(motion_enabled=lambda: False)
    asked: list[str] = []
    tray.update_requested.connect(lambda: asked.append("update"))
    tray.set_update("0.2.1")
    assert tray.update_item.isVisible()
    assert tray.update_item.text() == "Update to 0.2.1…"
    tray.update_item.trigger()
    assert asked == ["update"]
    tray.set_update(None)
    assert not tray.update_item.isVisible()


def test_a_taskbar_mode_switch_repaints_the_icon(qtbot: QtBot) -> None:
    """Windows' theme message reaches Qt as ApplicationPaletteChange events on the style hints
    (three per message): the tray reads the taskbar mode again, once."""
    from PySide6.QtCore import QCoreApplication, QEvent
    from PySide6.QtGui import QGuiApplication

    reads: list[int] = []
    light = {"on": False}

    def light_taskbar() -> bool:
        reads.append(1)
        return light["on"]

    tray = TrayIcon(motion_enabled=lambda: False, light_taskbar=light_taskbar)
    before = len(reads)
    light["on"] = True  # the user switched the taskbar to Light; the app mode stayed
    for _ in range(3):
        QCoreApplication.sendEvent(
            QGuiApplication.styleHints(), QEvent(QEvent.Type.ApplicationPaletteChange)
        )
    qtbot.waitUntil(lambda: len(reads) > before, timeout=1000)
    QCoreApplication.processEvents()
    assert len(reads) == before + 1  # three events, one refresh
    assert tray._light is True


def test_the_last_conversion_is_reachable_from_the_menu(qtbot: QtBot) -> None:
    """RD-57 (audit F5): Undo and Show without the toast; off until there is something."""
    tray = TrayIcon(motion_enabled=lambda: False)
    assert not tray.undo_item.isEnabled()
    assert not tray.show_item.isEnabled()
    asked: list[str] = []
    tray.undo_last_requested.connect(lambda: asked.append("undo"))
    tray.show_last_requested.connect(lambda: asked.append("show"))
    tray.help_requested.connect(lambda: asked.append("help"))
    tray.set_last_result(undo=True, show=True)
    tray.undo_item.trigger()
    tray.show_item.trigger()
    tray.help_item.trigger()
    assert asked == ["undo", "show", "help"]
    tray.set_last_result(undo=False, show=True)  # undone in part: what is left can be shown
    assert not tray.undo_item.isEnabled()
    assert tray.show_item.isEnabled()
