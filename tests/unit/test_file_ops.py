"""``engine.file_ops``: never overwrite, even in a race (phase-4 §6 row 2).

The race is simulated with a candidate generator that creates a file just before yielding its
name: another process won that name first. The "name taken at commit" case is the one that must
never end in a replace: the stranger's bytes stay, and ours get the next name. The placeholder is
held open with delete-on-close, so a killed worker leaves no empty "result" behind; that is proven
with a real child process that is terminated mid-reservation.
"""

from __future__ import annotations

import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from morphwheel.core.catalog import Target, TargetKind
from morphwheel.core.formats import FormatId
from morphwheel.core.jobs import CreatedFile
from morphwheel.core.output_policy import candidate_paths, folder_candidates
from morphwheel.engine import file_ops
from morphwheel.engine.file_ops import (
    TEMP_SUFFIX,
    EmptyOutputError,
    FolderReservation,
    NoCandidateError,
    StrayOutputError,
    abort,
    abort_dir,
    commit,
    commit_dir,
    remove_quietly,
    remove_temp,
    reserve_dir,
    reserve_unique,
)

JPEG = Target(
    "jpeg", "JPG", TargetKind.CONVERT, FormatId.JPEG, frozenset({FormatId.PNG}), "b", True
)


def names(directory: Path) -> Iterator[Path]:
    return candidate_paths(directory / "photo.png", JPEG, source_format=FormatId.PNG)


def test_reserve_claims_the_first_free_name_and_a_temp_beside_it(tmp_path: Path) -> None:
    res = reserve_unique(names(tmp_path))
    assert res.final == tmp_path / "photo.jpg"
    assert res.held
    assert res.final.exists()
    assert res.final.stat().st_size == 0
    assert res.temp.parent == tmp_path
    assert res.temp.name.startswith("photo.jpg.")
    assert res.temp.name.endswith(TEMP_SUFFIX)
    second = reserve_unique(names(tmp_path))
    assert second.final == tmp_path / "photo (1).jpg"  # the placeholder holds the name
    abort(res)
    abort(second)


def test_commit_gives_the_temp_the_final_name_and_reports_the_file(tmp_path: Path) -> None:
    res = reserve_unique(names(tmp_path))
    res.temp.write_bytes(b"jpeg bytes")
    created = commit(res, source=tmp_path / "photo.png")
    assert created.path == tmp_path / "photo.jpg"
    assert created.size == 10
    assert created.source == tmp_path / "photo.png"
    assert created.path.read_bytes() == b"jpeg bytes"
    assert not res.held
    assert sorted(p.name for p in tmp_path.iterdir()) == ["photo.jpg"]


def test_race_another_process_takes_the_name_first(tmp_path: Path) -> None:
    def racing() -> Iterator[Path]:
        for candidate in names(tmp_path):
            if candidate.name == "photo.jpg":
                candidate.write_bytes(b"theirs")  # created between our check and our claim
            yield candidate

    res = reserve_unique(racing())
    assert res.final == tmp_path / "photo (1).jpg"
    assert (tmp_path / "photo.jpg").read_bytes() == b"theirs"
    abort(res)


def test_commit_never_replaces_a_stranger_who_took_the_name(tmp_path: Path) -> None:
    """Between the placeholder's close and the rename, someone creates ``photo.jpg``."""
    res = reserve_unique(names(tmp_path))
    res.temp.write_bytes(b"ours")
    res.release()  # the placeholder is gone now
    (tmp_path / "photo.jpg").write_bytes(b"a stranger's file")
    created = commit(res, source=tmp_path / "photo.png")
    assert created.path == tmp_path / "photo (1).jpg"
    assert (tmp_path / "photo.jpg").read_bytes() == b"a stranger's file"
    assert created.path.read_bytes() == b"ours"


def test_commit_refuses_an_empty_output(tmp_path: Path) -> None:
    res = reserve_unique(names(tmp_path))
    with pytest.raises(EmptyOutputError):
        commit(res, source=tmp_path / "photo.png")
    assert list(tmp_path.iterdir()) == []


def test_commit_fails_cleanly_when_the_temp_is_gone(tmp_path: Path) -> None:
    res = reserve_unique(names(tmp_path))
    res.temp.unlink()
    with pytest.raises(FileNotFoundError):
        commit(res, source=tmp_path / "photo.png")
    assert list(tmp_path.iterdir()) == []  # the placeholder went with its handle


