"""The worker process: one task at a time, no Qt (phase-4 §3, §4.4; rule R2).

A worker is a ``multiprocessing`` spawn process (A5), in the frozen app a separate Qt-free
executable (A5a). It talks to the pool over one duplex pipe with the picklable messages below, loads
converters lazily through ``plugins.loader`` (the only place plugin code is imported, R5), and
forwards its log records to the GUI, which alone writes the log file.

Per task (§4.4), in this order, and every failure leaves nothing behind:

1. ``fp0 = fingerprint(source)``: a source that can't be read is ``UNREADABLE``.
2. The output format follows the sniffed bytes (``Task.source_format``, or a header read here).
3. ``reserve_unique`` in the source folder; if that folder refuses (read-only, Controlled Folder
   Access), in the fallback folder (``Task.fallback_dir``, created on demand), with
   ``used_fallback=True`` so the toast can say where the file went. The pool is told the temp path
   (``Reserved``), so it can sweep the temp if this process is killed.
4. ``converter.convert(ctx)``; the converter sees the source and the temp only.
5. Compress: an output that isn't smaller than ``fp0.size`` is discarded (``NOT_SMALLER``, RD-2).
6. ``fp1 = fingerprint(source)``; a difference discards the output and reports ``SOURCE_CHANGED``
   with ``source_intact=False``: the critical alert.
7. ``commit``: the temp gets its final name. Never a replace (``file_ops``).

**Several inputs (S16, a Combine task).** Steps 1 and 6 cover every file in ``Task.sources``; the
one that can't be read, or that changed, is named in ``TaskResult.culprit``. The output is named
after the first source and goes beside it.

**Several outputs (S16, a ``fanout`` target).** Step 3 makes a temp *folder* instead
(``file_ops.reserve_dir``), the converter asks for one temp file per output
(``ctx.next_output()``), and step 7 is ``commit_dir``: one output becomes a file, several become
a folder of pages. The pool is told the temp folder, and sweeps it the same way.

Exceptions map to ``ErrorCode`` in ``_error_code``: the API's errors to their codes, ``ENOSPC`` to
``NO_SPACE``, other ``OSError`` to ``WRITE_FAILED``, anything else to ``PLUGIN_ERROR`` with the
traceback in ``detail`` (log only; the toast shows the code's text).
"""

from __future__ import annotations

import errno
import logging
import multiprocessing
import os
import sys
import threading
import time
import traceback
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType

from morphwheel.core.catalog import TargetKind
from morphwheel.core.errors import ErrorCode
from morphwheel.core.formats import OUTPUT_EXTENSION, SNIFF_BYTES, FormatId, sniff
from morphwheel.core.jobs import CreatedFile, Task, TaskResult, TaskStatus
from morphwheel.core.output_policy import candidate_paths, folder_candidates
from morphwheel.engine import file_ops
from morphwheel.engine.engines import heic_dir
from morphwheel.engine.integrity import Fingerprint, fingerprint, unchanged
from morphwheel.logs import elapsed_ms
from morphwheel.plugins.api import (
    ActiveContentError,
    ApplicationInUseError,
    ApplicationUnavailableError,
    ConversionError,
    EngineMissingError,
    PasswordProtectedError,
    TooManyPagesError,
    UnreadableInputError,
    UnsupportedAnimatedError,
)
from morphwheel.plugins.loader import ConverterCache, PluginLoadError, PluginSpec, add_search_path

_ENOSPC_WINERROR = 112  # ERROR_DISK_FULL
_PROGRESS_STEP = 0.05
_PROGRESS_SECONDS = 5.0  # slow progress is still reported this often: it restarts the limit


# --------------------------------------------------------------------------- messages
@dataclass(frozen=True)
class Configure:
    plugins: tuple[PluginSpec, ...]
    engines_dir: Path | None
    log_level: int = logging.INFO


@dataclass(frozen=True)
class Shutdown:
    pass


@dataclass(frozen=True)
class Ready:
    pid: int
    executable: str
    qt_loaded: bool  # must be False (R2, A5a); the frozen check reads it


@dataclass(frozen=True)
class Reserved:
    job_id: str
    task_id: int
    temp: Path


@dataclass(frozen=True)
class Progress:
    job_id: str
    task_id: int
    fraction: float


@dataclass(frozen=True)
class LogEvent:
    record: logging.LogRecord  # prepared: message rendered, no args, no exc_info


@dataclass(frozen=True)
class Preview:
    """A request for a small picture of a file (the Combine window). Writes nothing."""

    request_id: int
    plugin_id: str
    path: Path
    max_side: int


@dataclass(frozen=True)
class PreviewResult:
    request_id: int
    path: Path
    png: bytes | None  # None: no picture, and ``detail`` says why (for the log)
    pages: int = 0
    detail: str | None = None


