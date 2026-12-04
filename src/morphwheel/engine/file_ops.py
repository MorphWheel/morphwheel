"""Creating an output file without ever overwriting anything (phase-2 §3.4, phase-4 §4.4).

Three steps, all in the output's own directory, so the final rename stays on one volume:

1. **Reserve.** ``reserve_unique`` walks the candidate names from ``core.output_policy`` and claims
   the first free one with an exclusive create (``O_CREAT | O_EXCL``). The claim is a 0-byte
   *placeholder* that the worker keeps **open with delete-on-close** (``O_TEMPORARY``): if the
   worker is killed on a timeout, or crashes, the kernel removes the placeholder by itself, and
   the user never finds an empty ``photo.jpg`` that looks like a result. Beside it, a *temp* file
   is created the same way; the converter writes there.
2. **Commit.** ``commit`` closes the placeholder (which deletes it) and renames the temp onto the
   final name with ``os.rename``, which on Windows **fails if the name exists**. Nothing in this
   module ever replaces an existing file. If someone took the name in the few microseconds
   between the close and the rename, the rename moves on to the next candidate name. A rename
   refused because a scanner still holds the destination is retried briefly.
3. **Abort.** ``abort`` closes the placeholder and removes the temp. It never raises for files that
   are already gone.

**A folder of files (S16, DC-8).** A conversion that may give several files (a PDF's pages)
writes them into a *temp folder* beside the output, ``<name>.<hex>.mwtmp``, made with ``mkdir``
(which fails on an existing name). One file is then renamed out to an ordinary file name, exactly
as above. Several get their page names inside the temp folder, and the folder itself is renamed
onto the first free folder name: one atomic step, and ``os.rename`` of a folder fails on an
existing name, so nothing is merged into or replaced. The user never sees a half-filled folder.

**Removing what a killed worker left** (``remove_temp``) is deliberately weak: a file is unlinked;
a folder is touched only when its name ends with ``TEMP_SUFFIX``, only the regular files directly
inside it are unlinked (no recursion, no link followed), and then it is removed with ``rmdir``,
which fails harmlessly if anything else is there.

Everything here is stdlib-only: it runs in the workers (R2). The GUI side gets the temp path in a
``Reserved`` message (``worker_main``) and removes it after a kill, when no handle is left open.

Known limits: paths longer than ``MAX_PATH`` need long-path support on the machine; this module
doesn't add the ``\\\\?\\`` prefix.
"""

from __future__ import annotations

import contextlib
import itertools
import logging
import os
import secrets
import stat
import time
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

from morphwheel.core.jobs import CreatedFile
from morphwheel.core.output_policy import page_name

log = logging.getLogger(__name__)

TEMP_SUFFIX = ".mwtmp"
_EXCLUSIVE = os.O_CREAT | os.O_EXCL | os.O_RDWR | getattr(os, "O_BINARY", 0)
_DELETE_ON_CLOSE = getattr(os, "O_TEMPORARY", 0)  # Windows: FILE_FLAG_DELETE_ON_CLOSE
_RENAME_RETRIES = 10
_RENAME_RETRY_S = 0.05
# A new folder's files are opened by scanners and the indexer at once, and a folder can't be
# renamed while a file in it is open without share-delete. Wait this long for them, in all.
FOLDER_RENAME_WAIT_S = 5.0
REMOVE_WAIT_S = 2.0  # and this long, in all, when removing a temp that something still holds
_REPARSE_POINT = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)


class NoCandidateError(OSError):
    """Every candidate name was taken."""


class EmptyOutputError(OSError):
    """The converter left the temp file empty, so there is nothing to commit."""


class StrayOutputError(OSError):
    """The converter put something in the temp folder that it didn't ask for."""


