"""Several inputs, several outputs (S16): the worker's sequence and the pool's guards.

A fixture plugin written against API 0.2 (``tests/fixtures/plugins/many``) joins files and
splits one. What must hold is what holds for one file: every source is fingerprinted before and
after, nothing is ever replaced, and a failure or a kill leaves nothing beside the source. A
plugin written for API 0.1 (``echo``) runs unchanged beside it.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from morphwheel.core.errors import ErrorCode
from morphwheel.core.formats import FormatId
from morphwheel.core.jobs import Task, TaskResult, TaskStatus
from morphwheel.engine import worker_pool
from morphwheel.engine.worker_main import Progress, Reserved, run_task
from morphwheel.engine.worker_pool import WorkerPool
from morphwheel.plugins.loader import ConverterCache, PluginSpec
from morphwheel.plugins.manifest import MANIFEST_NAME, load_manifest

from .conftest import Collector, plugin_dir

pytestmark = pytest.mark.integration

TARGETS = {}
SPECS: dict[str, PluginSpec] = {}
for _name in ("many", "echo"):
    _m = load_manifest(plugin_dir(_name) / MANIFEST_NAME, is_builtin=False)
    SPECS[_m.plugin.id] = PluginSpec(_m.plugin.id, _m.plugin.entry, _m.directory)
    TARGETS.update({t.id: t for t in _m.targets})
JOIN, SPLIT, ECHO = "test.many:join", "test.many:split", "test.echo:copy"


def write(folder: Path, name: str, text: str) -> Path:
    folder.mkdir(exist_ok=True)
    path = folder / name
    path.write_bytes(text.encode("ascii"))
    return path


def task(target: str, first: Path, *more: Path, fallback: Path | None = None) -> Task:
    return Task(
        "job",
        1,
        first,
        TARGETS[target],
        fallback or first.parent.parent / "fallback",
        source_format=FormatId.JPEG,
        more_sources=more,
    )


def run(t: Task, sent: list[object] | None = None) -> TaskResult:
    return run_task(t, ConverterCache(), SPECS, send=sent.append if sent is not None else None)


def tree(folder: Path) -> list[str]:
    return sorted(str(p.relative_to(folder)).replace("\\", "/") for p in folder.rglob("*"))


# --------------------------------------------------------------------------- several inputs
def test_combine_reads_every_file_in_order_into_one_output(tmp_path: Path) -> None:
    d = tmp_path / "d"
    b, a, c = write(d, "b.jpg", "bee"), write(d, "a.jpg", "ay"), write(d, "c.jpg", "sea")
    result = run(task(JOIN, b, a, c))
    assert result.status is TaskStatus.OK, result.detail
    assert result.output is not None
    assert result.output.path == d / "b (combined).png"  # named after the first, beside it
    assert result.output.path.read_bytes() == b"bee|ay|sea"  # the task's order, not the names'
    assert not result.output.is_folder
    assert result.source == b
    assert result.culprit is None
    assert tree(d) == ["a.jpg", "b (combined).png", "b.jpg", "c.jpg"]
    assert (a.read_bytes(), b.read_bytes(), c.read_bytes()) == (b"ay", b"bee", b"sea")


def test_combine_never_replaces_an_earlier_result(tmp_path: Path) -> None:
    d = tmp_path / "d"
    a, b = write(d, "a.jpg", "one"), write(d, "b.jpg", "two")
    write(d, "a (combined).png", "an earlier result")
    result = run(task(JOIN, a, b))
    assert result.output is not None
    assert result.output.path == d / "a (combined) (1).png"
    assert (d / "a (combined).png").read_bytes() == b"an earlier result"


def test_a_source_changed_during_a_combine_is_caught_and_named(tmp_path: Path) -> None:
    """The integrity guard covers every input, not only the first."""
    d = tmp_path / "d"
    a, b, c = write(d, "a.jpg", "one"), write(d, "b.jpg", "TAMPER me"), write(d, "c.jpg", "x")
    result = run(task(JOIN, a, b, c))
    assert result.status is TaskStatus.FAILED
    assert result.error is ErrorCode.SOURCE_CHANGED
    assert not result.source_intact  # the critical alert
    assert result.culprit == b
    assert result.source == a
    assert tree(d) == ["a.jpg", "b.jpg", "c.jpg"]  # the output was discarded


def test_a_protected_input_fails_the_combine_and_is_named(tmp_path: Path) -> None:
    d = tmp_path / "d"
    a, b = write(d, "a.jpg", "one"), write(d, "b.jpg", "LOCKED")
    result = run(task(JOIN, a, b))
    assert result.error is ErrorCode.PASSWORD_PROTECTED
    assert result.source_intact
    assert result.culprit == b
    assert result.detail == "needs a password"
    assert tree(d) == ["a.jpg", "b.jpg"]


def test_an_input_that_cannot_be_read_fails_the_combine_before_anything_is_made(
    tmp_path: Path,
) -> None:
    d = tmp_path / "d"
    a = write(d, "a.jpg", "one")
    sent: list[object] = []
    result = run(task(JOIN, a, d / "gone.jpg"), sent)
    assert result.error is ErrorCode.UNREADABLE
    assert result.culprit == d / "gone.jpg"
    assert sent == []  # no temp was reserved
    assert tree(d) == ["a.jpg"]


def test_a_single_input_failure_names_no_culprit(tmp_path: Path) -> None:
    """One input: ``source`` says it already, and results stay as they were before S16."""
    d = tmp_path / "d"
    result = run(task(JOIN, write(d, "a.jpg", "LOCKED")))
    assert result.error is ErrorCode.PASSWORD_PROTECTED
    assert result.culprit is None


def test_combine_goes_to_the_fallback_folder_when_the_firsts_folder_is_read_only(
    tmp_path: Path, lock_directory: Callable[[Path], None]
) -> None:
    locked = tmp_path / "locked"
    a = write(locked, "a.jpg", "one")
    lock_directory(locked)
    b = write(tmp_path / "other", "b.jpg", "two")
    fallback = tmp_path / "Downloads" / "Morphwheel"
    result = run(task(JOIN, a, b, fallback=fallback))
    assert result.status is TaskStatus.OK, result.detail
    assert result.used_fallback
    assert result.output is not None
    assert result.output.path == fallback / "a (combined).png"
    assert tree(locked) == ["a.jpg"]


# --------------------------------------------------------------------------- several outputs
def test_several_outputs_become_a_folder_of_pages(tmp_path: Path) -> None:
    d = tmp_path / "d"
    src = write(d, "report.jpg", "3")
    sent: list[object] = []
    result = run(task(SPLIT, src), sent)
    assert result.status is TaskStatus.OK, result.detail
    created = result.output
    assert created is not None
    assert created.is_folder
    assert created.path == d / "report"
    assert tree(d) == [
        "report",
        "report.jpg",
        "report/page 001.png",
        "report/page 002.png",
        "report/page 003.png",
    ]
    assert [m.path.read_bytes() for m in created.members] == [b"page 1", b"page 2", b"page 3"]
    reserved = [m for m in sent if isinstance(m, Reserved)]
    assert len(reserved) == 1
    assert reserved[0].temp.parent == d  # the pool can sweep it: the temp folder, not a file
    assert reserved[0].temp.name.endswith(".mwtmp")
    assert [m.fraction for m in sent if isinstance(m, Progress)][-1] == 1.0
    assert src.read_bytes() == b"3"


def test_one_output_becomes_a_plain_file(tmp_path: Path) -> None:
    d = tmp_path / "d"
    result = run(task(SPLIT, write(d, "report.jpg", "1")))
    assert result.output is not None
    assert not result.output.is_folder
    assert result.output.path == d / "report.png"
    assert tree(d) == ["report.jpg", "report.png"]


def test_output_path_alone_serves_a_fanout_target_that_has_one_output(tmp_path: Path) -> None:
    d = tmp_path / "d"
    result = run(task(SPLIT, write(d, "report.jpg", "1 single")))
    assert result.output is not None
    assert result.output.path.read_bytes() == b"page 1 again"  # the same temp both times
    assert tree(d) == ["report.jpg", "report.png"]


@pytest.mark.parametrize("text", ["0", "3 empty"])
def test_no_output_or_an_empty_one_fails_and_leaves_nothing(tmp_path: Path, text: str) -> None:
    d = tmp_path / "d"
    result = run(task(SPLIT, write(d, "report.jpg", text)))
    assert result.status is TaskStatus.FAILED
    assert result.error is ErrorCode.PLUGIN_ERROR
    assert "no output" in (result.detail or "")
    assert tree(d) == ["report.jpg"]


def test_a_folder_of_pages_never_merges_into_the_users_folder(tmp_path: Path) -> None:
    d = tmp_path / "d"
    src = write(d, "report.jpg", "2")
    write(d / "report", "page 001.png", "theirs")
    result = run(task(SPLIT, src))
    assert result.output is not None
    assert result.output.path == d / "report (1)"
    assert tree(d / "report") == ["page 001.png"]
    assert (d / "report" / "page 001.png").read_bytes() == b"theirs"


@pytest.mark.parametrize(("text", "expected"), [("2", "report"), ("1", "report.png")])
def test_pages_go_to_the_fallback_folder_when_the_sources_folder_is_read_only(
    tmp_path: Path, lock_directory: Callable[[Path], None], text: str, expected: str
) -> None:
    """The fixture's folder refuses new files and allows subfolders: the temp folder could be
    made there, and its one output could then never get out. The file probe prevents that."""
    locked = tmp_path / "locked"
    src = write(locked, "report.jpg", text)
    lock_directory(locked)
    fallback = tmp_path / "Downloads" / "Morphwheel"
    result = run(task(SPLIT, src, fallback=fallback))
    assert result.status is TaskStatus.OK, result.detail
    assert result.used_fallback
    assert result.output is not None
    assert result.output.path == fallback / expected
    assert tree(locked) == ["report.jpg"]  # no temp folder was left in the locked one


def test_a_one_output_target_has_no_next_output(tmp_path: Path) -> None:
    """``next_output`` is for fanout targets; a 0.1-style target has exactly one output."""
    from morphwheel.engine.worker_main import _Context

    src = write(tmp_path / "d", "a.jpg", "x")
    ctx = _Context(task(ECHO, src), tmp_path / "out.tmp", None)
    assert ctx.input_paths == (src,)
    assert ctx.output_path == tmp_path / "out.tmp"
    with pytest.raises(RuntimeError, match="one output"):
        ctx.next_output()


def test_a_plugin_written_for_api_0_1_runs_unchanged(tmp_path: Path) -> None:
    d = tmp_path / "d"
    result = run(task(ECHO, write(d, "a.jpg", "bytes")))
    assert result.status is TaskStatus.OK, result.detail
    assert result.output is not None
    assert result.output.path == d / "a.png"
    assert result.output.path.read_bytes() == b"bytes"


# --------------------------------------------------------------------------- the pool
@pytest.fixture
def pool() -> Iterator[tuple[WorkerPool, Collector]]:
    collector = Collector()
    p = WorkerPool(
        size=1,
        task_timeout_s=1.0,
        plugins=list(SPECS.values()),
        on_progress=collector.progress.append,
        on_log=collector.records.append,
    )
    p.start()
    p.wait_ready()
    try:
        yield p, collector
    finally:
        p.shutdown()


def test_a_kill_mid_fanout_leaves_no_temp_folder(
    pool: tuple[WorkerPool, Collector], tmp_path: Path
) -> None:
    p, c = pool
    d = tmp_path / "d"
    src = write(d, "report.jpg", "3 sleep")  # three pages written, then it never returns
    c.expect(1)
    p.run(task(SPLIT, src), c.done)
    (result,) = c.wait()
    assert result.error is ErrorCode.TIMEOUT
    assert tree(d) == ["report.jpg"]  # the temp folder and its three files were swept


def test_progress_keeps_a_long_conversion_alive(
    pool: tuple[WorkerPool, Collector], tmp_path: Path
) -> None:
    """Six pages of 0.3 s each is longer than the 1 s timeout, and it is alive throughout."""
    p, c = pool
    d = tmp_path / "d"
    c.expect(1)
    p.run(task(SPLIT, write(d, "report.jpg", "6 slow")), c.done)
    (result,) = c.wait()
    assert result.status is TaskStatus.OK, result.detail
    assert result.duration_ms > 1000
    assert len(tree(d / "report")) == 6


def test_a_silent_conversion_of_the_same_length_times_out(
    pool: tuple[WorkerPool, Collector], tmp_path: Path
) -> None:
    """Negative control for the test above: the same work without progress is stopped."""
    p, c = pool
    d = tmp_path / "d"
    c.expect(1)
    p.run(task(SPLIT, write(d, "report.jpg", "6 quiet")), c.done)
    (result,) = c.wait()
    assert result.error is ErrorCode.TIMEOUT
    assert tree(d) == ["report.jpg"]


def test_progress_cannot_keep_a_conversion_alive_for_ever(
    pool: tuple[WorkerPool, Collector], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(worker_pool, "PROGRESS_TIMEOUT_FACTOR", 2)  # 2 s in all
    p, c = pool
    d = tmp_path / "d"
    c.expect(1)
    p.run(task(SPLIT, write(d, "report.jpg", "40 slow")), c.done)  # 12 s of steady progress
    (result,) = c.wait()
    assert result.error is ErrorCode.TIMEOUT
    assert "stopped after 2 s" in (result.detail or "")
    assert tree(d) == ["report.jpg"]


def test_a_source_whose_name_ends_with_a_space_gets_a_folder_and_a_result(tmp_path: Path) -> None:
    """Windows would name the folder "scan" whatever is asked for; the result must say so."""
    d = tmp_path / "d"
    result = run(task(SPLIT, write(d, "scan .jpg", "2")))
    assert result.status is TaskStatus.OK, result.detail
    assert result.output is not None
    assert result.output.path == d / "scan"
    assert tree(d) == ["scan", "scan .jpg", "scan/page 001.png", "scan/page 002.png"]


@pytest.mark.parametrize("text", ["1 stray", "3 stray"])
def test_a_converter_that_leaves_a_scratch_file_fails_and_leaves_nothing(
    tmp_path: Path, text: str
) -> None:
    d = tmp_path / "d"
    result = run(task(SPLIT, write(d, "report.jpg", text)))
    assert result.error is ErrorCode.PLUGIN_ERROR
    assert "didn't ask for" in (result.detail or "")
    assert tree(d) == ["report.jpg"]


def test_a_combine_goes_through_a_real_worker(
    pool: tuple[WorkerPool, Collector], tmp_path: Path
) -> None:
    """The task crosses the process boundary with all its sources."""
    p, c = pool
    d = tmp_path / "d"
    a, b, x = write(d, "a.jpg", "one"), write(d, "b.jpg", "two"), write(d, "c.jpg", "LOCKED")
    c.expect(1)
    p.run(task(JOIN, a, b), c.done)
    (ok,) = c.wait()
    assert ok.status is TaskStatus.OK, ok.detail
    assert ok.output is not None
    assert ok.output.path.read_bytes() == b"one|two"
    c.expect(2)
    p.run(task(JOIN, a, b, x), c.done)
    failed = c.wait()[1]
    assert failed.error is ErrorCode.PASSWORD_PROTECTED
    assert failed.culprit == x
