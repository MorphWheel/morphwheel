"""``engine.undo`` (D5): only recorded paths, only unchanged files, one shot per job.

Traceability (phase-4 §6): "limited Undo, session only": a changed file is refused (unit); the
Recycle Bin itself is a manual check.
"""

from __future__ import annotations

import os
from pathlib import Path

from morphwheel.core.jobs import CreatedFile
from morphwheel.engine.undo import UndoRegistry, UndoStatus


class FakeBin:
    def __init__(self, refuse: set[str] = frozenset()) -> None:  # type: ignore[assignment]
        self.recycled: list[Path] = []
        self.refuse = refuse

    def __call__(self, path: Path) -> bool:
        if path.name in self.refuse:
            return False
        path.unlink()
        self.recycled.append(path)
        return True


def created(path: Path, source: Path) -> CreatedFile:
    st = path.stat()
    return CreatedFile(path, st.st_size, st.st_mtime_ns, source, st.st_ino)


def test_undo_recycles_only_the_recorded_unchanged_files(tmp_path: Path) -> None:
    src = tmp_path / "photo.png"
    src.write_bytes(b"source")
    good = tmp_path / "photo.jpg"
    good.write_bytes(b"jpeg")
    edited = tmp_path / "photo (1).jpg"
    edited.write_bytes(b"jpeg")
    gone = tmp_path / "photo (2).jpg"
    gone.write_bytes(b"jpeg")
    files = [created(good, src), created(edited, src), created(gone, src)]
    edited.write_bytes(b"edited by the user")
    gone.unlink()
    bin_ = FakeBin()
    registry = UndoRegistry(bin_)
    registry.record("j1", files)
    assert registry.can_undo("j1")

    outcome = registry.undo("j1")
    assert [i.status for i in outcome.items] == [
        UndoStatus.RECYCLED,
        UndoStatus.CHANGED,
        UndoStatus.MISSING,
    ]
    assert outcome.recycled == (good,)
    assert not outcome.complete
    assert bin_.recycled == [good]
    assert edited.read_bytes() == b"edited by the user"
    assert src.read_bytes() == b"source"  # never touched
    assert not registry.can_undo("j1")  # one shot
    assert registry.undo("j1").items[0].status is UndoStatus.UNKNOWN_JOB


def test_touch_alone_counts_as_changed(tmp_path: Path) -> None:
    src = tmp_path / "a.png"
    src.write_bytes(b"s")
    out = tmp_path / "a.jpg"
    out.write_bytes(b"o")
    file = created(out, src)
    st = out.stat()
    os.utime(out, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))
    registry = UndoRegistry(FakeBin())
    registry.record("j", [file])
    assert registry.undo("j").items[0].status is UndoStatus.CHANGED
    assert out.exists()


def test_replaced_file_with_the_same_size_and_time_is_changed(tmp_path: Path) -> None:
    src = tmp_path / "a.png"
    src.write_bytes(b"s")
    out = tmp_path / "a.jpg"
    out.write_bytes(b"o")
    file = created(out, src)
    st = out.stat()
    out.unlink()
    out.write_bytes(b"x")  # same size, and the timestamp put back
    os.utime(out, ns=(st.st_atime_ns, st.st_mtime_ns))
    registry = UndoRegistry(FakeBin())
    registry.record("j", [file])
    assert registry.undo("j").items[0].status is UndoStatus.CHANGED
    assert out.exists()


def test_refusals_and_errors_leave_the_file(tmp_path: Path) -> None:
    src = tmp_path / "a.png"
    src.write_bytes(b"s")
    out = tmp_path / "a.jpg"
    out.write_bytes(b"o")
    registry = UndoRegistry(FakeBin(refuse={"a.jpg"}))
    registry.record("j", [created(out, src)])
    assert registry.undo("j").items[0].status is UndoStatus.REFUSED
    assert out.exists()

    def boom(path: Path) -> bool:
        raise OSError("shell says no")

    registry = UndoRegistry(boom)
    registry.record("j", [created(out, src)])
    assert registry.undo("j").items[0].status is UndoStatus.REFUSED
    assert out.exists()


