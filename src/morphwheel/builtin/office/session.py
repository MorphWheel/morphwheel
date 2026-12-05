"""One Office conversion: our own invisible instance, made safe, opened on the private copy, ended.

The rules (RD-63 DC-2, DC-11, DC-13; RD-65; the spike's §3 and S19's spike), in the order they run:

1. **PowerPoint is one process for everybody**: our instance would be the user's. One PowerPoint
   task at a time across the workers (a named mutex), and none while ``POWERPNT.EXE`` runs: the
   user may have work open in it (``ApplicationInUseError``). The mutex is released only after
   our instance has ended, so the next task doesn't take our dying process for the user's.
   A PowerPoint the user started just as ours was asked for is the one COM hands us: one that
   already holds a presentation is left alone (``ApplicationInUseError``), never quit.
2. **A new instance of our own**, late-bound (``dynamic``), never one the user has open. Its
   process id is found at once (Word: a unique caption, then the window; Excel: its window;
   PowerPoint: the process that appeared), and a handle on it is held for the whole task.
3. **The process is tied to the worker** with a kill-on-close job: a worker that dies or is
   stopped for a timeout takes Office with it.
4. **Macros off, and read back**: ``AutomationSecurity`` is "force disable" before anything is
   opened; under automation the default is "all macros enabled". A value that doesn't read back
   refuses the task. Alerts off, the instance invisible.
5. **No link or field reaches out.** Excel: manual calculation is set on a blank workbook before
   the file opens (a workbook that asks for a full recalculation on load would otherwise run a
   ``WEBSERVICE`` formula), and the file opens with links not updated. Word: the three options
   that update links and fields at open and at print are user settings that Word keeps; any of
   them that is on is switched off for this task and set back before Word quits. A Word that is
   killed keeps nothing. No other persistent option is written.
6. **The private copy is opened read-only** with a made-up password, so a protected file fails
   at once instead of showing a dialog (``PasswordProtectedError``); not added to recent files
   where the application lets us say so; Word opens it as a hidden document, which keeps it out
   of Word's "Reading Locations" too. Office exports the PDF into the private folder.
7. **While Office works**, progress is reported every ``HEARTBEAT_S`` for up to
   ``HEARTBEAT_MAX_S``, so a long export isn't stopped by the silent-task limit, and a hung one
   still is.
8. **The end.** Our document is closed without saving. If it closed, and the instance still
   holds a document (the user opened one while it ran, and Word and PowerPoint put it in ours),
   it is handed back: the options set back, macros back to the user's own setting, alerts on,
   the job released so the process outlives the worker. Otherwise Office quits (Word without
   saving its template) and is ended by its handle if it hasn't gone after ``QUIT_WAIT_S``; for
   Excel that wait runs off the worker's thread, so the PDF is reported at once. Excel
   never takes the user's files into ours, and a document of ours that didn't close is no sign
   of the user's: both end the instance.

The end never raises, and every COM reference is dropped in it: a reference left alive keeps
Office attached, and one released after COM is shut down crashes the worker.
"""

from __future__ import annotations

import logging
import sys
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType, TracebackType
from typing import Any, Protocol

from morphwheel.core.catalog import Engine
from morphwheel.plugins.api import (
    ApplicationInUseError,
    ApplicationUnavailableError,
    ConversionError,
    PasswordProtectedError,
    UnreadableInputError,
)

log = logging.getLogger("morphwheel.builtin.office")

FORCE_DISABLE = 3  # msoAutomationSecurityForceDisable
BY_UI = 2  # msoAutomationSecurityByUI: what the user's own Trust Center says
WORD_ALERTS_NONE, WORD_ALERTS_ALL = 0, -1
EXCEL_CALCULATION_MANUAL = -4135
POWERPOINT_ALERTS_NONE, POWERPOINT_ALERTS_ALL = 1, 2
WORD_PDF, EXCEL_PDF = 17, 0  # wdExportFormatPDF, xlTypePDF
POWERPOINT_SAVE_AS_PDF = 32  # ppSaveAsPDF
WORD_OPTIONS = ("UpdateLinksAtOpen", "UpdateFieldsAtPrint", "UpdateLinksAtPrint")
FAKE_PASSWORD = "Morphwheel-never-asks-for-one"
POWERPOINT_MUTEX = "Local\\Morphwheel-PowerPoint"
MUTEX_STEP_S = 1.0
QUIT_WAIT_S = 10.0
END_WAIT_S = 10.0
HEARTBEAT_S = 10.0
HEARTBEAT_MAX_S = 300.0  # then silence: the task limit stops an Office that hangs

