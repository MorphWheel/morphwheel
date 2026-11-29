"""The app's update flow (RD-43, RD-45): a check offers the release in a toast and the
tray; *Update* downloads, verifies, starts the installer and quits, never mid-drag or mid-job;
*Skip* and the setting hold; a tampered release installs nothing. GitHub is fake_github."""

from __future__ import annotations

import os
from collections.abc import Callable, Iterator
from dataclasses import replace
from pathlib import Path

import pytest
from pytestqt.qtbot import QtBot

from conftest import teardown_app
from fake_github import Server
from morphwheel.app import application as application_module
from morphwheel.app.application import UPDATE_TOAST_KEY, Application
from morphwheel.app.updates import Updater
from morphwheel.core.versions import Version
from morphwheel.platform import signature
from morphwheel.settings.paths import AppPaths
from morphwheel.ui.toasts.model import ActionKind
from morphwheel.ui.toasts.widget import ToastWidget

pytestmark = pytest.mark.usefixtures("qapp")


@pytest.fixture(scope="module")
def keys() -> tuple[bytes, bytes]:
    return signature.generate()


class Rig:
    def __init__(self, app: Application, server: Server, launched: list[Path], quits: list[int]):
        self.app, self.server, self.launched, self.quits = app, server, launched, quits

    def toast(self) -> ToastWidget | None:
        return next((t for t in self.app.toasts.visible if t.key == UPDATE_TOAST_KEY), None)

    def click(self, kind: ActionKind) -> None:
        toast = self.toast()
        assert toast is not None
        index = [a.kind for a in toast.model.actions].index(kind)
        toast.buttons[index].click()


@pytest.fixture
def rig(
    app_paths_tmp: AppPaths, keys: tuple[bytes, bytes], monkeypatch: pytest.MonkeyPatch
) -> Iterator[Callable[..., Rig]]:
    built: list[Application] = []
    monkeypatch.setattr(application_module, "INSTALL_QUIET_MS", 30)  # the quiet moment

    def make(*, key: bool = True, launch_ok: bool = True) -> Rig:
        server = Server(keys)
        updater = Updater(
            app_paths_tmp.data_dir / "updates",
            fetch=server.fetch,
            verify=server.verify,
            key_present=lambda: key,
            current=Version(0, 1, 0),
        )
        launched: list[Path] = []

        def launcher(path: Path) -> bool:
            launched.append(path)
            return launch_ok

        app = Application(
            ["morphwheel", "--motion", "off"],
            paths=app_paths_tmp,
            is_elevated=lambda: False,
            pool_size=1,
            updater=updater,
            installer_launcher=launcher,
        )
        quits: list[int] = []
        monkeypatch.setattr(app.qapp, "quit", lambda: quits.append(1))
        built.append(app)
        return Rig(app, server, launched, quits)

    try:
        yield make
    finally:
        for app in built:
            teardown_app(app)


def _checked(rig: Rig, qtbot: QtBot) -> None:
    rig.app.check_for_updates()
    qtbot.waitUntil(lambda: not rig.app.updater.busy, timeout=5000)


def test_a_check_offers_the_release_in_a_toast_and_the_tray(
    rig: Callable[..., Rig], qtbot: QtBot
) -> None:
    r = rig()
    _checked(r, qtbot)
    toast = r.toast()
    assert toast is not None
    assert toast.model.title == "Morphwheel 0.2.0 is available"
    assert [a.kind for a in toast.model.actions] == [
        ActionKind.UPDATE,
        ActionKind.RELEASE_NOTES,
        ActionKind.SKIP_VERSION,
    ]
    assert r.app.tray.update_item.isVisible()
    assert r.app.tray.update_item.text() == "Update to 0.2.0…"
    assert r.launched == []  # nothing downloaded or run before the click


def test_update_downloads_verifies_starts_the_installer_and_quits(
    rig: Callable[..., Rig], qtbot: QtBot
) -> None:
    r = rig()
    _checked(r, qtbot)
    r.click(ActionKind.UPDATE)
    qtbot.waitUntil(lambda: bool(r.launched), timeout=5000)
    [path] = r.launched
    assert path.name == "morphwheel-0.2.0-setup.exe"
    assert path.read_bytes() == r.server.installer
    assert r.quits == [1]