def test_commit_runs_out_of_names(tmp_path: Path) -> None:
    res = reserve_unique(names(tmp_path))
    res.temp.write_bytes(b"ours")
    res.release()
    (tmp_path / "photo.jpg").write_bytes(b"x")
    res._more = iter(())  # no names left after the first
    with pytest.raises(NoCandidateError):
        commit(res, source=tmp_path / "photo.png")
    assert sorted(p.name for p in tmp_path.iterdir()) == ["photo.jpg"]


def test_abort_leaves_nothing_and_tolerates_missing_files(tmp_path: Path) -> None:
    res = reserve_unique(names(tmp_path))
    res.temp.write_bytes(b"partial")
    abort(res)
    assert list(tmp_path.iterdir()) == []
    abort(res)  # idempotent
    remove_quietly(tmp_path / "never-there")


def test_no_candidate_left() -> None:
    with pytest.raises(NoCandidateError):
        reserve_unique(iter(()))


def test_missing_directory_raises_a_plain_oserror(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        reserve_unique(names(tmp_path / "nope"))


CHILD = """
import sys, time
from pathlib import Path
from morphwheel.engine.file_ops import reserve_unique
d = Path(sys.argv[1])
res = reserve_unique([d / "photo.jpg"])
res.temp.write_bytes(b"half")
print("reserved", flush=True)
time.sleep(60)
"""


def test_a_killed_worker_leaves_no_placeholder(tmp_path: Path) -> None:
    """The placeholder is delete-on-close: TerminateProcess removes it. The temp is swept later."""
    proc = subprocess.Popen(
        [sys.executable, "-c", CHILD, str(tmp_path)],
        stdout=subprocess.PIPE,
        text=True,
        cwd=str(Path(__file__).resolve().parents[2] / "src"),
    )
    try:
        assert proc.stdout is not None
        assert proc.stdout.readline().strip() == "reserved"
        assert (tmp_path / "photo.jpg").exists()
        proc.kill()
        proc.wait(10)
    finally:
        if proc.poll() is None:
            proc.kill()
    deadline = time.monotonic() + 5.0  # a scanner may hold the dying handle open for a moment
    while (tmp_path / "photo.jpg").exists() and time.monotonic() < deadline:
        time.sleep(0.02)
    left = sorted(p.name for p in tmp_path.iterdir())
    assert "photo.jpg" not in left
    assert len(left) == 1
    assert left[0].endswith(TEMP_SUFFIX)
    remove_quietly(tmp_path / left[0])  # what the pool does after a kill
    assert list(tmp_path.iterdir()) == []


def test_read_only_directory_refuses_a_reservation(read_only_dir: Path) -> None:
    with pytest.raises(PermissionError):
        reserve_unique(names(read_only_dir))


# --------------------------------------------------------------------------- S16: a folder of files

PAGES = Target(
    "pages", "JPG", TargetKind.CONVERT, FormatId.JPEG, frozenset({FormatId.PDF}), "b", fanout=True
)


def reserve_pages(directory: Path) -> FolderReservation:
    return reserve_dir(folder_candidates(directory / "report.pdf"))


def commit_pages(res: FolderReservation, directory: Path) -> CreatedFile:
    source = directory / "report.pdf"
    return commit_dir(
        res,
        source=source,
        file_candidates=candidate_paths(source, PAGES, source_format=FormatId.PDF),
        extension=".jpg",
    )


def fill(res: FolderReservation, count: int) -> None:
    for n in range(1, count + 1):
        res.next_file().write_bytes(b"page %d" % n)


def tree(directory: Path) -> list[str]:
    return sorted(str(p.relative_to(directory)).replace("\\", "/") for p in directory.rglob("*"))


def test_the_temp_folder_is_beside_the_output_and_holds_the_files(tmp_path: Path) -> None:
    res = reserve_pages(tmp_path)
    assert res.temp.parent == tmp_path
    assert res.temp.is_dir()
    assert res.temp.name.startswith("report.")
    assert res.temp.name.endswith(TEMP_SUFFIX)
    first, second = res.next_file(), res.next_file()
    assert first != second
    assert first.parent == second.parent == res.temp
    assert first.stat().st_size == 0  # it exists and is empty, as the API promises
    assert res.files == [first, second]
    assert not (tmp_path / "report").exists()  # nothing is claimed before the commit
    abort_dir(res)
    assert tree(tmp_path) == []


def test_several_files_become_a_folder_of_pages(tmp_path: Path) -> None:
    res = reserve_pages(tmp_path)
    fill(res, 3)
    created = commit_pages(res, tmp_path)
    assert tree(tmp_path) == [
        "report",
        "report/page 001.jpg",
        "report/page 002.jpg",
        "report/page 003.jpg",
    ]
    assert created.path == tmp_path / "report"
    assert created.is_folder
    assert [m.path.name for m in created.members] == [
        "page 001.jpg",
        "page 002.jpg",
        "page 003.jpg",
    ]
    assert [m.path.read_bytes() for m in created.members] == [b"page 1", b"page 2", b"page 3"]
    assert created.size == sum(m.size for m in created.members) == 18
    assert all(m.source == tmp_path / "report.pdf" and m.file_id for m in created.members)
    for member in created.members:  # what Undo compares against
        st = member.path.stat()
        assert (member.size, member.mtime_ns, member.file_id) == (
            st.st_size,
            st.st_mtime_ns,
            st.st_ino,
        )


def test_one_file_becomes_a_plain_file_and_no_folder(tmp_path: Path) -> None:
    res = reserve_pages(tmp_path)
    fill(res, 1)
    created = commit_pages(res, tmp_path)
    assert tree(tmp_path) == ["report.jpg"]
    assert created.path == tmp_path / "report.jpg"
    assert not created.is_folder
    assert created.path.read_bytes() == b"page 1"


def test_a_folder_never_merges_into_one_that_is_there(tmp_path: Path) -> None:
    """Negative control for "never replace": the user's folder and file keep their content."""
    theirs = tmp_path / "report"
    theirs.mkdir()
    (theirs / "page 001.jpg").write_bytes(b"theirs")
    (tmp_path / "report (1)").write_bytes(b"a file with the next name")
    res = reserve_pages(tmp_path)
    fill(res, 2)
    created = commit_pages(res, tmp_path)
    assert created.path == tmp_path / "report (2)"
    assert (theirs / "page 001.jpg").read_bytes() == b"theirs"
    assert sorted(p.name for p in theirs.iterdir()) == ["page 001.jpg"]
    assert (tmp_path / "report (1)").read_bytes() == b"a file with the next name"


def test_an_empty_folder_with_the_name_is_not_taken_over(tmp_path: Path) -> None:
    (tmp_path / "report").mkdir()  # empty: a rename that replaced would succeed on POSIX
    res = reserve_pages(tmp_path)
    fill(res, 2)
    assert commit_pages(res, tmp_path).path == tmp_path / "report (1)"
    assert list((tmp_path / "report").iterdir()) == []


def test_the_single_file_never_replaces_one_that_is_there(tmp_path: Path) -> None:
    (tmp_path / "report.jpg").write_bytes(b"theirs")
    res = reserve_pages(tmp_path)
    fill(res, 1)
    created = commit_pages(res, tmp_path)
    assert created.path == tmp_path / "report (1).jpg"
    assert (tmp_path / "report.jpg").read_bytes() == b"theirs"
    assert tree(tmp_path) == ["report (1).jpg", "report.jpg"]


@pytest.mark.parametrize("sizes", [[], [0], [5, 0, 5]])
def test_no_output_or_an_empty_one_fails_and_leaves_nothing(
    tmp_path: Path, sizes: list[int]
) -> None:
    res = reserve_pages(tmp_path)
    for size in sizes:
        res.next_file().write_bytes(b"x" * size)
    with pytest.raises(EmptyOutputError):
        commit_pages(res, tmp_path)
    assert tree(tmp_path) == []


def test_folder_names_run_out(tmp_path: Path) -> None:
    (tmp_path / "report").mkdir()
    res = reserve_dir([tmp_path / "report"])
    fill(res, 2)
    with pytest.raises(NoCandidateError):
        commit_dir(res, source=tmp_path / "report.pdf", file_candidates=[], extension=".jpg")
    assert tree(tmp_path) == ["report"]
    with pytest.raises(NoCandidateError):
        reserve_dir([])


def test_a_folder_commit_waits_for_a_scanner_to_let_go(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A handle on a new file (antivirus, the indexer) blocks the folder's rename for a moment."""
    res = reserve_pages(tmp_path)
    fill(res, 2)
    held = res.files[0].open("rb")  # Python's open grants no delete sharing: the rename waits
    timer = threading.Timer(0.3, held.close)
    timer.start()
    try:
        created = commit_pages(res, tmp_path)
    finally:
        timer.cancel()
        held.close()
    assert created.path == tmp_path / "report"
    assert len(created.members) == 2


def test_a_folder_commit_gives_up_cleanly_when_the_handle_stays(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(file_ops, "FOLDER_RENAME_WAIT_S", 0.2)
    res = reserve_pages(tmp_path)
    fill(res, 2)
    monkeypatch.setattr(file_ops, "REMOVE_WAIT_S", 0.2)
    with res.files[0].open("rb") as held, pytest.raises(PermissionError):
        # A held file can't get its page name, nor can its folder be renamed: a write failure.
        commit_pages(res, tmp_path)
    assert held.closed
    assert not (tmp_path / "report").exists()
    assert "can't remove the temp" in caplog.text  # the leftover is explained in the log
    # Only the held file kept its folder there: the other page was removed, not stranded.
    assert tree(tmp_path) == [res.temp.name, f"{res.temp.name}/{res.files[0].name}"]
    remove_temp(res.temp)  # the handle is gone now: the sweep finishes the job
    assert tree(tmp_path) == []


def test_remove_temp_only_removes_what_is_ours(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    # A folder without the suffix is refused, whatever is in it.
    users = tmp_path / "Holiday"
    users.mkdir()
    (users / "photo.jpg").write_bytes(b"theirs")
    remove_temp(users)
    assert (users / "photo.jpg").read_bytes() == b"theirs"
    assert "not a temp folder" in caplog.text

    # A temp folder: the files directly inside go; a subfolder stops the rmdir and stays whole.
    temp = tmp_path / f"report.1234abcd{TEMP_SUFFIX}"
    (temp / "sub").mkdir(parents=True)
    (temp / "sub" / "deep.jpg").write_bytes(b"not ours to judge")
    (temp / "000001.mwtmp").write_bytes(b"ours")
    remove_temp(temp)
    assert tree(temp) == ["sub", "sub/deep.jpg"]

    # The ordinary cases: a temp file, a clean temp folder, and something already gone.
    single = tmp_path / f"photo.jpg.1234abcd{TEMP_SUFFIX}"
    single.write_bytes(b"half")
    remove_temp(single)
    assert not single.exists()
    clean = tmp_path / f"clean.1234abcd{TEMP_SUFFIX}"
    clean.mkdir()
    (clean / "page 001.jpg").write_bytes(b"ours")
    remove_temp(clean)
    assert not clean.exists()
    remove_temp(clean)  # never raises


def test_remove_temp_does_not_follow_a_link_out_of_the_temp_folder(tmp_path: Path) -> None:
    outside = tmp_path / "outside.jpg"
    outside.write_bytes(b"theirs")
    temp = tmp_path / f"report.1234abcd{TEMP_SUFFIX}"
    temp.mkdir()
    try:
        (temp / "link.jpg").symlink_to(outside)
    except OSError:
        pytest.skip("creating a symlink needs a privilege this session doesn't have")
    remove_temp(temp)
    assert outside.read_bytes() == b"theirs"


def test_read_only_directory_refuses_a_folder_reservation(read_only_dir: Path) -> None:
    with pytest.raises(PermissionError):
        reserve_pages(read_only_dir)


def test_a_file_that_was_not_asked_for_fails_the_commit(tmp_path: Path) -> None:
    """A scratch or lock file would end up among the pages, or keep the temp folder there."""
    for count in (1, 3):
        res = reserve_pages(tmp_path)
        fill(res, count)
        (res.temp / "~$scratch.bin").write_bytes(b"not an output")
        with pytest.raises(StrayOutputError):
            commit_pages(res, tmp_path)
        assert tree(tmp_path) == []  # the temp folder went, the stray file with it


def test_remove_temp_refuses_a_junction_named_like_a_temp(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """A junction is a folder to ``is_dir`` and not a symlink: what it points at is not ours."""
    import _winapi

    victim = tmp_path / "Holiday"
    victim.mkdir()
    (victim / "precious.jpg").write_bytes(b"theirs")
    junction = tmp_path / f"report.1234abcd{TEMP_SUFFIX}"
    _winapi.CreateJunction(str(victim), str(junction))
    try:
        remove_temp(junction)
        assert (victim / "precious.jpg").read_bytes() == b"theirs"
        assert "it is a link" in caplog.text
    finally:
        junction.rmdir()  # removes the junction itself, never its target
    assert (victim / "precious.jpg").read_bytes() == b"theirs"


def test_a_folder_of_pages_is_described_before_it_gets_its_name(tmp_path: Path) -> None:
    """Nothing can fail after the rename: a result with the folder in place is never FAILED."""
    res = reserve_dir(folder_candidates(tmp_path / "scan .pdf"))
    fill(res, 2)
    created = commit_dir(res, source=tmp_path / "scan .pdf", file_candidates=[], extension=".jpg")
    assert created.path == tmp_path / "scan"
    assert tree(tmp_path) == ["scan", "scan/page 001.jpg", "scan/page 002.jpg"]
    for member in created.members:
        st = member.path.stat()
        assert (member.size, member.mtime_ns, member.file_id) == (
            st.st_size,
            st.st_mtime_ns,
            st.st_ino,
        )
    assert created.file_id == created.path.stat().st_ino
