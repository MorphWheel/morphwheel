"""Qt application bootstrap (phase-4 §4.6, §9 S2 and S3): logging, the startup checks, the wiring.

The composition root (R4): the only module that knows every layer. S2 assembled the dev wheel; S3
adds the engine: the plugin registry (S6) and the engine registry build the catalog, a pool
of Qt-free processes runs the conversions, the ``JobDispatcher`` turns a ``DropRequest`` into
tasks and a ``JobResult``, and the result becomes a toast and an undo record. S5 adds the tray,
settings, the single-instance guard and the toast buttons.

Rules:

- **The elevated check runs first** (phase-2 §3.7, phase-3 §6.4). Drag and drop from an
  unelevated Explorer into an elevated window is blocked by UIPI, so an elevated Morphwheel sees
  no drags. The user gets "Restart normally" (``platform.system.restart_unelevated``) or "Quit".
- **Nothing in this module makes Win32 calls that take coordinates before the ``QApplication``
  exists.** Qt switches the process to per-monitor DPI awareness at construction.
- **The pool is warmed in ``start`` and shut down in ``stop``**, before the ``QApplication`` goes
  away, so no pool thread emits into a dead object.
- **The drop handler stays light:** ``drop_received`` is a queued signal; ``submit`` does no I/O.
- **Garbage is collected on the main thread only** (RD-38, ``app.collector``): ``run`` turns
  automatic collection off before the ``Application`` and its threads exist, and ``start`` starts
  the collector's timer.
- Exit codes: 0 normal; ``EXIT_ELEVATED`` when the app refused to run elevated; ``EXIT_FAILED``
  for a failed maintenance command.

Usage::

    morphwheel [--any-source] [--debug]
    morphwheel --install-heic        # download the opt-in HEIC engine (A6) and exit
    morphwheel --worker-check        # start the workers, report their executable and Qt state,
                                     # and whether the wheel icons load (the frozen smoke test)
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
import threading
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Literal

from PySide6.QtCore import QObject, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QGuiApplication, QScreen
from PySide6.QtWidgets import QApplication

from morphwheel import __version__, i18n
from morphwheel.app import collector, selfcheck
from morphwheel.app.close_filter import CloseFilter
from morphwheel.app.controller import Controller
from morphwheel.app.updates import Updater
from morphwheel.core.catalog import Catalog, Engine, Target, TargetKind
from morphwheel.core.formats import FormatId
from morphwheel.core.jobs import DropRequest, JobResult
from morphwheel.core.versions import Release
from morphwheel.engine import engines
from morphwheel.engine.dispatcher import JobDispatcher
from morphwheel.engine.undo import UndoRegistry, UndoStatus
from morphwheel.engine.updates import UpdateError, VerifiedInstaller
from morphwheel.engine.worker_main import PreviewResult
from morphwheel.engine.worker_pool import (
    DEFAULT_SIZE,
    DEFAULT_TASK_TIMEOUT_S,
    WorkerPool,
    default_worker_executable,
)
from morphwheel.i18n import translate
from morphwheel.logs import install_crash_hooks, setup_logging
from morphwheel.platform import autostart, backdrop, office, shell, system
from morphwheel.platform.modifier_poller import ModifierPoller
from morphwheel.platform.raw_input import RawInputMonitor
from morphwheel.platform.single_instance import SingleInstance
from morphwheel.plugins.discovery import discover
from morphwheel.plugins.manifest import PDF_TOOLS_PLUGIN_ID
from morphwheel.plugins.registry import Registry, build_registry
from morphwheel.settings.model import AnimationsChoice, PluginPrefs, Settings
from morphwheel.settings.paths import AppPaths, app_paths
from morphwheel.settings.store import SettingsStore
from morphwheel.ui import symbols
from morphwheel.ui.combine_window import PREVIEW_SIDE, CombineWindow
from morphwheel.ui.dialogs import DetailsWindow, ElevatedChoice, HeicConsent, PluginTrustPrompt
from morphwheel.ui.dialogs import ask_elevated as ask_elevated_dialog
from morphwheel.ui.dialogs import explain_failed_restart as explain_failed_restart_dialog
from morphwheel.ui.help_window import HelpWindow
from morphwheel.ui.icon import app_icon
from morphwheel.ui.onboarding import ONBOARDING_DELAY_MS, ONBOARDING_KEY, onboarding_toast
from morphwheel.ui.settings_window import SettingsWindow
from morphwheel.ui.theme import Glass, apply_scheme_choice
from morphwheel.ui.toasts.manager import ToastManager
from morphwheel.ui.toasts.model import (
    WORKING_DELAY_MS,
    ActionKind,
    EngineFailure,
    ToastKind,
    combining_toast,
    heic_failed_toast,
    heic_installed_toast,
    heic_offer_toast,
    heic_removed_toast,
    heic_working_toast,
    paused_toast,
    toast_for,
    undo_toast,
    up_to_date_toast,
    update_available_toast,
    update_failed_toast,
    update_ready_toast,
    update_working_toast,
    working_toast,
)
from morphwheel.ui.tray import TrayIcon
from morphwheel.ui.wheel.glyphs import GlyphSet
from morphwheel.ui.wheel.window import WheelWindow

log = logging.getLogger("morphwheel.app")

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_ELEVATED = 3

REPOSITORY_URL = "https://github.com/MorphWheel/morphwheel"
HEIC_TOAST_KEY = "engine:heic"


RETIRE_JOIN_S = 1.0  # the thread has emitted ``done`` and is returning: microseconds in practice


UPDATE_TOAST_KEY = "update"
# The app's own update (RD-45): Setup shows its progress, asks nothing, waits for this process to
# quit (/update=1, ``morphwheel.iss``) and starts the new version.
INSTALLER_ARGS = ("/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/NOCANCEL", "/update=1")
INSTALL_QUIET_MS = 4000  # idle this long (no drag, no job) before quitting to install
PAUSED_KEY = "paused"  # the note a paused start shows (RD-57)
DETACHED_PROCESS = 0x00000008
CREATE_NEW_PROCESS_GROUP = 0x00000200
CREATE_BREAKAWAY_FROM_JOB = 0x01000000


def launch_installer(path: Path) -> bool:
    """Start the verified installer on its own, so it outlives this process: detached, in its
    own group, and out of a job object when the job allows (else in it: Explorer starts the app
    in none). ``False`` if Windows wouldn't start it."""
    import subprocess

    # Setup waits for this process itself to end, not only for its mutex (released early in
    # ``stop``), and starts this exe again if the install doesn't finish (``morphwheel.iss``).
    args = [str(path), *INSTALLER_ARGS, f"/waitpid={os.getpid()}"]
    if getattr(sys, "frozen", False):
        args.append(f"/oldexe={sys.executable}")
    flags = DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    for extra in (CREATE_BREAKAWAY_FROM_JOB, 0):
        try:
            subprocess.Popen(args, creationflags=flags | extra)
        except OSError as e:
            log.warning("update: the installer didn't start (flags %#x): %s", flags | extra, e)
            continue
        return True
    return False