Progress = Callable[[float], None]


@dataclass(frozen=True)
class App:
    engine: Engine
    prog_id: str
    image: str  # the executable's name
    documents: str  # the collection that holds its open files


APPS: dict[Engine, App] = {
    Engine.WORD: App(Engine.WORD, "Word.Application", "WINWORD.EXE", "Documents"),
    Engine.EXCEL: App(Engine.EXCEL, "Excel.Application", "EXCEL.EXE", "Workbooks"),
    Engine.POWERPOINT: App(
        Engine.POWERPOINT, "PowerPoint.Application", "POWERPNT.EXE", "Presentations"
    ),
}


# --------------------------------------------------------------------------- the machine
class ProcessLike(Protocol):
    pid: int

    def wait(self, seconds: float) -> bool: ...
    def terminate(self) -> None: ...
    def close(self) -> None: ...


class JobLike(Protocol):
    def assign(self, process: Any) -> None: ...
    def release(self) -> None: ...
    def close(self) -> None: ...


class MutexLike(Protocol):
    def acquire(self, seconds: float) -> bool: ...
    def close(self) -> None: ...


class Host(Protocol):
    """What a conversion needs from the machine; the tests give a fake one."""

    def create(self, prog_id: str) -> Any: ...
    @property
    def missing(self) -> Any: ...  # COM's "argument not given": Office uses its own default
    def process_ids(self, image: str) -> set[int]: ...
    def window_pid(self, class_name: str, title: str) -> int: ...
    def hwnd_pid(self, hwnd: int) -> int: ...
    def open_process(self, pid: int) -> ProcessLike: ...
    def new_job(self) -> JobLike: ...
    def mutex(self, name: str) -> MutexLike: ...
    def later(self, work: Callable[[], None], name: str) -> None: ...  # off the worker's thread


class WindowsHost:
    """The real machine: comtypes and the Win32 calls in ``_win32``."""

    def __init__(self, cache_dir: Path) -> None:
        self._cache_dir = cache_dir
        self._client: ModuleType | None = None

    def create(self, prog_id: str) -> Any:
        if self._client is None:
            self._client = _import_comtypes(self._cache_dir)
        return self._client.CreateObject(prog_id, dynamic=True)

    @property
    def missing(self) -> Any:
        from comtypes.automation import VARIANT

        return VARIANT.missing

    def process_ids(self, image: str) -> set[int]:
        from morphwheel.builtin.office import _win32

        return _win32.process_ids(image)

    def window_pid(self, class_name: str, title: str) -> int:
        from morphwheel.builtin.office import _win32

        window = _win32.find_window(class_name, title)
        return _win32.pid_of_window(window) if window else 0

    def hwnd_pid(self, hwnd: int) -> int:
        from morphwheel.builtin.office import _win32

        return _win32.pid_of_window(hwnd) if hwnd else 0

    def open_process(self, pid: int) -> ProcessLike:
        from morphwheel.builtin.office import _win32

        return _win32.Process(pid)

    def new_job(self) -> JobLike:
        from morphwheel.builtin.office import _win32

        return _win32.Job()

    def mutex(self, name: str) -> MutexLike:
        from morphwheel.builtin.office import _win32

        return _win32.NamedMutex(name)

    def later(self, work: Callable[[], None], name: str) -> None:
        threading.Thread(target=work, name=name, daemon=True).start()


def _import_comtypes(cache_dir: Path) -> ModuleType:
    """``comtypes.client``, with its generated-code cache in our own folder.

    comtypes picks a cache folder when ``comtypes.client`` is first imported, and in a frozen
    app that is ``%TEMP%\\comtypes_cache``. Late binding generates nothing, but the folder would
    still be made; a ``comtypes.gen`` package that points at our folder is used instead.
    """
    if "comtypes.gen" not in sys.modules:
        cache_dir.mkdir(parents=True, exist_ok=True)
        import comtypes

        gen = ModuleType("comtypes.gen")
        gen.__path__ = [str(cache_dir)]
        sys.modules["comtypes.gen"] = gen
        comtypes.gen = gen
    import comtypes.client

    return comtypes.client