ToPool = Ready | Reserved | Progress | LogEvent | TaskResult | PreviewResult
Send = Callable[[ToPool], None]


# --------------------------------------------------------------------------- one task
class _Context:
    """The ``ConversionContext`` a converter sees: the paths, the options, a progress sink.

    Exactly one of ``temp`` (the one output file) and ``folder`` (a fanout target's temp folder,
    where each output is asked for) is given.
    """

    def __init__(
        self,
        task: Task,
        temp: Path | None,
        send: Send | None,
        folder: file_ops.FolderReservation | None = None,
    ) -> None:
        self._task = task
        self._temp = temp
        self._folder = folder
        self._send = send
        self._last = -1.0
        self._sent_at = time.monotonic()

    @property
    def input_path(self) -> Path:
        return self._task.source

    @property
    def input_paths(self) -> tuple[Path, ...]:
        return self._task.sources

    @property
    def output_path(self) -> Path:
        if self._temp is not None:
            return self._temp
        assert self._folder is not None
        return self._folder.files[-1] if self._folder.files else self._folder.next_file()

    def next_output(self) -> Path:
        if self._folder is None:
            raise RuntimeError(f"the target {self.target_id!r} has one output: use output_path")
        return self._folder.next_file()

    @property
    def target_id(self) -> str:
        return self._task.target.id.rpartition(":")[2]  # the plugin's own id for the target

    @property
    def options(self) -> Mapping[str, object]:
        return MappingProxyType(dict(self._task.options))

    def progress(self, fraction: float) -> None:
        if self._send is None:
            return
        fraction = min(1.0, max(0.0, float(fraction)))
        now = time.monotonic()
        if (
            fraction >= 1.0
            or fraction - self._last >= _PROGRESS_STEP
            or (fraction > self._last and now - self._sent_at >= _PROGRESS_SECONDS)
        ):
            self._last = fraction
            self._sent_at = now
            self._send(Progress(self._task.job_id, self._task.task_id, fraction))


def run_task(
    task: Task,
    converters: ConverterCache,
    plugins: Mapping[str, PluginSpec],
    *,
    send: Send | None = None,
) -> TaskResult:
    """Run one task to a ``TaskResult``. Never raises; never leaves a temp or placeholder."""
    start = time.perf_counter_ns()

    many_in = bool(task.more_sources)

    def failed(
        code: ErrorCode,
        detail: str | None = None,
        *,
        intact: bool = True,
        culprit: Path | None = None,
    ) -> TaskResult:
        return TaskResult.failure(
            task,
            code,
            detail,
            intact=intact,
            duration_ms=elapsed_ms(start),
            culprit=culprit if many_in else None,  # one input: the source says it already
        )

    spec = plugins.get(task.target.provider)
    if spec is None:
        return failed(ErrorCode.PLUGIN_ERROR, f"no plugin provides {task.target.id!r}")
    before: list[Fingerprint] = []
    for source in task.sources:
        try:
            before.append(fingerprint(source, hash_limit=task.hash_limit_bytes))
        except OSError as e:
            detail = f"can't read the source: {e.strerror or e}"
            return failed(ErrorCode.UNREADABLE, detail, culprit=source)
    source_format = task.source_format if task.source_format is not None else _sniff(task.source)

    reservation: file_ops.Reservation | None = None
    folder: file_ops.FolderReservation | None = None
    try:
        if task.target.fanout:
            folder, used_fallback = _reserve_folder(task)
        else:
            reservation, used_fallback = _reserve(task, source_format)
    except OSError as e:
        return failed(_disk_code(e), f"can't create the output: {e.strerror or e}")
    temp = folder.temp if folder is not None else reservation.temp  # type: ignore[union-attr]
    if send is not None:
        send(Reserved(task.job_id, task.task_id, temp))

    def abort() -> None:
        if reservation is not None:
            file_ops.abort(reservation)
        if folder is not None:
            file_ops.abort_dir(folder)

    try:
        context = _Context(task, None if folder is not None else temp, send, folder)
        converters.get(spec).convert(context)
        if task.target.kind is TargetKind.COMPRESS and _size(temp) >= before[0].size:
            abort()
            return failed(ErrorCode.NOT_SMALLER, "the output isn't smaller than the source")
        for source, fp0 in zip(task.sources, before, strict=True):
            verdict = _verify_source(source, fp0, task.hash_limit_bytes)
            if verdict is not None:
                abort()
                return failed(ErrorCode.SOURCE_CHANGED, verdict, intact=False, culprit=source)
        created = _commit(task, reservation, folder, source_format)
    except BaseException as e:  # every failure ends the same way: abort, then report
        abort()
        if isinstance(e, KeyboardInterrupt | SystemExit):
            raise
        named = getattr(e, "input_path", None) if isinstance(e, ConversionError) else None
        return failed(*_error_code(e), culprit=named if named in task.sources else None)
    return TaskResult(
        task.job_id,
        task.task_id,
        task.source,
        TaskStatus.OK,
        output=created,
        used_fallback=used_fallback,
        duration_ms=elapsed_ms(start),
    )