@dataclass
class Reservation:
    final: Path  # the placeholder, and the output's intended name
    temp: Path  # where the converter writes
    _fd: int | None = field(repr=False)  # the open placeholder; None once closed
    _more: Iterator[Path] = field(repr=False)  # the remaining candidate names

    @property
    def held(self) -> bool:
        return self._fd is not None

    def release(self) -> None:
        """Close the placeholder. With delete-on-close, this removes it."""
        if self._fd is not None:
            fd, self._fd = self._fd, None
            os.close(fd)


def reserve_unique(candidates: Iterable[Path]) -> Reservation:
    """Claim the first free candidate atomically. The candidates' directory must exist.

    Raises :class:`NoCandidateError` when the names run out, and ``OSError`` for any other failure
    (a read-only directory, a missing directory, no space for the two empty files).
    """
    names = iter(candidates)
    for candidate in names:
        try:
            fd = os.open(candidate, _EXCLUSIVE | _DELETE_ON_CLOSE)
        except FileExistsError:
            continue
        try:
            temp = _create_temp_beside(candidate)
        except OSError:
            os.close(fd)
            raise
        return Reservation(candidate, temp, fd, names)
    raise NoCandidateError("no free output name")


def commit(reservation: Reservation, *, source: Path) -> CreatedFile:
    """Give the temp its final name and describe the result. Never overwrites.

    Raises :class:`EmptyOutputError` for an empty temp, :class:`NoCandidateError` if every name is
    taken by now, and ``OSError`` when the rename keeps failing. In every failing case the temp is
    removed and the placeholder is gone.
    """
    temp = reservation.temp
    try:
        if temp.stat().st_size == 0:
            raise EmptyOutputError(f"{temp.name} is empty")
        reservation.release()
        final = _rename_to_a_free_name(temp, reservation.final, reservation._more)
    except OSError:
        abort(reservation)
        raise
    st = final.stat()
    return CreatedFile(
        path=final, size=st.st_size, mtime_ns=st.st_mtime_ns, source=source, file_id=st.st_ino
    )


def abort(reservation: Reservation) -> None:
    """Undo a reservation: the placeholder goes with its handle, and the temp is removed."""
    reservation.release()
    remove_quietly(reservation.temp)


def remove_quietly(path: Path) -> None:
    """Remove a file of ours that may already be gone."""
    with contextlib.suppress(OSError):
        path.unlink()


# --------------------------------------------------------------------------- a folder of files
@dataclass
class FolderReservation:
    temp: Path  # the temp folder; every output is written directly inside it
    _names: Iterator[Path] = field(repr=False)  # the folder's candidate names
    files: list[Path] = field(default_factory=list)  # the outputs so far, in order

    def next_file(self) -> Path:
        """A new, empty file in the temp folder for the next output."""
        path = self.temp / f"{len(self.files) + 1:06d}{TEMP_SUFFIX}"
        os.close(os.open(path, _EXCLUSIVE))
        self.files.append(path)
        return path


def reserve_dir(candidates: Iterable[Path]) -> FolderReservation:
    """Make the temp folder beside the first candidate. Nothing is claimed yet: the final name
    is taken by the rename in ``commit_dir``, which can't replace anything.

    Raises ``OSError`` when the directory takes no new file or folder (read-only, missing). A
    file is tried first, since some folders allow subfolders and refuse files, and one output
    ends as a file there: the caller then falls back exactly as for a single-file conversion.
    """
    names = iter(candidates)
    first = next(names, None)
    if first is None:
        raise NoCandidateError("no free output name")
    _probe_file_beside(first)
    for _ in range(8):
        temp = first.with_name(f"{first.name}.{secrets.token_hex(4)}{TEMP_SUFFIX}")
        try:
            temp.mkdir()
        except FileExistsError:
            continue
        return FolderReservation(temp, itertools.chain((first,), names))
    raise FileExistsError(f"can't find a free temp name beside {first.name}")