# --------------------------------------------------------------------------- one conversion
def export_pdf(engine: Engine, copy: Path, pdf: Path, progress: Progress, host: Host) -> None:
    """Make ``pdf`` from ``copy`` (the cleaned private copy) with the user's own Office."""
    app = APPS[engine]
    mutex = host.mutex(POWERPOINT_MUTEX) if engine is Engine.POWERPOINT else None
    try:
        if mutex is not None:
            waited = 0.0
            try:
                while not mutex.acquire(MUTEX_STEP_S):  # another worker's PowerPoint task
                    waited += MUTEX_STEP_S
                    progress(min(0.09, 0.01 + waited / 10_000))  # rising: no time limit yet
            except OSError as e:
                raise ApplicationUnavailableError(
                    f"PowerPoint's turn can't be waited for: {e}"
                ) from None
            if host.process_ids(app.image):
                raise ApplicationInUseError("PowerPoint is running")
        progress(0.1)
        with _Instance(app, host) as instance:
            progress(0.3)
            with _Heartbeat(progress, 0.3, 0.9):
                instance.export(copy, pdf)
            progress(0.9)
    finally:
        if mutex is not None:
            mutex.close()


class _Heartbeat:
    """Rising progress from a side thread while the worker's thread waits on Office.

    Office's open and export are one call each, silent however long they take. The thread is
    stopped and joined before the caller goes on, so only one thread reports at a time.
    """

    def __init__(self, progress: Progress, start: float, stop: float) -> None:
        self._progress = progress
        self._start, self._stop = start, stop
        self._done = threading.Event()
        self._thread = threading.Thread(target=self._beat, name="mw-office-heartbeat", daemon=True)

    def _beat(self) -> None:
        beats = 0
        while not self._done.wait(HEARTBEAT_S):
            beats += 1
            if beats * HEARTBEAT_S > HEARTBEAT_MAX_S:
                return
            # Halfway to the end with each step, as an estimate: always rising, never reaching it.
            share = 1 - 0.5 ** (beats / 3)
            self._progress(self._start + (self._stop - self._start) * share * 0.99)

    def __enter__(self) -> _Heartbeat:
        self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._done.set()
        self._thread.join()