class _EngineJob(QObject):
    """One HEIC install, run on a plain thread so the GUI never waits on the network (A6).

    The app keeps a reference until ``done`` has been handled: a job held only by its thread is
    freed when the thread ends, and a freed sender's queued signal never arrives. ``abandoned``
    is set at ``stop()``: the thread then finishes quietly, and never raises on a dead signal.

    Its thread holds the job too, and a QObject must die on its own thread (RD-38), so the app
    lets go through ``retire``: never while the thread still runs.
    """

    done = Signal(object)  # the engine folder (Path), or the exception

    def __init__(self, engines_dir: Path, fetch: engines.Fetch | None) -> None:
        super().__init__()
        self._engines_dir = engines_dir
        self._fetch = fetch
        self._thread: threading.Thread | None = None
        self.abandoned = False

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="mw-heic-install", daemon=True)
        self._thread.start()

    def retire(self, *, wait: bool) -> None:
        """The app is letting go of this job. After ``done`` the thread is only returning, so
        ``wait`` joins it (briefly): its reference is gone first and the app's is the last, on
        the main thread. A thread still running (an install abandoned at ``stop()``, or one that
        didn't end in time) leaves the job in ``_RETIRED_JOBS``, for the life of the process."""
        if self._thread is None:
            return
        if wait:
            self._thread.join(RETIRE_JOIN_S)
        if self._thread.is_alive():
            _RETIRED_JOBS.append(self)

    def _run(self) -> None:
        result: Path | engines.EngineInstallError
        try:
            result = engines.install_heic(self._engines_dir, fetch=self._fetch)
        except engines.EngineInstallError as e:  # reported in the toast, nothing installed
            result = e
        except Exception as e:  # not the engine's contract: still reported, never a lost thread
            result = engines.EngineInstallError(f"unexpected: {e}", kind="write")
        try:
            if not self.abandoned:
                self.done.emit(result)
        except RuntimeError:  # the sender was deleted first (interpreter exit)
            pass
        finally:
            # An error's traceback holds this frame, so a local still naming the error would
            # close a cycle (the error, its traceback, this frame, the error) holding this job.
            # Only the cyclic GC frees a cycle, on whatever thread collects, and a QObject must
            # die on its own thread (tests/qt/test_gc_policy.py).
            del result


_RETIRED_JOBS: list[_EngineJob] = []  # jobs whose thread outlived the app's reference (retire)


@dataclass(frozen=True)
class _JobView:
    """What the toasts need to know about a job; the dispatcher owns the rest. Noted at the drop,
    before ``submit`` (``count`` still 0), so ``job_started`` can find it (see ``_on_drop``)."""

    screen: QScreen | None = None
    label: str = ""
    name: str = ""  # the first file, for the single-file working toast
    count: int = 0
    combine: bool = False  # one result for all the files: no counter


class _Previews(QObject):
    """Carries a worker's picture from a pool thread to the GUI thread (a queued signal)."""

    ready = Signal(object)  # PreviewResult


def build_catalog(
    targets: Iterable[Target],
    missing: frozenset[FormatId],
    office_found: frozenset[Engine] = frozenset(Engine),
) -> Catalog:
    """The wheel's targets (the plugin registry's, S6), the engine registry's gaps (A6), and the
    Office applications that weren't found (S19): their slots are drawn disabled."""
    return Catalog.of(
        targets, missing_engines=missing, unavailable=frozenset(Engine) - office_found
    )


