"""``JobDispatcher``: a ``DropRequest`` becomes tasks, and their results become one ``JobResult``.

GUI side (phase-4 §4.4). It is the only ``QObject`` in ``engine``: it owns the thread hop from the
pool's supervisor threads back to the GUI thread, through an internal signal connected with an
explicit ``QueuedConnection``. Everything the UI listens to (``job_started``, ``job_progress``,
``job_finished``) is therefore emitted on the GUI thread.

Rules:

- **One task per file; same-format files are skipped** (U2): a file already in the target format
  gets a ``SKIPPED`` result without a worker. The plan showed the slot as enabled with a skip count;
  this is where the count is honored.
- **Each file goes to the converter that takes it** (S16). An action may be served by two
  bundled plugins ("PDF": images by one, documents by another); ``Catalog.route`` picks the
  member per file, and a task always carries that member, never the merged view.
- **Combine is one task for all the files** (S16, DC-9), in the request's order: the first file
  is the task's source and names the output. Fewer than ``COMBINE_MIN_FILES`` files is nothing
  to do, and the job finishes at once. ``JobResult.input_count`` keeps the number of files.
- **The sniffed format travels as a hint** (``Task.source_format``) when the wheel's sniff ran;
  otherwise the worker reads the header itself.
- **The job is finished when every task has a result**, including those the pool produced itself
  (``TIMEOUT``, ``WORKER_CRASHED``). ``JobResult.outcome`` picks the toast (phase-3 §5).
- ``submit`` does no I/O and no waiting: it is called right after the drop, from the queued
  ``drop_received`` handler.
"""

from __future__ import annotations

import logging
import secrets
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from PySide6.QtCore import QObject, Qt, Signal

from morphwheel.core.catalog import COMBINE_MIN_FILES, Catalog, Target, TargetKind, Verdict
from morphwheel.core.errors import ErrorCode
from morphwheel.core.formats import FileInfo
from morphwheel.core.jobs import DropRequest, JobResult, Task, TaskResult, TaskStatus
from morphwheel.engine.worker_pool import WorkerPool

log = logging.getLogger("morphwheel.engine.dispatcher")


@dataclass
class _Job:
    target: Target  # the action as the wheel showed it (the merged view, if it has members)
    expected: int  # results to wait for: one per file, or one for a whole Combine
    input_count: int  # the files that were dropped
    results: dict[int, TaskResult] = field(default_factory=dict)

    @property
    def done(self) -> bool:
        return len(self.results) >= self.expected