class _Instance:
    """Our Office instance for one task: started and made safe on enter, ended on exit."""

    def __init__(self, app: App, host: Host) -> None:
        self.app = app
        self.host = host
        self.com: Any = None
        self.process: ProcessLike | None = None
        self.job: JobLike | None = None
        self.restore: dict[str, Any] = {}
        self.opened: Any = None  # our document
        self.blank: Any = None  # Excel's blank workbook (the calculation mode)
        self.closed = True  # every document of ours closed: a document left is the user's
        self.foreign = False  # COM gave us the user's own PowerPoint: never quit it

    # ----------------------------------------------------------------- start
    def __enter__(self) -> _Instance:
        try:
            self._start()
        except BaseException:
            self._end()
            raise
        return self

    def _start(self) -> None:
        app, host = self.app, self.host
        before = host.process_ids(app.image) if app.engine is Engine.POWERPOINT else set()
        try:
            self.com = host.create(app.prog_id)
        except ImportError as e:  # a build without comtypes: a fault of ours, not of Office
            raise ConversionError(f"comtypes is missing: {e}") from None
        except Exception as e:
            raise ApplicationUnavailableError(f"{app.prog_id} didn't start: {e}") from None
        pid = self._find_pid(before)
        if app.engine is Engine.POWERPOINT and self._holds_documents():
            # The user's PowerPoint, started as ours was asked for: COM gave us theirs.
            self.foreign = True
            raise ApplicationInUseError("PowerPoint was started meanwhile")
        if not pid:
            raise ApplicationUnavailableError(f"{app.prog_id}: its process wasn't found")
        try:
            self.process = host.open_process(pid)
            self.job = host.new_job()
            self.job.assign(self.process)
        except OSError as e:
            detail = f"{app.prog_id} can't be tied to the worker: {e}"
            raise ApplicationUnavailableError(detail) from None
        log.info("%s started (process %d)", app.prog_id, pid)
        self._make_safe()

    def _find_pid(self, before: set[int]) -> int:
        com, host = self.com, self.host
        if self.app.engine is Engine.WORD:
            tag = f"Morphwheel-{uuid.uuid4().hex}"
            com.Caption = tag
            pid = host.window_pid("OpusApp", tag)
            com.Caption = ""  # Word's own title again
            return pid
        if self.app.engine is Engine.EXCEL:
            return host.hwnd_pid(int(com.Hwnd))
        appeared = host.process_ids(self.app.image) - before
        return next(iter(appeared)) if len(appeared) == 1 else 0

    def _make_safe(self) -> None:
        com = self.com
        com.AutomationSecurity = FORCE_DISABLE
        if com.AutomationSecurity != FORCE_DISABLE:
            raise ApplicationUnavailableError("the switch that disables macros didn't take")
        if self.app.engine is Engine.WORD:
            com.DisplayAlerts = WORD_ALERTS_NONE
            com.Visible = False
            options = com.Options
            for name in WORD_OPTIONS:
                if getattr(options, name):
                    self.restore[name] = True
                    setattr(options, name, False)
        elif self.app.engine is Engine.EXCEL:
            com.DisplayAlerts = False
            com.Visible = False
            com.EnableEvents = False
            self.blank = com.Workbooks.Add()
            com.Calculation = EXCEL_CALCULATION_MANUAL
            if com.Calculation != EXCEL_CALCULATION_MANUAL:
                raise ApplicationUnavailableError("Excel's calculation didn't turn manual")
        else:
            com.DisplayAlerts = POWERPOINT_ALERTS_NONE

    # ----------------------------------------------------------------- the file
    def export(self, copy: Path, pdf: Path) -> None:
        com, engine = self.com, self.app.engine
        started = time.monotonic()
        try:
            if engine is Engine.WORD:
                # FileName, ConfirmConversions, ReadOnly, AddToRecentFiles, PasswordDocument,
                # PasswordTemplate, Revert, WritePasswordDocument, WritePasswordTemplate, Format,
                # Encoding, Visible. A document opened hidden leaves no "Reading Locations"
                # entry in Word's registry key; a visible one, even in a hidden Word, does
                # (proven 2026-12-05); the PDF has the same size and pages.
                m = self.host.missing
                self.opened = com.Documents.Open(
                    str(copy), False, True, False, FAKE_PASSWORD, FAKE_PASSWORD, False,
                    m, m, m, m, False,
                )  # fmt: skip
            elif engine is Engine.EXCEL:
                # Filename, UpdateLinks (never), ReadOnly, Format, Password, WriteResPassword
                # (a made-up one fails a file that has none), IgnoreReadOnlyRecommended, Origin,
                # Delimiter, Editable, Notify, Converter, AddToMru
                self.opened = com.Workbooks.Open(
                    str(copy), 0, True, None, FAKE_PASSWORD, "", True,
                    None, None, False, False, None, False,
                )  # fmt: skip
            else:
                # PowerPoint has no password argument: "file::password::" is its syntax.
                # FileName, ReadOnly, Untitled, WithWindow
                self.opened = com.Presentations.Open(
                    f"{copy}::{FAKE_PASSWORD}::", True, False, False
                )
        except Exception as e:
            if "password" in str(e).lower():
                raise PasswordProtectedError("the file opens only with a password") from None
            raise UnreadableInputError(f"Office couldn't open the file: {_short(e)}") from None
        try:
            if engine is Engine.WORD:
                self.opened.ExportAsFixedFormat(str(pdf), WORD_PDF)
            elif engine is Engine.EXCEL:
                self.opened.ExportAsFixedFormat(EXCEL_PDF, str(pdf))
            else:
                # Late-bound, PowerPoint's ExportAsFixedFormat refuses its own arguments ("type
                # mismatch"); a copy saved as PDF is the same file, and the original stays as is.
                self.opened.SaveCopyAs(str(pdf), POWERPOINT_SAVE_AS_PDF)
        except Exception as e:
            raise ConversionError(f"Office couldn't save it as PDF: {_short(e)}") from None
        log.info("%s: opened and exported in %.1f s", self.app.prog_id, time.monotonic() - started)

    # ----------------------------------------------------------------- the end
    def __exit__(
        self, kind: type[BaseException] | None, e: BaseException | None, tb: TracebackType | None
    ) -> None:
        self._end()

    def _end(self) -> None:
        """Close, then hand back or quit and end. Never raises; drops every reference."""
        try:
            if self.com is not None and self.foreign:
                self.com = None  # not ours: no job, no settings changed, no Quit
            if self.com is not None:
                self._close_ours()
                handed_back = self._users_document_inside() and self._hand_back()
                if not handed_back:
                    self._restore_options()
                    self._quit()
            self._stop_process()
        finally:
            self.opened = self.blank = self.com = None
            if self.process is not None:
                self.process.close()
            self.process = self.job = None

    def _close_ours(self) -> None:
        for name in ("opened", "blank"):
            document = getattr(self, name)
            if document is None:
                continue
            setattr(self, name, None)
            try:
                if self.app.engine is Engine.POWERPOINT:
                    document.Close()
                else:
                    document.Close(False)  # Word's 0 and Excel's False: don't save
            except Exception as e:
                self.closed = False
                log.info("%s: closing our document failed: %s", self.app.prog_id, _short(e))

    def _users_document_inside(self) -> bool:
        """Whether the user opened a file into our instance (Word and PowerPoint do that; Excel
        doesn't). Only asked once our own documents are closed: one of ours left open is no sign
        of the user's. A question COM can't answer reads as "no": an instance that broken is
        ended."""
        if self.app.engine is Engine.EXCEL or not self.closed:
            return False
        try:
            visible = bool(self.com.Visible) if self.app.engine is Engine.WORD else False
            return self._holds_documents() or visible
        except Exception:
            return False

    def _holds_documents(self) -> bool:
        return int(getattr(self.com, self.app.documents).Count) > 0

    def _hand_back(self) -> bool:
        log.warning("%s: a document of the user's opened in our instance; handing it back",
                    self.app.prog_id)  # fmt: skip
        self._restore_options()
        com = self.com
        for name, value in (
            ("AutomationSecurity", BY_UI),
            (
                "DisplayAlerts",
                WORD_ALERTS_ALL if self.app.engine is Engine.WORD else POWERPOINT_ALERTS_ALL,
            ),
        ):
            try:
                setattr(com, name, value)
            except Exception as e:
                log.info("%s: setting %s back failed: %s", self.app.prog_id, name, _short(e))
        try:
            if self.job is not None:
                self.job.release()
                self.job = None
        except OSError as e:  # it stays tied to the worker: ending it now would lose their work
            log.error("%s: couldn't hand the instance back: %s", self.app.prog_id, e)
        return True

    def _restore_options(self) -> None:
        if not self.restore:
            return
        try:
            options = self.com.Options
            for name in list(self.restore):
                setattr(options, name, self.restore.pop(name))
        except Exception as e:
            log.error("%s: Word's link options weren't set back: %s", self.app.prog_id, _short(e))

    def _quit(self) -> None:
        com = self.com
        started = time.monotonic()
        try:
            if self.app.engine is Engine.WORD:
                com.NormalTemplate.Saved = True  # never write Normal.dotm
                com.Quit(0)
            else:
                com.Quit()
        except Exception as e:
            log.info("%s: Quit failed (%s); it will be ended", self.app.prog_id, _short(e))
        com = self.com = None  # the last references go here, and their release can block too
        took = time.monotonic() - started
        if took >= 1.0:  # Excel's Quit and release have blocked for 7.7 s and 8.8 s (2026-12-05)
            log.info("%s: Quit took %.1f s", self.app.prog_id, took)

    def _stop_process(self) -> None:
        """Wait for our Office to go; end it if it doesn't. A handed-back one is left alone.

        Excel's wait happens off the worker's thread, so the PDF is reported at once: after Quit
        it leaves in about 2 s or stays until it is ended (half of 8 runs, 2026-12-05), and it
        holds nothing of the user's (it never takes their files into ours). The handles go with
        it; the job still ends it if the worker goes first. Word and PowerPoint are waited for
        here: PowerPoint's next task checks that none is running, and Word may be handed back.
        """
        if self.process is None or self.com is not None:
            return
        process, job, prog_id = self.process, self.job, self.app.prog_id
        self.process = self.job = None

        def finish() -> None:
            _wait_and_end(prog_id, process, job)

        if self.app.engine is Engine.EXCEL:
            try:
                self.host.later(finish, f"{prog_id} exit")
                return
            except Exception as e:  # no thread to be had: wait here instead
                log.info("%s: waiting here (%s)", prog_id, _short(e))
        finish()


def _wait_and_end(prog_id: str, process: ProcessLike, job: JobLike | None) -> None:
    """Wait for a quitting Office, end it after ``QUIT_WAIT_S``, then let go of its handles."""
    started = time.monotonic()
    try:
        if process.wait(QUIT_WAIT_S):
            log.debug("%s left %.1f s after Quit", prog_id, time.monotonic() - started)
        else:
            log.info("%s didn't quit: ending process %d", prog_id, process.pid)
            process.terminate()
            process.wait(END_WAIT_S)
    except Exception as e:
        log.error("%s: waiting for it to quit failed: %s", prog_id, _short(e))
    finally:
        try:
            if job is not None:
                job.close()  # kill on close: whatever is left of it goes now
        finally:
            process.close()


def _short(e: BaseException) -> str:
    return f"{type(e).__name__}: {str(e)[:300]}"