def parse_args(argv: Sequence[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="morphwheel", description="Morphwheel")
    parser.add_argument("--version", action="version", version=f"Morphwheel {__version__}")
    parser.add_argument(
        "--any-source", action="store_true", help="open the wheel for drags from any window"
    )
    parser.add_argument("--debug", action="store_true", help="verbose log, also on the console")
    parser.add_argument(
        "--motion",
        choices=("auto", "on", "off"),
        default="auto",
        help=(
            "animations: auto follows the Animations setting (Windows' switch by default, "
            "off over RDP); on and off override both"
        ),
    )
    parser.add_argument(
        "--install-heic",
        action="store_true",
        help="download the opt-in HEIC engine (pillow-heif, GPLv2) to the engines folder and exit",
    )
    parser.add_argument(
        "--worker-check",
        action="store_true",
        help="start the worker processes, report their executable and whether Qt loaded, and exit",
    )
    return parser.parse_args(list(argv))


def motion_switch(
    mode: str, choice: Callable[[], AnimationsChoice] = lambda: "system"
) -> Callable[[], bool]:
    """Whether to animate, asked at each show. The ``--motion`` flag wins (``on``/``off``, for
    tests); ``auto`` reads the Animations setting (RD-48), whose ``system`` follows Windows'
    animation switch (C7)."""
    if mode == "on":
        return lambda: True
    if mode == "off":
        return lambda: False

    def enabled() -> bool:
        wanted = choice()
        if wanted == "system":
            return system.animations_enabled()
        return wanted == "on"

    return enabled


class Application:
    """Everything the GUI process owns. Built once, in ``run``; tests build it without ``exec``."""

    def __init__(
        self,
        argv: Sequence[str],
        *,
        paths: AppPaths | None = None,
        is_elevated: Callable[[], bool] = system.is_elevated,
        restart: Callable[[], bool] = system.restart_unelevated,
        ask_elevated: Callable[[], ElevatedChoice] | None = None,
        explain_failed_restart: Callable[[], None] | None = None,
        pool_size: int = DEFAULT_SIZE,
        task_timeout_s: float = DEFAULT_TASK_TIMEOUT_S,
        engine_fetch: engines.Fetch | None = None,
        instance: SingleInstance | None = None,
        updater: Updater | None = None,
        installer_launcher: Callable[[Path], bool] = launch_installer,
    ) -> None:
        """``instance`` is the guard ``run`` acquired (``None``: no pipe, no release: tests and
        the maintenance modes). The Run key is read and written through ``platform.autostart``
        at call time, so the test fixtures can stand in for it."""
        self.args = parse_args(argv[1:])
        self.paths = paths or app_paths()
        level = logging.DEBUG if self.args.debug else logging.INFO
        self.log_file = setup_logging(self.paths.logs_dir, level=level, console=self.args.debug)
        install_crash_hooks()  # a windowed build has no stderr: tracebacks go to the log
        self._is_elevated = is_elevated
        self._restart = restart
        self._ask_elevated = ask_elevated or ask_elevated_dialog
        self._explain_failed_restart = explain_failed_restart or explain_failed_restart_dialog
        self._engine_fetch = engine_fetch  # tests inject a wheel; None is the real download
        self._instance = instance
        existing = QApplication.instance()
        self.qapp = existing if isinstance(existing, QApplication) else QApplication(list(argv))
        self.qapp.setApplicationName("Morphwheel")
        self.qapp.setApplicationVersion(__version__)
        self.qapp.setWindowIcon(app_icon())  # the settings window, the prompts, the taskbar (S7)
        self.qapp.setQuitOnLastWindowClosed(False)  # the wheel hides; the app lives in the tray

        # The settings file (phase-4 §4.6): read once here and pushed to its owners below, then
        # again on every change. The store logged any problems; the S5 settings window reports
        # them under a translated line, with the raw lines as details (D3a).
        self.settings_store = SettingsStore(self.paths.settings_file)
        settings = self.settings_store.load()
        # Start with Windows: the registry is the truth at start (the installer's checkbox,
        # the uninstaller, Task Manager), the setting after a change (RD-23).
        enabled = autostart.is_enabled()
        if enabled is not None and enabled != settings.start_with_windows:  # None: from source
            settings = self.settings_store.update(start_with_windows=enabled)

        # The plugins (S6): the folder is scanned here and on the user's ask, the settings
        # say which are enabled and in which order; then the catalog: what the wheel offers
        # (phase-3 §2.2) and which engine is missing (A6).
        self._discovery = discover(self.paths.plugins_dir)
        self.registry: Registry = build_registry(self._discovery, settings.plugins)
        self.missing_engines = engines.missing_engines(self.paths.engines_dir)
        # Word, Excel and PowerPoint, read from the registry once (S19): nothing is started.
        self.office_found = office.find_office()
        self.catalog = build_catalog(self.registry.targets, self.missing_engines, self.office_found)

        # The engine: Qt-free workers, the dispatcher on top, undo and toasts around it.
        self.pool = WorkerPool(
            size=pool_size,
            task_timeout_s=task_timeout_s,
            plugins=self.registry.specs,
            engines_dir=self.paths.engines_dir,
            log_level=level,
            executable=default_worker_executable(),
        )
        fallback = self.paths.fallback_output_dir
        self.dispatcher = JobDispatcher(self.pool, self.catalog, fallback_dir=fallback)
        self.undo = UndoRegistry(shell.recycle)
        self._pending = _JobView()  # the last drop
        self._jobs: dict[str, _JobView] = {}
        self._details: DetailsWindow | None = None  # built on first use
        self.combine_window: CombineWindow | None = None  # built on first use
        self._combine_drop: tuple[DropRequest, QScreen | None] | None = None  # to show
        self._combine_shown: tuple[DropRequest, QScreen | None] | None = None  # in the window
        self._previews = _Previews()
        self._previews.ready.connect(self._on_preview, Qt.ConnectionType.QueuedConnection)
        self._engine_job: _EngineJob | None = None  # the one install that may run at a time
        self._heic_offered = False  # the offer toast, once per run (A6)
        self.settings_window: SettingsWindow | None = None  # built on first use
        self.collector = collector.MainThreadCollector()  # RD-38: the main thread collects

        motion = motion_switch(self.args.motion, self._animations_choice)
        self._motion = motion  # the settings window, built later, animates by it too
        # RD-52: Mica and Acrylic where Windows draws them (ui imports no Win32, P2).
        self._glass = Glass(backdrop.supported, backdrop.apply, backdrop.set_dark, backdrop.clear)
        # The language (D3, D3a): the catalog and the layout direction, before any widget or
        # toast text exists. Read at start only: there is no picker in v0.1.
        self._language = i18n.install(self.qapp, settings.language)
        self.window = WheelWindow(
            self.catalog, motion_enabled=motion, high_contrast=system.high_contrast
        )
        self.controller = Controller(
            RawInputMonitor(), ModifierPoller(), self.window, any_source=self.args.any_source
        )
        self.controller.drop_received.connect(self._on_drop)
        # The toasts (U6) wait while the wheel is up: it must be the only window then (C1).
        self.toasts = ToastManager(
            motion_enabled=motion,
            high_contrast=system.high_contrast,
            hold=self.window.isVisible,
            glass=self._glass,
        )
        self.window.hidden.connect(self.toasts.release)
        self.toasts.undo_clicked.connect(self._on_undo)
        self.toasts.show_in_folder_clicked.connect(self._on_show_in_folder)
        self.toasts.details_clicked.connect(self._on_details)
        self.toasts.settings_clicked.connect(self.show_settings)
        self.toasts.closed.connect(self._on_toast_closed)
        self.toasts.install_heic_clicked.connect(self._ask_install_heic)
        self.toasts.help_clicked.connect(self.show_help)
        self.toasts.resume_clicked.connect(self._on_resume)
        self.help_window: HelpWindow | None = None
        self._last: tuple[str, Path] | None = None  # the last job with outputs: id, first file
        if self._instance is not None:
            self._instance.settings_requested.connect(self.show_settings)
        self.window.engine_missing.connect(self._offer_heic)
        self.window.close_requested.connect(self._on_close_requested)  # RD-47
        # The same request when it reaches Settings, Combine or Help instead: Windows sends it
        # only to the visible windows when there are any.
        self.close_filter = CloseFilter()
        self.close_filter.requested.connect(self._on_close_requested)
        self.consent = HeicConsent()
        self.consent.confirmed.connect(self._install_heic)
        self.trust = PluginTrustPrompt()  # phase-3 §6.5: before a plugin is enabled
        self.trust.confirmed.connect(self._enable_plugin)
        # The tray (phase-3 §6.1): built before the settings reach their owners below.
        self.tray = TrayIcon(motion_enabled=motion, light_taskbar=system.light_taskbar)
        self.tray.pause_toggled.connect(self._on_pause_toggled)
        self.tray.settings_requested.connect(self.show_settings)
        self.tray.about_requested.connect(self._on_about_requested)
        self.tray.help_requested.connect(self.show_help)
        self.tray.undo_last_requested.connect(self._on_undo_last)
        self.tray.show_last_requested.connect(self._on_show_last)
        self.tray.quit_requested.connect(self.qapp.quit)
        self.tray.alert_clicked.connect(self._on_details)
        # Updates (RD-43, RD-45): a daily check, the toast and the tray item, one click to update.
        self.updater = updater or Updater(self.paths.data_dir / "updates")
        self.updater.available.connect(self._on_update_available)
        self.updater.up_to_date.connect(self._on_up_to_date)
        self.updater.check_failed.connect(self._on_update_check_failed)
        self.updater.downloaded.connect(self._on_update_downloaded)
        self.updater.download_failed.connect(self._on_update_failed)
        self._launch_installer = installer_launcher
        self._manual_check = False  # the last check was the user's: say what it found
        self._update_wanted = False  # Update was clicked mid-drag or mid-job: start it after
        self._installer: VerifiedInstaller | None = None  # verified, waiting for quiet
        self._install_timer = QTimer(self.qapp)  # the quiet moment before quitting to install
        self._install_timer.setSingleShot(True)
        self._install_timer.setInterval(INSTALL_QUIET_MS)
        self._install_timer.timeout.connect(self._install_when_idle)
        self.toasts.update_clicked.connect(self.start_update)
        self.toasts.release_notes_clicked.connect(self._open_release_notes)
        self.toasts.skip_version_clicked.connect(self._skip_version)
        self.tray.update_requested.connect(self.start_update)
        # Deferred: a drop hides the wheel before the drop is submitted (the controller), and
        # with animations off the hide is synchronous, so the job isn't counted yet here.
        self.window.hidden.connect(self._continue_update_later)
        self.window.hidden.connect(self._open_combine_later)
        self.settings_store.changed.connect(self._apply_settings)
        self._apply_settings(settings, at_start=True)
        self.dispatcher.job_started.connect(self._on_job_started)
        self.dispatcher.job_progress.connect(self._on_job_progress)
        self.dispatcher.job_finished.connect(self._on_job_finished)
        log.info(
            "Morphwheel %s starting (log: %s; fallback output: %s; missing engines: %s)",
            __version__,
            self.log_file,
            fallback,
            ", ".join(sorted(f.value for f in self.missing_engines)) or "none",
        )
        log.info("Office found: %s", ", ".join(sorted(self.office_found)) or "none")

    # ----------------------------------------------------------------- lifecycle
    def startup_checks(self) -> int | None:
        """Return an exit code to stop with, or ``None`` to carry on."""
        if not self._is_elevated():
            return None
        log.warning("running elevated: drags from Explorer can't reach this process")
        if self._ask_elevated() == "restart":
            if self._instance is not None:
                self._instance.release()  # the normal instance must be able to take the name
            if self._restart():
                log.info("restarted without elevation; quitting this instance")
                return EXIT_OK
            self._explain_failed_restart()  # phase-3 §6.4: only Quit remains, with an explanation
        return EXIT_ELEVATED

    def start(self) -> None:
        self.collector.start()  # before the pool's threads: none of them may collect
        self.pool.start()  # warm the workers while the user is still reaching for a file
        self.controller.start()
        self.tray.show()
        self.qapp.installNativeEventFilter(self.close_filter)
        self.updater.start()  # the first daily check, a little after the start
        if self._instance is not None:
            self._instance.listen()  # later starts knock here to open the settings
        self._schedule_onboarding()
        self._schedule_paused_note()

    def stop(self) -> None:
        self.qapp.removeNativeEventFilter(self.close_filter)
        self.updater.stop()  # a check in flight finishes quietly
        self._install_timer.stop()
        if self._instance is not None:
            self._instance.release()
        if self._engine_job is not None:
            self._engine_job.abandoned = True  # a download in flight finishes quietly
            self._engine_job.retire(wait=False)  # never waits on the network at quit
            self._engine_job = None
        if self.settings_window is not None:
            self.settings_window.hide()  # flushes a pending slider save
        if self.help_window is not None:
            self.help_window.hide()
        self._combine_drop = None
        self._update_wanted = False  # the cancel below must not start a download now
        if self.combine_window is not None:
            self.combine_window.cancel()  # nothing was made, and nothing will be
            # Let go now, while Qt is alive: a window still held when Python finalizes is
            # destroyed by Qt too late, and the process crashes at exit.
            self.combine_window = None
        self.tray.hide()
        self.controller.stop()
        self.toasts.dismiss_all()
        self.pool.shutdown()
        self._language.remove(self.qapp)  # the tests' application outlives this one
        self.collector.stop()  # a last collection, on this thread; automatic collection stays off

    def exec(self) -> int:
        code = self.startup_checks()
        if code is not None:
            return code
        self.start()
        try:
            return int(self.qapp.exec())
        finally:
            self.stop()
            log.info("Morphwheel stopped")

    # ----------------------------------------------------------------- settings
    def _animations_choice(self) -> AnimationsChoice:
        return self.settings_store.settings.animations  # RD-48, read at each show

    def _apply_settings(self, settings: Settings, *, at_start: bool = False) -> None:
        """Push the whole value to its owners, at start and after every change. Each owner is
        idempotent, so nothing is diffed here: the one place a new field has to be wired."""
        apply_scheme_choice(settings.theme)  # RD-48: every surface follows the signal
        self.controller.set_trigger_key(settings.trigger_key)  # D8: at the next sample
        self.dispatcher.set_options(settings.converter_options())
        self._set_plugin_prefs(settings.plugins)
        if settings.paused:
            self.controller.pause()
        else:
            self.controller.resume()
        self.window.apply_size(settings.wheel_size)  # U4: waits for the hide if the wheel shows
        self.tray.set_paused(settings.paused)
        if not settings.paused:
            self.toasts.dismiss(PAUSED_KEY)  # the note, if it is still up, has been answered
        self.tray.set_trigger_key(settings.trigger_key)
        self.updater.enabled = settings.updates.check
        self.updater.skipped = settings.updates.skipped
        # At start the registry was adopted, so only an "on" needs a write (the path is
        # refreshed); an "off" at start would turn Task Manager's Disable into a delete.
        write = settings.start_with_windows or not at_start
        if write and not autostart.sync(settings.start_with_windows):
            log.warning("start with Windows: the Run value couldn't be changed; it stays")

    # ----------------------------------------------------------------- plugins (S6)
    def _set_plugin_prefs(self, prefs: PluginPrefs) -> None:
        """A change of ``enabled`` or ``order`` rebuilds the registry from the last scan; the
        same value is a no-op."""
        if prefs != self.registry.prefs:
            self._rebuild_plugins(build_registry(self._discovery, prefs))

    def rescan_plugins(self) -> None:
        """Read the plugins folder again, on the user's explicit ask (the Plugins page's
        button): a plugin added, removed or replaced reaches the wheel and the workers without
        a restart. Every call replaces the workers, so it is never called on a page show."""
        self._discovery = discover(self.paths.plugins_dir)
        registry = build_registry(self._discovery, self.registry.prefs)
        self._rebuild_plugins(registry, replace_workers=True)

    def _rebuild_plugins(self, registry: Registry, *, replace_workers: bool = False) -> None:
        # The workers first, the catalog second: a drop on a new target can't reach a worker
        # that doesn't know its plugin. A worker respawns before its next task.
        self.registry = registry
        self.pool.reconfigure(registry.specs, force=replace_workers)
        self._refresh_catalog()
        self._push_plugins()

    def _push_plugins(self) -> None:
        if self.settings_window is not None:
            self.settings_window.set_plugins(self.registry, self._discovery.user_dir_error)
        pending = self.trust.plugin_id
        if pending is not None:
            entry = self.registry.entry(pending)
            if entry is None or entry.enabled:
                self.trust.dismiss()  # gone, or enabled meanwhile: nothing left to ask

    def _ask_enable_plugin(self, plugin_id: str) -> None:
        """The trust prompt (phase-3 §6.5) before a plugin's code may run. Never mid-drag."""
        if self.window.isVisible():
            log.info("trust prompt not shown: a drag is in progress")
            return
        entry = self.registry.entry(plugin_id)
        if entry is None or entry.enabled:
            log.info("trust prompt not shown: %r is not a disabled plugin", plugin_id)
            return
        plugin = entry.manifest.plugin
        self.trust.ask(plugin_id, plugin.name, plugin.version, entry.manifest.directory)

    def _enable_plugin(self, plugin_id: str) -> None:
        """The user said Enable: the id joins the trust record; the store tells everyone."""
        entry = self.registry.entry(plugin_id)
        if entry is None or entry.enabled:
            log.info("plugin %r not enabled: gone or already enabled", plugin_id)
            return
        prefs = self.settings_store.settings.plugins
        self.settings_store.update(plugins=replace(prefs, enabled=(*prefs.enabled, plugin_id)))
        log.info("plugin enabled: %s", plugin_id)

    def _open_plugins_folder(self) -> None:
        """Morphwheel's own folder under the profile (§5): created on the way if need be."""
        folder = self.paths.plugins_dir
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            log.warning("couldn't create the plugins folder %s: %s", folder, e.strerror or e)
        if not shell.open_folder(folder):
            log.warning("couldn't open the plugins folder %s", folder)

    # ----------------------------------------------------------------- the conversion flow
    def _on_drop(self, request: DropRequest) -> None:
        # Noted before submit: a job whose files are all skipped finishes inside submit, and
        # job_started (emitted first) must already find the screen and the label.
        screen = QGuiApplication.screenAt(self.window.pos()) or QGuiApplication.primaryScreen()
        target = self.catalog.target(request.target_id)
        if target is not None and target.kind is TargetKind.COMBINE:
            # DC-9: nothing is made until the order is confirmed, in a window that opens
            # once the wheel is gone (C1: no window appears while a drag may be alive).
            self._combine_drop = (request, screen)
            self._open_combine_later()
            self._finish_onboarding()
            return
        name = request.files[0].path.name if request.files else ""
        self._pending = _JobView(screen, target.label if target else "", name)
        self.dispatcher.submit(request)
        self._finish_onboarding()  # after submit: the first drop is the acknowledgement (RD-20)

    # ----------------------------------------------------------------- Combine (DC-9, RD-70)
    def _open_combine_later(self) -> None:
        if self._combine_drop is not None:
            QTimer.singleShot(0, self._open_combine)

    def _open_combine(self) -> None:
        """Show the dropped files for ordering. Waits for the wheel: its ``hidden`` signal
        calls this again."""
        if self._combine_drop is None or self.window.isVisible():
            return
        self._combine_shown, self._combine_drop = self._combine_drop, None
        if self.combine_window is None:
            self.combine_window = CombineWindow()
            self.combine_window.preview_wanted.connect(self._on_preview_wanted)
            self.combine_window.confirmed.connect(self._on_combine_confirmed)
            self.combine_window.cancelled.connect(self._on_combine_cancelled)
        request = self._combine_shown[0]
        self.pool.cancel_previews()  # of an earlier set that this one replaces
        self.combine_window.set_files([f.path for f in request.files])
        self.combine_window.open_and_raise()

    def _on_preview_wanted(self, path: Path) -> None:
        self.pool.preview(PDF_TOOLS_PLUGIN_ID, path, PREVIEW_SIDE, self._previews.ready.emit)

    def _on_preview(self, result: PreviewResult) -> None:
        if self.combine_window is not None:
            self.combine_window.set_preview(result.path, result.png, result.pages)

    def _on_combine_confirmed(self, order: tuple[Path, ...]) -> None:
        shown, self._combine_shown = self._combine_shown, None
        self.pool.cancel_previews()  # the job must not wait behind its own pictures
        if shown is None:
            return
        request, screen = shown
        by_path = {f.path: f for f in request.files}
        files = tuple(by_path[p] for p in order if p in by_path)
        target = self.catalog.target(request.target_id)
        label = target.label if target else ""
        name = files[0].path.name if files else ""
        self._pending = _JobView(screen, label, name, combine=True)
        self.dispatcher.submit(replace(request, files=files))

    def _on_combine_cancelled(self) -> None:
        self._combine_shown = None
        self.pool.cancel_previews()
        log.info("combine cancelled: nothing was made")
        self._continue_update()  # an update may have been waiting for the answer

    def _on_job_started(self, job_id: str, count: int) -> None:
        job = self._jobs[job_id] = replace(self._pending, count=count)
        self.tray.set_working(0, count)
        if job.combine:
            self.toasts.show(combining_toast(count), screen=job.screen, key=job_id)
        elif count > 1:
            self._show_working(job_id, 0)
        else:  # one file: "working" only when it takes longer than a moment (phase-3 §3)
            model = working_toast(1, job.label, name=job.name)
            self.toasts.show_later(model, WORKING_DELAY_MS, screen=job.screen, key=job_id)

    def _on_job_progress(self, job_id: str, done: int, total: int) -> None:
        self.tray.set_working(done, total)
        job = self._jobs.get(job_id)
        if total > 1 and job is not None and not job.combine and done < total:
            self._show_working(job_id, done)

    def _show_working(self, job_id: str, done: int) -> None:
        job = self._jobs[job_id]
        self.toasts.show(working_toast(job.count, job.label, done), screen=job.screen, key=job_id)

    def _on_job_finished(self, result: JobResult) -> None:
        job = self._jobs.pop(result.job_id, None)
        self.undo.record(result.job_id, result.outputs)
        if result.outputs:  # RD-57: the tray's two items speak of this job from now on
            self._last = (result.job_id, result.outputs[0].path)
            self.tray.set_last_result(undo=True, show=True)
        model = toast_for(result)
        self.toasts.show(model, screen=job.screen if job else None, key=result.job_id)
        if self.dispatcher.active_jobs == 0:  # the dispatcher drops the job before it emits
            self.tray.clear_working()
        if model.kind is ToastKind.CRITICAL:  # the alert outlives the toast (RD-18): same text
            details = next(a for a in model.actions if a.kind is ActionKind.DETAILS)
            self.tray.add_alert(str(details.payload))
        self._continue_update()  # an update waiting for this job

    # ----------------------------------------------------------------- the tray menu
    def _on_pause_toggled(self, paused: bool) -> None:
        self.settings_store.update(paused=paused)  # the store answers through _apply_settings

    def show_settings(self, page: str | None = None) -> None:
        """One window, built on first use, back on the page it was left on unless ``page`` says
        otherwise (the onboarding bubble, S5 file 5). Never while the wheel is up (C1): activating
        another window would end Explorer's drag."""
        if self.window.isVisible():
            log.info("settings window not opened: a drag is in progress")
            return
        self._finish_onboarding()  # the user found the settings: the bubble has done its job
        if self.settings_window is None:
            self.settings_window = SettingsWindow(
                self.settings_store,
                version=__version__,
                repository_url=REPOSITORY_URL,
                motion_enabled=self._motion,
                glass=self._glass,
            )
            self.settings_window.heic_install_requested.connect(self._ask_install_heic)
            self.settings_window.heic_remove_requested.connect(self._remove_heic)
            self.settings_window.set_heic_state(self._heic_state())
            self.settings_window.set_office(self.office_found)
            self.settings_window.plugin_enable_requested.connect(self._ask_enable_plugin)
            self.settings_window.plugins_folder_requested.connect(self._open_plugins_folder)
            self.settings_window.rescan_requested.connect(self.rescan_plugins)
            self.settings_window.check_updates_requested.connect(self.check_for_updates)
            self.settings_window.help_requested.connect(self.show_help)
            self.settings_window.log_folder_requested.connect(self._on_log_folder_requested)
            self.settings_window.update_requested.connect(self.start_update)
            self.settings_window.set_update_available(self.updater.release is not None)
            if self.updater.release is not None:
                self._update_status(self._available_text(self.updater.release))
            self._push_plugins()
        if page is not None:
            self.settings_window.select_page(page)
        self.settings_window.open_and_raise()

    def _on_about_requested(self) -> None:
        self.show_settings("about")

    def _on_resume(self) -> None:
        self._on_pause_toggled(False)

    def show_help(self) -> None:
        """The "How to use" window (RD-57): one window, built on first use. Never while the wheel
        is up (C1), for the reason ``show_settings`` gives."""
        if self.window.isVisible():
            log.info("help window not opened: a drag is in progress")
            return
        if self.help_window is None:
            self.help_window = HelpWindow(self.settings_store.settings.trigger_key)
        self.help_window.open_and_raise()

    def _on_undo_last(self) -> None:
        if self._last is not None:
            self._on_undo(self._last[0])

    def _on_show_last(self) -> None:
        if self._last is not None:
            self._on_show_in_folder(self._last[1])

    def _on_log_folder_requested(self) -> None:
        if not shell.open_folder(self.paths.logs_dir):
            log.warning("couldn't open the log folder %s", self.paths.logs_dir)

    # ----------------------------------------------------------------- closing (RD-47)
    def _on_close_requested(self) -> None:
        """Windows asked the app to close (``taskkill``, *End task*, an installer): quit through
        the same path as the tray's *Quit*, so ``stop`` saves, ends the workers and lets go of
        the mutex."""
        log.info("Windows asked Morphwheel to close; quitting")
        self.qapp.quit()

    # ----------------------------------------------------------------- updates (RD-43, RD-45)
    @property
    def _idle(self) -> bool:
        """Nothing a quit would cut short or hide: no drag, no conversion, no HEIC install, and
        no unread alert (a source that changed: the alert lives in memory only)."""
        return (
            not self.window.isVisible()
            and self.dispatcher.active_jobs == 0
            and self._combine_drop is None
            and self._combine_shown is None  # the Combine window waits for an answer
            and self._engine_job is None
            and not self.tray.alerts
        )

    def check_for_updates(self) -> None:
        """Settings' *Check for updates*: now, whether or not the daily check is on."""
        if self.updater.check(manual=True):
            self._manual_check = True
            self._update_status(translate("Updates", "Checking…"), busy=True)
        elif not self.updater.busy:
            self._update_status(
                translate("Updates", "This copy of Morphwheel can't update itself.")
            )

    def _update_status(self, text: str, *, busy: bool = False) -> None:
        """About's line and its buttons: Update now shows while a release waits and nothing
        is being checked or downloaded."""
        if self.settings_window is not None:
            self.settings_window.set_update_status(text, busy=busy)
            waiting = self.updater.release is not None and not busy
            self.settings_window.set_update_available(waiting)

    @staticmethod
    def _available_text(release: Release) -> str:
        return translate("Updates", "Version %1 is available.").replace("%1", str(release.version))

    def _on_update_available(self, release: Release) -> None:
        self._manual_check = False
        version = str(release.version)
        self.tray.set_update(version)
        self._update_status(self._available_text(release))
        self.toasts.show(update_available_toast(version, release.page_url), key=UPDATE_TOAST_KEY)

    def _on_up_to_date(self) -> None:
        self._update_status(translate("Updates", "You have the latest version."))
        if self._manual_check:
            self.toasts.show(up_to_date_toast(__version__), key=UPDATE_TOAST_KEY)
        self._manual_check = False

    def _on_update_check_failed(self, error: UpdateError) -> None:
        self._update_status(translate("Updates", "Couldn't check for updates."))
        if self._manual_check:
            self.toasts.show(update_failed_toast(error.kind), key=UPDATE_TOAST_KEY)
        self._manual_check = False

    def start_update(self) -> None:
        """The toast's or the tray's *Update*: download, verify, install. Never mid-drag or
        mid-job (a quit then would cut a conversion short): it waits for both to end."""
        release = self.updater.release
        if release is None or self.updater.busy or self._installer is not None:
            return
        if not self._idle:
            self._update_wanted = True
            log.info("update: waiting for the drag or the conversion to end")
            return
        self._update_wanted = False
        if self.updater.download(release):
            self._update_status(translate("Updates", "Downloading…"), busy=True)
            self.toasts.show(update_working_toast(str(release.version)), key=UPDATE_TOAST_KEY)

    def _continue_update_later(self) -> None:
        QTimer.singleShot(0, self._continue_update)

    def _continue_update(self) -> None:
        """After a drag, a job, the HEIC install or an alert: the step that was waiting."""
        if self._update_wanted and self._idle:
            self.start_update()
        elif self._installer is not None and self._idle and not self._install_timer.isActive():
            self._install_timer.start()  # a quiet moment first: the last toast can be read

    def _on_update_downloaded(self, installer: VerifiedInstaller) -> None:
        self._installer = installer
        version = installer.path.name.removeprefix("morphwheel-").removesuffix("-setup.exe")
        self.toasts.show(update_ready_toast(version), key=UPDATE_TOAST_KEY)
        self._continue_update()

    def _install_when_idle(self) -> None:
        """The quiet moment is over: install now, unless something started meanwhile (then the
        next drag's or job's end comes back here)."""
        installer = self._installer
        if installer is None or not self._idle:
            return
        self._installer = None
        if not installer.still_intact():  # it waited in a folder the user owns: hash it again
            self._on_update_failed(UpdateError("the installer changed on disk", kind="integrity"))
            return
        if not self._launch_installer(installer.path):
            self._on_update_failed(UpdateError("the installer didn't start", kind="write"))
            return
        log.info("update: %s started; quitting so it can replace this version", installer.path)
        self.toasts.dismiss(UPDATE_TOAST_KEY)
        self.qapp.quit()  # exec returns and stop() runs; Setup waits for this process to end

    def _on_update_failed(self, error: UpdateError) -> None:
        log.warning("update failed (%s): %s", error.kind, error)
        self._update_status(translate("Updates", "The update didn't install."))
        self.toasts.show(update_failed_toast(error.kind), key=UPDATE_TOAST_KEY)

    def _open_release_notes(self, url: str) -> None:
        if url.startswith(REPOSITORY_URL.rstrip("/") + "/releases/"):  # ours only (core.versions)
            QDesktopServices.openUrl(QUrl(url))

    def _skip_version(self, version: str) -> None:
        settings = self.settings_store.settings
        self.settings_store.update(updates=replace(settings.updates, skipped=version))
        self.tray.set_update(None)
        self._update_status(translate("Updates", "Version %1 is skipped.").replace("%1", version))

    # ----------------------------------------------------------------- the first run
    def _schedule_onboarding(self) -> None:
        """The bubble (phase-3 §6.3), a moment after the start, until it is acknowledged once.
        An unreadable settings file isn't a first run: its flag is unknown."""
        settings = self.settings_store.settings
        if settings.onboarding_done or self.settings_store.unread:
            return
        self.toasts.show_later(
            onboarding_toast(settings.trigger_key), ONBOARDING_DELAY_MS, key=ONBOARDING_KEY
        )

    def _schedule_paused_note(self) -> None:
        """A start that finds the pause on says so (RD-57; audit F3): Pause survives a restart,
        and a wheel that never opens says nothing by itself."""
        if self.settings_store.settings.paused:
            self.toasts.show_later(paused_toast(), ONBOARDING_DELAY_MS, key=PAUSED_KEY)

    def _on_toast_closed(self, key: str) -> None:
        if key == ONBOARDING_KEY:  # Got it, How to use or ✕
            self._finish_onboarding()

    def _finish_onboarding(self) -> None:
        """Take the bubble away, wherever it is, and remember it (once: later calls return)."""
        if self.settings_store.settings.onboarding_done:
            return
        self.settings_store.update(onboarding_done=True)  # first: ``closed`` re-enters here
        self.toasts.dismiss(ONBOARDING_KEY)

    # ----------------------------------------------------------------- the HEIC engine (A6)
    def _heic_state(self) -> Literal["missing", "installing", "installed"]:
        if self._engine_job is not None:
            return "installing"
        return "missing" if FormatId.HEIC in self.missing_engines else "installed"

    def _offer_heic(self) -> None:
        """A drag the engine would have served: offer the download, once per run."""
        if self._heic_offered or FormatId.HEIC not in self.missing_engines:
            return
        self._heic_offered = True
        self.toasts.show(heic_offer_toast(engines.HEIC_WHEEL.size), key=HEIC_TOAST_KEY)

    def _ask_install_heic(self) -> None:
        """Consent first (A6): the file, the size, the source, the licence. Never mid-drag."""
        if self.window.isVisible():
            log.info("HEIC consent not shown: a drag is in progress")
            return
        if self._engine_job is not None:
            log.info("HEIC install already running")
            return
        if FormatId.HEIC not in self.missing_engines:
            log.info("HEIC engine already installed")  # a stale offer toast's button
            return
        self.consent.ask(engines.HEIC_WHEEL.name, engines.HEIC_WHEEL.size)

    def _install_heic(self) -> None:
        if self._engine_job is not None:
            return
        job = _EngineJob(self.paths.engines_dir, self._engine_fetch)
        job.done.connect(self._on_heic_done, Qt.ConnectionType.QueuedConnection)
        self._engine_job = job  # held here, or the result could be lost with the thread
        self._push_heic_state()
        self.toasts.show_later(heic_working_toast(), WORKING_DELAY_MS, key=HEIC_TOAST_KEY)
        job.start()

    def _on_heic_done(self, result: object) -> None:
        job, self._engine_job = self._engine_job, None
        if job is not None:
            job.retire(wait=True)
        del job  # the last reference, here on the main thread (RD-38)
        self._continue_update()  # an update waiting for this install
        if isinstance(result, Path):
            self._refresh_catalog()
            self.toasts.show(heic_installed_toast(), key=HEIC_TOAST_KEY)
            return
        assert isinstance(result, engines.EngineInstallError)  # the job's contract
        failure = EngineFailure(result.kind)
        log.error("HEIC install failed (%s): %s", failure.value, result)
        self._push_heic_state()
        self.toasts.show(heic_failed_toast(failure, str(result)), key=HEIC_TOAST_KEY)

    def _remove_heic(self) -> None:
        gone = engines.remove_heic(self.paths.engines_dir)
        if not gone:
            log.warning("HEIC engine: files still in use remain until the next start")
        self._refresh_catalog()
        self.toasts.show(heic_removed_toast(leftover=not gone), key=HEIC_TOAST_KEY)

    def _refresh_catalog(self) -> None:
        """An engine or a plugin came or went: the wheel plans with the new catalog from its
        next plan on, the dispatcher resolves new drops against it (a job in flight keeps its
        target), and the workers find an engine that appeared after start-up by themselves."""
        self.missing_engines = engines.missing_engines(self.paths.engines_dir)
        self.catalog = build_catalog(self.registry.targets, self.missing_engines, self.office_found)
        self.window.set_catalog(self.catalog)
        self.dispatcher.set_catalog(self.catalog)
        self._push_heic_state()
        log.info(
            "catalog refreshed: %d plugin target(s) in the arc, missing engines %s",
            len(self.registry.arc_targets),
            sorted(self.missing_engines) or "none",
        )

    def _push_heic_state(self) -> None:
        if self.settings_window is not None:
            self.settings_window.set_heic_state(self._heic_state())

    # ----------------------------------------------------------------- the toast buttons
    def _on_undo(self, job_id: str) -> None:
        outcome = self.undo.undo(job_id)  # D5: only what this job created, only if unchanged
        self.toasts.show(undo_toast(outcome), key=job_id)  # lands on the replaced toast's screen
        if self._last is not None and self._last[0] == job_id:  # an undo is one shot
            kept = (UndoStatus.CHANGED, UndoStatus.REFUSED)  # still on disk, not undone
            left = next((i.path for i in outcome.items if i.status in kept), None)
            self._last = (job_id, left) if left is not None else None
            self.tray.set_last_result(undo=False, show=self._last is not None)

    def _on_show_in_folder(self, path: object) -> None:
        if isinstance(path, Path) and not shell.reveal_in_explorer(path):
            log.warning("couldn't show %s in Explorer", path)

    def _on_details(self, text: str) -> None:
        """The failure list behind a toast's Details, or a tray alert: one window, reused."""
        if self._details is None:
            self._details = DetailsWindow()
        self._details.show_text(text)
        self._continue_update()  # a tray alert read and cleared: an update may go on

    # ----------------------------------------------------------------- maintenance commands
    def worker_check(
        self, glyphs: GlyphSet | None = None, symbols_dir: Path = symbols.SYMBOLS_DIR
    ) -> int:
        """A5a: start the pool, report each worker, exit non-zero if any loaded Qt. The frozen
        build's smoke test, so it also loads the wheel's icons and the windows' icons, which need
        Qt's SVG plugin and the bundled files, and fails if one doesn't load (RD-36, RD-44).
        It runs the bundled PDF tools once in those workers too (S17): they need a library file
        that only a complete build carries. And the Office converter (S19): comtypes is loaded
        on its first task only, so only a task proves the build has it."""
        self.pool.start()
        try:
            infos = self.pool.wait_ready()
            pdf_problem = selfcheck.check_pdf_tools(self.pool)
            office_problem, office_note = selfcheck.check_office(self.pool)
        finally:
            self.pool.shutdown()
        ok = len(infos) == self.pool.size and not any(i.qt_loaded for i in infos)
        for info in infos:
            line = (
                f"worker {info.index}: pid {info.pid}, {info.executable}, "
                f"qt_loaded={info.qt_loaded}"
            )
            log.info(line)
            print(line)
        broken = (glyphs if glyphs is not None else GlyphSet()).failures()
        icons = "OK" if not broken else "FAILED (" + ", ".join(broken) + ")"
        log.info("wheel icons: %s", icons)
        print(f"wheel icons: {icons}")
        missing = symbols.failures(symbols_dir)
        window_icons = "OK" if not missing else "FAILED (" + ", ".join(missing) + ")"
        log.info("window icons: %s", window_icons)
        print(f"window icons: {window_icons}")
        pdf_tools = "OK" if pdf_problem is None else f"FAILED ({pdf_problem})"
        log.info("pdf tools: %s", pdf_tools)
        print(f"pdf tools: {pdf_tools}")
        office = f"OK ({office_note})" if office_problem is None else f"FAILED ({office_problem})"
        log.info("office: %s", office)
        print(f"office: {office}")
        verdict = "OK" if ok else f"FAILED ({len(infos)} of {self.pool.size} ready)"
        if ok and broken:
            verdict = "FAILED (wheel icons)"
        elif ok and missing:
            verdict = "FAILED (window icons)"
        elif ok and pdf_problem is not None:
            verdict = "FAILED (pdf tools)"
        elif ok and office_problem is not None:
            verdict = "FAILED (office)"
        print(f"worker check: {verdict}")
        passed = (
            ok and not broken and not missing and pdf_problem is None and office_problem is None
        )
        return EXIT_OK if passed else EXIT_FAILED


def install_heic(paths: AppPaths) -> int:
    """``--install-heic``: the opt-in download (A6), from the console, with the result printed."""
    try:
        folder = engines.install_heic(paths.engines_dir)
    except engines.EngineInstallError as e:
        print(f"HEIC engine: {e}")
        return EXIT_FAILED
    print(f"HEIC engine installed in {folder}")
    return EXIT_OK


def run(argv: list[str]) -> int:
    """Start Morphwheel and return the process exit code."""
    try:
        args = parse_args(argv[1:])
    except SystemExit as exit_:  # --version / --help (0), or a usage error (2)
        return exit_.code if isinstance(exit_.code, int) else (0 if exit_.code is None else 1)
    paths = app_paths()
    if args.install_heic:
        setup_logging(paths.logs_dir, console=True)
        return install_heic(paths)
    collector.disable_automatic()  # RD-38: before any thread starts, for the rest of the process
    instance: SingleInstance | None = None
    if not args.worker_check:  # one instance per session; the maintenance modes need none
        instance = SingleInstance()
        if not instance.acquire():
            setup_logging(paths.logs_dir, console=args.debug)
            reached = instance.ping()
            log.info("already running: asked it to open the settings (%s)", reached)
            return EXIT_OK
    try:
        app = Application(argv, paths=paths, instance=instance)
        if args.worker_check:
            return app.worker_check()
        return app.exec()
    finally:
        if instance is not None:
            instance.release()  # every exit, the early ones included


if __name__ == "__main__":  # pragma: no cover
    sys.exit(run(sys.argv))