def test_update_waits_for_the_drag_to_end(rig: Callable[..., Rig], qtbot: QtBot) -> None:
    r = rig()
    _checked(r, qtbot)
    r.app.window.show()  # a drag is on: no download, no quit
    r.app.start_update()
    assert not r.app.updater.busy
    assert r.launched == []
    r.app.window.hide()  # the drag ends: the update goes on by itself
    qtbot.waitUntil(lambda: bool(r.launched), timeout=5000)
    assert r.quits == [1]


def test_a_verified_installer_waits_for_a_running_job(
    rig: Callable[..., Rig], qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
) -> None:
    r = rig()
    _checked(r, qtbot)
    jobs = {"n": 1}
    monkeypatch.setattr(type(r.app.dispatcher), "active_jobs", property(lambda self: jobs["n"]))
    r.app.updater.download(r.app.updater.release)  # type: ignore[arg-type]
    qtbot.waitUntil(lambda: r.app._installer is not None, timeout=5000)
    qtbot.wait(100)  # past the quiet moment
    assert r.launched == []  # a conversion is running: not now
    jobs["n"] = 0
    r.app._continue_update()  # what the job's end calls
    qtbot.waitUntil(lambda: bool(r.launched), timeout=5000)
    assert r.quits == [1]


def test_a_tampered_release_installs_nothing(rig: Callable[..., Rig], qtbot: QtBot) -> None:
    r = rig()
    _checked(r, qtbot)
    r.server.installer = b"X" + r.server.installer[1:]  # same size, other bytes
    r.click(ActionKind.UPDATE)
    qtbot.waitUntil(lambda: not r.app.updater.busy and r.toast() is not None, timeout=5000)
    qtbot.waitUntil(
        lambda: (t := r.toast()) is not None and t.model.title == "Couldn't update Morphwheel",
        timeout=5000,
    )
    assert r.launched == []
    assert r.quits == []
    assert not any((r.app.paths.data_dir / "updates").glob("*.exe"))


def test_skip_this_version_holds_until_a_newer_one(rig: Callable[..., Rig], qtbot: QtBot) -> None:
    r = rig()
    _checked(r, qtbot)
    r.click(ActionKind.SKIP_VERSION)
    assert r.app.settings_store.settings.updates.skipped == "0.2.0"
    assert not r.app.tray.update_item.isVisible()
    assert r.app.updater.check()  # the daily check: skipped, so nothing is offered
    qtbot.waitUntil(lambda: not r.app.updater.busy, timeout=5000)
    assert r.toast() is None or r.toast().model.kind.value != "hint"  # type: ignore[union-attr]
    assert not r.app.tray.update_item.isVisible()


def test_the_setting_stops_the_daily_check_but_not_a_manual_one(rig: Callable[..., Rig]) -> None:
    r = rig()
    store = r.app.settings_store
    store.update(updates=replace(store.settings.updates, check=False))
    assert not r.app.updater.check()  # the timer's check: off
    assert r.server.requests == []
    r.app.check_for_updates()  # Settings' button: always
    assert r.app.updater.busy


def test_without_the_release_key_nothing_is_checked(rig: Callable[..., Rig]) -> None:
    r = rig(key=False)
    r.app.show_settings("about")
    r.app.check_for_updates()
    assert r.server.requests == []
    window = r.app.settings_window
    assert window is not None
    assert "can't update itself" in window._update_row.description.text()


def test_an_installer_that_wont_start_is_said_and_the_app_stays(
    rig: Callable[..., Rig], qtbot: QtBot
) -> None:
    r = rig(launch_ok=False)
    _checked(r, qtbot)
    r.click(ActionKind.UPDATE)
    qtbot.waitUntil(lambda: bool(r.launched), timeout=5000)
    assert r.quits == []
    toast = r.toast()
    assert toast is not None
    assert toast.model.title == "Couldn't update Morphwheel"