def _error_code(e: BaseException) -> tuple[ErrorCode, str]:
    """What a failure during convert, verify or commit means (log detail included)."""
    if isinstance(e, UnreadableInputError):
        return ErrorCode.UNREADABLE, str(e)
    if isinstance(e, UnsupportedAnimatedError):
        return ErrorCode.UNSUPPORTED_ANIMATED, str(e)
    if isinstance(e, EngineMissingError):
        return ErrorCode.ENGINE_MISSING, str(e)
    if isinstance(e, PasswordProtectedError):
        return ErrorCode.PASSWORD_PROTECTED, str(e)
    if isinstance(e, TooManyPagesError):
        return ErrorCode.TOO_MANY_PAGES, str(e)
    if isinstance(e, ActiveContentError):
        return ErrorCode.ACTIVE_CONTENT, str(e)
    if isinstance(e, ApplicationInUseError):
        return ErrorCode.APP_IN_USE, str(e)
    if isinstance(e, ApplicationUnavailableError):
        return ErrorCode.APP_UNAVAILABLE, str(e)
    if isinstance(e, ConversionError | PluginLoadError):
        return ErrorCode.PLUGIN_ERROR, str(e)
    if isinstance(e, file_ops.EmptyOutputError):
        return ErrorCode.PLUGIN_ERROR, "the converter produced no output"
    if isinstance(e, file_ops.StrayOutputError):
        return ErrorCode.PLUGIN_ERROR, f"the converter wrote a file it didn't ask for: {e}"
    if isinstance(e, OSError):
        return _disk_code(e), f"{type(e).__name__}: {e}"
    if isinstance(e, MemoryError):
        return ErrorCode.PLUGIN_ERROR, "out of memory"
    return ErrorCode.PLUGIN_ERROR, "".join(traceback.format_exception(e))


def _reserve(task: Task, source_format: FormatId | None) -> tuple[file_ops.Reservation, bool]:
    """Beside the source when possible, else in the fallback folder (phase-2 §3.4)."""
    try:
        return file_ops.reserve_unique(
            candidate_paths(task.source, task.target, None, source_format=source_format)
        ), False
    except PermissionError:
        pass  # read-only folder, or a folder the system protects
    task.fallback_dir.mkdir(parents=True, exist_ok=True)
    return file_ops.reserve_unique(
        candidate_paths(task.source, task.target, task.fallback_dir, source_format=source_format)
    ), True


def _reserve_folder(task: Task) -> tuple[file_ops.FolderReservation, bool]:
    """The temp folder of a fanout task: beside the source, else in the fallback folder."""
    try:
        return file_ops.reserve_dir(folder_candidates(task.source)), False
    except PermissionError:
        pass
    task.fallback_dir.mkdir(parents=True, exist_ok=True)
    return file_ops.reserve_dir(folder_candidates(task.source, task.fallback_dir)), True


def _commit(
    task: Task,
    reservation: file_ops.Reservation | None,
    folder: file_ops.FolderReservation | None,
    source_format: FormatId | None,
) -> CreatedFile:
    if folder is None:
        assert reservation is not None
        return file_ops.commit(reservation, source=task.source)
    assert task.target.output_format is not None  # a fanout target is a conversion
    # Where the temp folder is, is where the outputs go (beside the source, or the fallback).
    directory = folder.temp.parent
    return file_ops.commit_dir(
        folder,
        source=task.source,
        file_candidates=candidate_paths(
            task.source, task.target, directory, source_format=source_format
        ),
        extension=OUTPUT_EXTENSION[task.target.output_format],
    )


def _verify_source(source: Path, before: Fingerprint, hash_limit: int) -> str | None:
    """``None`` when the source is intact, else what differs (for the log)."""
    try:
        after = fingerprint(source, hash_limit=hash_limit)
    except OSError as e:
        return f"the source can't be read after the conversion: {e.strerror or e}"
    if unchanged(before, after):
        return None
    return f"source changed during the conversion: before {before}, after {after}"


def _sniff(path: Path) -> FormatId | None:
    try:
        with path.open("rb") as f:
            return sniff(f.read(SNIFF_BYTES)).format
    except OSError:
        return None


def _size(path: Path) -> int:
    try:
        return path.stat().st_size
    except OSError:
        return 0