class JobDispatcher(QObject):
    job_started = Signal(str, int)  # job_id, task count
    job_progress = Signal(str, int, int)  # job_id, done, total
    job_finished = Signal(object)  # JobResult
    _task_done = Signal(object)  # TaskResult, emitted from a pool thread

    def __init__(
        self,
        pool: WorkerPool,
        catalog: Catalog,
        *,
        fallback_dir: Path,
        options: Mapping[str, object] | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._pool = pool
        self._catalog = catalog
        self._fallback_dir = fallback_dir
        self._options: Mapping[str, object] = dict(options or {})
        self._jobs: dict[str, _Job] = {}
        self._task_done.connect(self._on_task_done, Qt.ConnectionType.QueuedConnection)

    @property
    def active_jobs(self) -> int:
        return len(self._jobs)

    @property
    def options(self) -> Mapping[str, object]:
        return self._options

    def set_catalog(self, catalog: Catalog) -> None:
        """The targets for the requests submitted from now on (a plugin came or went, S6).
        A job in flight holds its own ``Target``."""
        self._catalog = catalog

    def set_options(self, options: Mapping[str, object]) -> None:
        """Quality and compress presets for the tasks submitted from now on (S5 settings)."""
        self._options = dict(options)

    def submit(self, request: DropRequest) -> str:
        """Split the request per file and queue the conversions. Returns the job id."""
        target = self._catalog.target(request.target_id)
        if target is None:
            log.error("drop for an unknown target %r; ignored", request.target_id)
            return ""
        job_id = secrets.token_hex(4)
        if target.kind is TargetKind.COMBINE:
            tasks, ready = self._combine(job_id, request)
        else:
            tasks, ready = self._per_file(job_id, target, request.files)
        job = _Job(target, expected=len(tasks) + len(ready), input_count=len(request.files))
        self._jobs[job_id] = job
        log.info(
            "job %s: %d file(s) -> %s (%d skipped)",  # tools/wheel_driver.py reads this line
            job_id,
            len(request.files),
            target.id,
            sum(1 for r in ready if r.status is TaskStatus.SKIPPED),
        )
        self.job_started.emit(job_id, len(request.files))
        for task in tasks:
            self._pool.run(task, self._task_done.emit)  # a stopped pool fails the task itself
        for result in ready:
            self._record(result)
        if not job.expected:
            self._finish(job_id)
        return job_id

    def _task(
        self,
        job_id: str,
        task_id: int,
        info: FileInfo,
        member: Target,
        more: tuple[Path, ...] = (),
    ) -> Task:
        return Task(
            job_id,
            task_id,
            info.path,
            member,
            self._fallback_dir,
            self._options,
            source_format=info.format if info.sniffed else None,
            more_sources=more,
        )

    def _per_file(
        self, job_id: str, target: Target, files: tuple[FileInfo, ...]
    ) -> tuple[list[Task], list[TaskResult]]:
        """One task per file, and the results that need no worker (skipped, no converter)."""
        tasks: list[Task] = []
        ready: list[TaskResult] = []
        for task_id, info in enumerate(files):
            if Catalog.classify(info, target) is Verdict.SKIP:
                ready.append(TaskResult(job_id, task_id, info.path, TaskStatus.SKIPPED))
                continue
            member = self._catalog.route(target.id, info.format)
            if member is None:
                # The plan disables a slot with such a file, so this is a bug or a stale drop.
                ready.append(_no_converter(job_id, task_id, info, target))
                continue
            tasks.append(self._task(job_id, task_id, info, member))
        return tasks, ready

    def _combine(self, job_id: str, request: DropRequest) -> tuple[list[Task], list[TaskResult]]:
        """One task over every file. Too few files: nothing at all (the job is then empty)."""
        files = request.files
        if len(files) < COMBINE_MIN_FILES:
            return [], []
        first = files[0]
        member = self._catalog.route(request.target_id, first.format)
        for info in files:
            if member is None or info.format not in member.accepts:
                target = self._catalog.target(request.target_id)
                assert target is not None
                return [], [_no_converter(job_id, 0, info, target, first=first.path)]
        assert member is not None
        return [self._task(job_id, 0, first, member, tuple(f.path for f in files[1:]))], []

    # ----------------------------------------------------------------- results (GUI thread)
    def _on_task_done(self, result: TaskResult) -> None:
        self._record(result)

    def _record(self, result: TaskResult) -> None:
        job = self._jobs.get(result.job_id)
        if job is None:
            log.warning("result for an unknown job %s; dropped", result.job_id)
            return
        job.results[result.task_id] = result
        if result.status is TaskStatus.FAILED:
            log.log(
                logging.CRITICAL if not result.source_intact else logging.WARNING,
                "job %s: %s failed with %s: %s",
                result.job_id,
                result.source.name,
                result.error.value if result.error else "?",
                result.detail,
            )
        elif result.status is TaskStatus.OK and result.output is not None:
            log.info(
                "job %s: %s -> %s (%d bytes, %.0f ms%s)",
                result.job_id,
                result.source.name,
                result.output.path.name,
                result.output.size,
                result.duration_ms,
                ", fallback folder" if result.used_fallback else "",
            )
        self.job_progress.emit(result.job_id, len(job.results), job.expected)
        if job.done:
            self._finish(result.job_id)

    def _finish(self, job_id: str) -> None:
        job = self._jobs.pop(job_id)
        ordered = tuple(job.results[k] for k in sorted(job.results))
        job_result = JobResult(job_id, job.target, ordered, input_count=job.input_count)
        log.info("job %s finished: %s", job_id, job_result.outcome.value)
        self.job_finished.emit(job_result)


def _no_converter(
    job_id: str, task_id: int, info: FileInfo, target: Target, *, first: Path | None = None
) -> TaskResult:
    """A file no member of the action takes. ``first`` is a Combine's first file: the result is
    the whole task's, and ``info`` is the culprit."""
    return TaskResult(
        job_id,
        task_id,
        info.path if first is None else first,
        TaskStatus.FAILED,
        error=ErrorCode.PLUGIN_ERROR,
        detail=f"no converter of {target.id!r} takes {info.format or 'this file'}",
        culprit=None if first is None else info.path,
    )