def test_the_installer_is_started_detached_with_the_update_switch(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    started: list[tuple[list[str], int]] = []

    class Popen:
        def __init__(self, args: list[str], creationflags: int) -> None:
            if creationflags & application_module.CREATE_BREAKAWAY_FROM_JOB:
                raise OSError("access denied: the job forbids breakaway")
            started.append((args, creationflags))

    import subprocess

    monkeypatch.setattr(subprocess, "Popen", Popen)
    path = tmp_path / "morphwheel-0.2.0-setup.exe"
    assert application_module.launch_installer(path)
    [(args, flags)] = started  # the second try, without breakaway
    assert args[:6] == [
        str(path),
        "/SILENT",
        "/SUPPRESSMSGBOXES",
        "/NORESTART",
        "/NOCANCEL",
        "/update=1",
    ]
    assert args[6] == f"/waitpid={os.getpid()}"  # Setup waits for this process to end
    assert flags & application_module.DETACHED_PROCESS


# ----------------------------------------------------------------------------- the review's cases
def _downloaded(r: Rig, qtbot: QtBot) -> None:
    _checked(r, qtbot)
    r.app.window.show()  # hold it: the download finishes while a drag is on
    r.app.updater.download(r.app.updater.release)  # type: ignore[arg-type]
    qtbot.waitUntil(lambda: r.app._installer is not None, timeout=5000)


def test_a_drop_with_animations_off_is_never_cut_short(
    rig: Callable[..., Rig], qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review finding 1: the drop hides the wheel before the drop is submitted, and with motion
    off the hide is synchronous. Checked at once, the app looked idle and quit with the drop
    unsubmitted; the check now waits a turn of the event loop."""
    r = rig()
    _downloaded(r, qtbot)
    jobs = {"n": 0}
    monkeypatch.setattr(type(r.app.dispatcher), "active_jobs", property(lambda self: jobs["n"]))
    r.app.window.hide()  # the drop: hidden first …
    jobs["n"] = 1  # … then submitted, in the same turn
    qtbot.wait(150)
    assert r.launched == []
    assert r.quits == []


def test_no_install_during_a_heic_install_or_with_an_unread_alert(
    rig: Callable[..., Rig], qtbot: QtBot
) -> None:
    """Review finding 3: a quit would kill the HEIC download, or lose a "source changed" alert
    (it lives in memory only)."""
    r = rig()
    _downloaded(r, qtbot)
    r.app.tray.add_alert("photo.png changed while it was converted")
    r.app.window.hide()
    qtbot.wait(150)
    assert r.launched == []
    r.app.tray.clear_alerts()
    r.app._continue_update()  # what reading the alert calls
    qtbot.waitUntil(lambda: bool(r.launched), timeout=5000)


def test_an_installer_changed_on_disk_after_the_check_is_not_run(
    rig: Callable[..., Rig], qtbot: QtBot
) -> None:
    """Review finding 6: the verified file may wait a while; it is hashed again before it runs."""
    r = rig()
    _downloaded(r, qtbot)
    installer = r.app._installer
    assert installer is not None
    installer.path.write_bytes(b"MZ something else")
    r.app.window.hide()
    qtbot.waitUntil(
        lambda: (t := r.toast()) is not None and t.model.title == "Couldn't update Morphwheel",
        timeout=5000,
    )
    assert r.launched == []
    assert r.quits == []


def test_a_drag_during_the_quiet_moment_holds_the_install(
    rig: Callable[..., Rig], qtbot: QtBot
) -> None:
    r = rig()
    _downloaded(r, qtbot)
    r.app.window.hide()
    r.app.window.show()  # a new drag before the quiet moment is over
    qtbot.wait(150)
    assert r.launched == []
    r.app.window.hide()
    qtbot.waitUntil(lambda: bool(r.launched), timeout=5000)


def test_the_release_key_is_empty_or_a_p256_point() -> None:
    """Review finding 9: a malformed key would never verify; catch it here instead."""
    from morphwheel.app import updates as app_updates

    key = app_updates.UPDATE_PUBLIC_KEY
    assert key == "" or (len(key) == 128 and key == key.lower() and bytes.fromhex(key))