def _disk_code(e: OSError) -> ErrorCode:
    if e.errno == errno.ENOSPC or getattr(e, "winerror", None) == _ENOSPC_WINERROR:
        return ErrorCode.NO_SPACE
    return ErrorCode.WRITE_FAILED


# --------------------------------------------------------------------------- the loop
class _PipeHandler(logging.Handler):
    """Forwards records to the GUI, rendered first (as ``QueueHandler.prepare`` does) to pickle."""

    def __init__(self, send: Send) -> None:
        super().__init__()
        self._send = send

    def emit(self, record: logging.LogRecord) -> None:
        try:
            record.message = record.getMessage()
            if record.exc_info:
                record.exc_text = "".join(traceback.format_exception(*record.exc_info))
            record.msg = (
                record.message if not record.exc_text else f"{record.message}\n{record.exc_text}"
            )
            record.args = None
            record.exc_info = None
            record.exc_text = None
            self._send(LogEvent(record))
        except Exception:
            self.handleError(record)


def qt_loaded() -> bool:
    return any(m.startswith(("PySide6", "shiboken6")) for m in sys.modules)


def worker_loop(conn: object) -> None:
    """The process body. ``conn`` is the child end of a duplex ``multiprocessing.Pipe``."""
    raw_send: Send = conn.send  # type: ignore[attr-defined]
    recv: Callable[[], object] = conn.recv  # type: ignore[attr-defined]
    sending = threading.Lock()

    def send(message: ToPool) -> None:
        # One message at a time: a converter's own thread may log (Office's exit is waited for
        # off this thread, RD-72), and two writes at once would corrupt the pipe.
        with sending:
            raw_send(message)

    handler = _PipeHandler(send)
    root = logging.getLogger()
    root.handlers[:] = [handler]  # never a file handler in a worker (logs.py)
    root.setLevel(logging.INFO)
    log = logging.getLogger("morphwheel.engine.worker")

    converters = ConverterCache()
    plugins: dict[str, PluginSpec] = {}
    engines_dir: Path | None = None
    send(Ready(os.getpid(), sys.executable, qt_loaded()))
    while True:
        try:
            message = recv()
        except (EOFError, OSError):
            return  # the pool is gone
        if isinstance(message, Shutdown):
            return
        if isinstance(message, Configure):
            plugins = {spec.plugin_id: spec for spec in message.plugins}
            engines_dir = message.engines_dir
            root.setLevel(message.log_level)
            _warm_builtins(converters, plugins, log)
        elif isinstance(message, Task):
            _expose_engines(engines_dir)
            result = run_task(message, converters, plugins, send=send)
            try:
                send(result)
            except (OSError, ValueError):
                return
        elif isinstance(message, Preview):
            _expose_engines(engines_dir)
            try:
                send(run_preview(message, converters, plugins))
            except (OSError, ValueError):
                return
        else:
            log.warning("ignoring an unexpected message: %r", type(message).__name__)


def run_preview(
    request: Preview, converters: ConverterCache, plugins: Mapping[str, PluginSpec]
) -> PreviewResult:
    """A picture of ``request.path`` from the plugin's ``preview``. Never raises."""

    def none(detail: str) -> PreviewResult:
        return PreviewResult(request.request_id, request.path, None, detail=detail)

    spec = plugins.get(request.plugin_id)
    if spec is None:
        return none(f"no plugin {request.plugin_id!r}")
    try:
        make = getattr(converters.get(spec), "preview", None)
        if make is None:
            return none(f"{request.plugin_id!r} makes no previews")
        png, pages = make(request.path, request.max_side)
    except Exception as e:  # a preview is a courtesy: no failure of it is an error
        return none(f"{type(e).__name__}: {e}")
    if not isinstance(png, bytes) or not png:
        return none("the preview is empty")
    return PreviewResult(request.request_id, request.path, png, int(pages))


def _warm_builtins(
    converters: ConverterCache, plugins: Mapping[str, PluginSpec], log: logging.Logger
) -> None:
    """Import the bundled converters while idle, so the first drop doesn't pay for Pillow."""
    for spec in plugins.values():
        if spec.directory is None:
            try:
                converters.get(spec)
            except PluginLoadError as e:  # reported again, per task, when a task needs it
                log.error("builtin converter failed to load: %s", e)
    log.debug("configured with %d plugin(s)", len(plugins))


def _expose_engines(engines_dir: Path | None) -> None:
    """Put an installed opt-in engine on ``sys.path``, also when it appeared after start-up."""
    if engines_dir is not None and (heic_dir(engines_dir) / "pillow_heif").is_dir():
        add_search_path(heic_dir(engines_dir))


if __name__ == "__main__":  # pragma: no cover - the worker exe's entry (A5a)
    multiprocessing.freeze_support()
    sys.exit("morphwheel-worker is started by Morphwheel, not by hand")
