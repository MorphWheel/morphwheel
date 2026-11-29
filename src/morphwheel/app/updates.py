"""The updater's app side (RD-43, RD-45): when to check, and the jobs that check and download off
the GUI thread. The network and the checks are ``engine.updates``; the signature is
``platform.signature``; this module wires them, as only ``app`` may (R4).

Rules:

- **Once a day, while the setting is on** (``updates.check``, on by default): the first check runs
  ``FIRST_CHECK_MS`` after the start, so a sign-in isn't slowed, then every ``CHECK_EVERY_MS``.
  A check the user asks for (Settings, About) runs at once, setting or not.
- **Never two jobs at once.** A check or a download in flight ignores a second ask.
- **No key, no updater:** while ``UPDATE_PUBLIC_KEY`` is empty (a build made before the
  maintainer's key exists) nothing is checked or downloaded, and the log says so once.
- **A job lets go on the main thread** (RD-38): like the HEIC install, its thread holds it too, so
  the app drops it through ``retire``; a thread still running at quit leaves it in
  ``_RETIRED`` for the life of the process.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal

from morphwheel import __version__
from morphwheel.core.versions import Release, Version, parse_version
from morphwheel.engine import updates
from morphwheel.platform import signature

log = logging.getLogger(__name__)

# The maintainer's public key (ECDSA P-256, X || Y), from ``tools/release.py keygen``. Each
# release's SHA256SUMS.txt.sig must verify against it, or nothing is installed.
UPDATE_PUBLIC_KEY = "43b1e46708d5f4c124951c193f38ddd44b406eca9f0be40c123bd573e83a4340a745fea0b39bda89fc20699317bc1ddf66b12c872840f2c03296f29100bfdeb1"  # noqa: E501 (one line: tools/release.py reads it)

FIRST_CHECK_MS = 2 * 60 * 1000
CHECK_EVERY_MS = 24 * 60 * 60 * 1000
RETIRE_JOIN_S = 1.0


def current_version() -> Version:
    version = parse_version(__version__)
    return version if version is not None else Version(0, 0, 0)  # a dev build: any is newer


def verify_with_the_release_key(message: bytes, sig: bytes) -> bool:
    try:
        key = bytes.fromhex(UPDATE_PUBLIC_KEY)
    except ValueError:
        return False
    return bool(key) and signature.verify(message, sig, key)


class _Job(QObject):
    """One check or one download on a plain thread; ``done`` carries the result or the error.
    The same lifetime rules as the HEIC install (``application._EngineJob``, RD-38)."""

    done = Signal(object)

    def __init__(self, work: Callable[[], object], name: str) -> None:
        super().__init__()
        self._work = work
        self.name = name
        self._thread = threading.Thread(target=self._run, name=name, daemon=True)
        self.abandoned = False

    def start(self) -> None:
        self._thread.start()

    def retire(self, *, wait: bool) -> None:
        if wait:
            self._thread.join(RETIRE_JOIN_S)
        if self._thread.is_alive():
            _RETIRED.append(self)

    def _run(self) -> None:
        result: object
        try:
            result = self._work()
        except updates.UpdateError as e:
            result = e
        except Exception as e:  # not the engine's contract: still reported, never a lost thread
            result = updates.UpdateError(f"unexpected: {e}", kind="network")
        try:
            if not self.abandoned:
                self.done.emit(result)
        except RuntimeError:  # the sender was deleted first (interpreter exit)
            pass
        finally:
            del result  # an error's traceback holds this frame: no cycle may hold the job


_RETIRED: list[_Job] = []


class Updater(QObject):
    """Checks for a newer release and downloads it. Signals carry the outcome to the app."""

    available = Signal(object)  # a Release worth offering
    up_to_date = Signal()
    check_failed = Signal(object)  # the UpdateError
    downloaded = Signal(object)  # the VerifiedInstaller
    download_failed = Signal(object)  # the UpdateError

    def __init__(
        self,
        folder: Path,
        *,
        fetch: updates.Fetch = updates.fetch_https,
        verify: updates.Verify = verify_with_the_release_key,
        key_present: Callable[[], bool] = lambda: bool(UPDATE_PUBLIC_KEY),
        current: Version | None = None,
    ) -> None:
        super().__init__()
        self._folder = folder
        self._fetch = fetch
        self._verify = verify
        self._key_present = key_present
        self.current = current or current_version()
        self.skipped = ""
        self.enabled = True  # the setting; the app pushes it
        self.release: Release | None = None  # the last one offered
        self._job: _Job | None = None
        self._said_no_key = False
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._on_timer)

    @property
    def busy(self) -> bool:
        return self._job is not None

    def start(self) -> None:
        """Arm the daily check (the first one shortly after the start)."""
        self._timer.start(FIRST_CHECK_MS)

    def stop(self) -> None:
        self._timer.stop()
        if self._job is not None:
            self._job.abandoned = True
            self._job.retire(wait=False)  # never waits on the network at quit
            self._job = None

    def check(self, *, manual: bool = False) -> bool:
        """Ask GitHub now. ``False`` if nothing started (busy, no key, or off and not asked)."""
        if self._job is not None or (not manual and not self.enabled):
            return False
        if not self._key_present():
            if not self._said_no_key:
                log.info("updates: no release key in this build; not checking")
                self._said_no_key = True
            return False
        current, skipped, fetch = self.current, "" if manual else self.skipped, self._fetch
        self._run(lambda: updates.check(fetch, current, skipped), "mw-update-check")
        return True

    def download(self, release: Release) -> bool:
        if self._job is not None or not self._key_present():
            return False
        folder, fetch, verify = self._folder, self._fetch, self._verify
        self._run(lambda: updates.download(release, fetch, verify, folder), "mw-update-download")
        return True

    def _run(self, work: Callable[[], object], name: str) -> None:
        job = _Job(work, name)
        job.done.connect(self._on_done)
        self._job = job
        job.start()

    def _on_timer(self) -> None:
        self.check()
        self._timer.start(CHECK_EVERY_MS)  # the next one, whatever this one found

    def _on_done(self, result: object) -> None:
        job, self._job = self._job, None
        if job is not None:
            job.retire(wait=True)  # its thread is only returning: the last reference is ours
        kind = job.name if job is not None else ""
        del job
        if kind == "mw-update-download":
            if isinstance(result, updates.VerifiedInstaller):
                self.downloaded.emit(result)
            else:
                self.download_failed.emit(result)
        elif isinstance(result, Release):
            self.release = result
            self.available.emit(result)
        elif isinstance(result, updates.UpdateError):
            log.info("update check failed (%s): %s", result.kind, result)
            self.check_failed.emit(result)
        else:
            self.up_to_date.emit()