def commit_dir(
    reservation: FolderReservation,
    *,
    source: Path,
    file_candidates: Iterable[Path],
    extension: str,
) -> CreatedFile:
    """Give the outputs their final place: one file under a file name, several as a folder.

    ``file_candidates`` are the names for the single-file case; ``extension`` names the pages
    of a folder. Raises :class:`EmptyOutputError` when there is no output or one is empty,
    :class:`StrayOutputError` when the temp folder holds anything that wasn't asked for,
    :class:`NoCandidateError` when every name is taken, and ``OSError`` when a rename keeps
    failing. In every failing case the temp folder is removed.

    Everything that can fail happens before the folder gets its name: the pages are described
    (size, time, file id) while they are still in the temp folder, and a rename of their folder
    changes none of that. Once the folder is named, the result is reported, come what may.
    """
    files = reservation.files
    try:
        if not files:
            raise EmptyOutputError("the converter asked for no output file")
        with os.scandir(reservation.temp) as entries:
            stray = sorted({e.name for e in entries} - {f.name for f in files})
        if stray:
            # A lock file or a scratch file: it would end up among the pages, or hold the temp
            # folder there for good. The contract is "write only what you asked for".
            raise StrayOutputError(f"unexpected {stray[0]!r} beside the outputs")
        for path in files:
            if path.stat().st_size == 0:
                raise EmptyOutputError(f"{path.name} is empty")
        if len(files) == 1:
            final = _rename_to_a_free_name(files[0], *_first_and_rest(file_candidates))
            remove_temp(reservation.temp)  # empty now
            st = final.stat()
            return CreatedFile(final, st.st_size, st.st_mtime_ns, source, st.st_ino)
        names = [page_name(i, len(files), extension) for i in range(1, len(files) + 1)]
        deadline = time.monotonic() + FOLDER_RENAME_WAIT_S
        described = []
        for path, name in zip(files, names, strict=True):
            # Inside our own new folder the names are free; only an open handle can refuse.
            _rename_waiting(path, path.with_name(name), deadline)
            st = path.with_name(name).stat()
            described.append((name, st.st_size, st.st_mtime_ns, st.st_ino))
        folder_id = reservation.temp.stat().st_ino
        folder = _rename_folder_to_a_free_name(reservation.temp, reservation._names, deadline)
    except OSError:
        abort_dir(reservation)
        raise
    try:
        folder_mtime = folder.stat().st_mtime_ns
    except OSError:  # it is there (the rename returned); only this number is unknown
        folder_mtime = 0
    members = tuple(
        CreatedFile(folder / name, size, mtime_ns, source, file_id)
        for name, size, mtime_ns, file_id in described
    )
    return CreatedFile(
        path=folder,
        size=sum(m.size for m in members),
        mtime_ns=folder_mtime,
        source=source,
        file_id=folder_id,
        members=members,
    )


def abort_dir(reservation: FolderReservation) -> None:
    """Undo a folder reservation: the temp folder and the files in it are removed."""
    remove_temp(reservation.temp)


def remove_temp(path: Path) -> None:
    """Remove a temp of ours, file or folder, that may already be gone. Never raises.

    A folder is only ever a real one whose name ends with ``TEMP_SUFFIX``. A link or a
    junction with that name is refused: its content is someone else's. The regular files
    directly inside are removed one by one, so one that is held open doesn't keep the others;
    a held one is retried for ``REMOVE_WAIT_S`` in all. What can't be removed is logged, so a
    leftover is at least explained.
    """
    try:
        st = os.lstat(path)
    except OSError:
        return  # already gone
    reparse = bool(getattr(st, "st_file_attributes", 0) & _REPARSE_POINT)
    if not stat.S_ISDIR(st.st_mode) and not reparse:
        _unlink_waiting(path, time.monotonic() + REMOVE_WAIT_S)
        return
    if reparse or stat.S_ISLNK(st.st_mode):
        log.error("not removing %s: it is a link", path.name)
        return
    if not path.name.endswith(TEMP_SUFFIX):
        log.error("not removing %s: not a temp folder", path.name)
        return
    deadline = time.monotonic() + REMOVE_WAIT_S
    try:
        with os.scandir(path) as entries:
            inside = [Path(e.path) for e in entries if e.is_file(follow_symlinks=False)]
    except OSError as e:
        log.warning("can't remove the temp %s: %s", path.name, e.strerror or e)
        return
    for file in inside:
        _unlink_waiting(file, deadline)
    try:
        path.rmdir()  # only an empty folder goes; anything else that is there stays
    except OSError as e:
        log.warning("can't remove the temp %s: %s", path.name, e.strerror or e)