def test_a_source_path_is_never_recycled(tmp_path: Path) -> None:
    src = tmp_path / "a.png"
    src.write_bytes(b"s")
    bin_ = FakeBin()
    registry = UndoRegistry(bin_)
    registry.record("j", [created(src, src)])  # a corrupt record: output == source
    assert registry.undo("j").items[0].status is UndoStatus.REFUSED
    assert src.exists()
    assert bin_.recycled == []


def test_jobs_without_outputs_are_not_kept() -> None:
    registry = UndoRegistry(FakeBin())
    registry.record("empty", [])
    assert not registry.can_undo("empty")
    outcome = registry.undo("empty")
    assert outcome.items[0].status is UndoStatus.UNKNOWN_JOB
    assert not outcome.complete


# --------------------------------------------------------------------------- S16: a folder of pages
def pages(tmp_path: Path, count: int = 3) -> tuple[CreatedFile, Path]:
    """A folder as ``file_ops.commit_dir`` reports it, and the source it came from."""
    src = tmp_path / "report.pdf"
    src.write_bytes(b"source")
    folder = tmp_path / "report"
    folder.mkdir()
    members = []
    for n in range(1, count + 1):
        page = folder / f"page 00{n}.jpg"
        page.write_bytes(b"page %d" % n)
        members.append(created(page, src))
    st = folder.stat()
    total = sum(m.size for m in members)
    return CreatedFile(folder, total, st.st_mtime_ns, src, st.st_ino, tuple(members)), src


def undo_one(folder: CreatedFile, bin_: FakeBin) -> UndoStatus:
    registry = UndoRegistry(bin_)
    registry.record("j", [folder])
    outcome = registry.undo("j")
    assert [i.path for i in outcome.items] == [folder.path]  # one item: the folder
    return outcome.items[0].status


def test_a_folder_is_undone_file_by_file_and_then_removed(tmp_path: Path) -> None:
    folder, src = pages(tmp_path)
    bin_ = FakeBin()
    assert undo_one(folder, bin_) is UndoStatus.RECYCLED
    assert bin_.recycled == [m.path for m in folder.members]  # files only, never the folder
    assert not folder.path.exists()
    assert src.read_bytes() == b"source"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["report.pdf"]


def test_a_file_the_user_added_keeps_the_whole_folder(tmp_path: Path) -> None:
    """Negative control for the exact-membership rule: nothing at all is touched."""
    folder, _ = pages(tmp_path)
    (folder.path / "notes.txt").write_bytes(b"the user's")
    bin_ = FakeBin()
    assert undo_one(folder, bin_) is UndoStatus.CHANGED
    assert bin_.recycled == []
    assert sorted(p.name for p in folder.path.iterdir()) == [
        "notes.txt",
        "page 001.jpg",
        "page 002.jpg",
        "page 003.jpg",
    ]


def test_a_subfolder_the_user_added_keeps_the_whole_folder(tmp_path: Path) -> None:
    folder, _ = pages(tmp_path)
    (folder.path / "keep").mkdir()
    (folder.path / "keep" / "deep.txt").write_bytes(b"the user's")
    bin_ = FakeBin()
    assert undo_one(folder, bin_) is UndoStatus.CHANGED
    assert bin_.recycled == []
    assert (folder.path / "keep" / "deep.txt").read_bytes() == b"the user's"


def test_an_edited_removed_or_renamed_page_keeps_the_whole_folder(tmp_path: Path) -> None:
    for change in ("edit", "remove", "rename"):
        root = tmp_path / change
        root.mkdir()
        folder, _ = pages(root)
        page = folder.members[1].path
        if change == "edit":
            page.write_bytes(b"edited by the user")
        elif change == "remove":
            page.unlink()
        else:
            page.rename(page.with_name("cover.jpg"))
        bin_ = FakeBin()
        assert undo_one(folder, bin_) is UndoStatus.CHANGED, change
        assert bin_.recycled == [], change  # the untouched pages stay too
        assert folder.members[0].path.exists()


def test_a_folder_that_is_gone_or_replaced_is_left_alone(tmp_path: Path) -> None:
    folder, _ = pages(tmp_path)
    moved = tmp_path / "elsewhere"
    folder.path.rename(moved)
    assert undo_one(folder, FakeBin()) is UndoStatus.MISSING
    # Another folder now has the name, with files that look the same by name.
    folder.path.mkdir()
    for member in folder.members:
        member.path.write_bytes(b"not ours")
    bin_ = FakeBin()
    assert undo_one(folder, bin_) is UndoStatus.CHANGED
    assert bin_.recycled == []
    # And a file with the folder's name is not a folder to empty.
    for member in folder.members:
        member.path.unlink()
    folder.path.rmdir()
    folder.path.write_bytes(b"a file")
    assert undo_one(folder, FakeBin()) in (UndoStatus.CHANGED, UndoStatus.MISSING)
    assert folder.path.read_bytes() == b"a file"


def test_a_refusing_recycler_leaves_the_folder_and_every_page(tmp_path: Path) -> None:
    folder, _ = pages(tmp_path)
    names = {m.path.name for m in folder.members}
    bin_ = FakeBin(refuse=names)  # no Recycle Bin there: the same answer for every file
    assert undo_one(folder, bin_) is UndoStatus.REFUSED
    assert {p.name for p in folder.path.iterdir()} == names

    def failing(path: Path) -> bool:
        raise OSError("the shell said no")

    registry = UndoRegistry(failing)
    registry.record("j", [folder])
    assert registry.undo("j").items[0].status is UndoStatus.REFUSED
    assert {p.name for p in folder.path.iterdir()} == names


def test_a_file_that_appears_during_the_undo_stays_with_its_folder(tmp_path: Path) -> None:
    """``rmdir`` can only remove an empty folder: a late arrival is never deleted."""
    folder, _ = pages(tmp_path)
    late = folder.path / "late.txt"

    def recycle(path: Path) -> bool:
        path.unlink()
        late.write_bytes(b"arrived mid-undo")
        return True

    registry = UndoRegistry(recycle)
    registry.record("j", [folder])
    assert registry.undo("j").items[0].status is UndoStatus.RECYCLED
    assert [p.name for p in folder.path.iterdir()] == ["late.txt"]
    assert late.read_bytes() == b"arrived mid-undo"


def test_members_outside_the_folder_are_refused(tmp_path: Path) -> None:
    """By construction the members sit directly inside; anything else is never acted on."""
    folder, src = pages(tmp_path)
    stray = tmp_path / "stray.jpg"
    stray.write_bytes(b"elsewhere")
    odd = CreatedFile(
        folder.path, folder.size, folder.mtime_ns, src, folder.file_id, (created(stray, src),)
    )
    bin_ = FakeBin()
    assert undo_one(odd, bin_) is UndoStatus.REFUSED
    assert bin_.recycled == []
    assert stray.exists()


def test_a_source_among_the_members_is_never_recycled(tmp_path: Path) -> None:
    folder, _ = pages(tmp_path, 2)
    first = folder.members[0]
    as_source = CreatedFile(first.path, first.size, first.mtime_ns, first.path, first.file_id)
    odd = CreatedFile(
        folder.path,
        folder.size,
        folder.mtime_ns,
        folder.source,
        folder.file_id,
        (as_source, folder.members[1]),
    )
    bin_ = FakeBin()
    assert undo_one(odd, bin_) is UndoStatus.REFUSED
    assert bin_.recycled == []