def _unlink_waiting(path: Path, deadline: float) -> None:
    while True:
        try:
            path.unlink(missing_ok=True)
        except PermissionError as e:  # still open somewhere
            if time.monotonic() >= deadline:
                log.warning("can't remove the temp %s: %s", path.name, e.strerror or e)
                return
            time.sleep(_RENAME_RETRY_S)
        except OSError as e:
            log.warning("can't remove the temp %s: %s", path.name, e.strerror or e)
            return
        else:
            return


# --------------------------------------------------------------------------- internals
def _create_temp_beside(final: Path) -> Path:
    for _ in range(8):
        temp = final.with_name(f"{final.name}.{secrets.token_hex(4)}{TEMP_SUFFIX}")
        try:
            fd = os.open(temp, _EXCLUSIVE)
        except FileExistsError:
            continue
        os.close(fd)
        return temp
    raise FileExistsError(f"can't find a free temp name beside {final.name}")


def _first_and_rest(candidates: Iterable[Path]) -> tuple[Path, Iterator[Path]]:
    names = iter(candidates)
    first = next(names, None)
    if first is None:
        raise NoCandidateError("no free output name")
    return first, names


def _probe_file_beside(first: Path) -> None:
    """Raise ``OSError`` unless a file can be created in ``first``'s directory. The probe is
    delete-on-close, so it is gone at once, also if this process dies right here."""
    for _ in range(8):
        probe = first.with_name(f"{first.name}.{secrets.token_hex(4)}{TEMP_SUFFIX}")
        try:
            fd = os.open(probe, _EXCLUSIVE | _DELETE_ON_CLOSE)
        except FileExistsError:
            continue
        os.close(fd)
        if not _DELETE_ON_CLOSE:
            remove_quietly(probe)
        return
    raise FileExistsError(f"can't find a free temp name beside {first.name}")


def _rename_waiting(source: Path, target: Path, deadline: float) -> None:
    """``os.rename``, waiting until ``deadline`` for whoever holds ``source`` open to let go.
    ``FileExistsError`` is the caller's: this never replaces anything."""
    while True:
        try:
            source.rename(target)
        except FileExistsError:
            raise
        except PermissionError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(_RENAME_RETRY_S)
        else:
            return


def _rename_folder_to_a_free_name(temp: Path, candidates: Iterator[Path], deadline: float) -> Path:
    """``os.rename`` the folder onto the first free candidate. Never merges, never replaces."""
    for target in candidates:
        try:
            _rename_waiting(temp, target, deadline)
        except FileExistsError:
            continue  # a file or a folder has this name: try the next one
        return target
    raise NoCandidateError("no free output name")


def _rename_to_a_free_name(temp: Path, first: Path, more: Iterator[Path]) -> Path:
    """``os.rename`` onto ``first``, else onto the next free candidate. Never replaces a file."""
    for target in itertools.chain((first,), more):
        for attempt in range(_RENAME_RETRIES):
            try:
                temp.rename(target)
            except FileExistsError:
                break  # someone took this name: try the next one
            except PermissionError:
                # Delete-pending placeholder (a scanner still holds it) or a locked destination.
                if attempt == _RENAME_RETRIES - 1:
                    raise
                time.sleep(_RENAME_RETRY_S)
            else:
                return target
    raise NoCandidateError("no free output name")
