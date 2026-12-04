"""The builtin Office converter: a ``.docx``, ``.xlsx`` or ``.pptx`` to PDF with the user's own
Microsoft Office (RD-63, RD-65, RD-71).

Written like a third-party plugin against ``morphwheel.plugins.api`` 0.2. Workers import it through
the manifest's ``entry``; the GUI never does. Per task:

1. A private folder of its own under ``%LOCALAPPDATA%\\Morphwheel\\office`` (discovery rule 6),
   with a lock file held open while the task runs.
2. The cleaned copy of the file (``clean.private_copy``). Office never sees the original, and
   the original keeps its download mark.
3. The PDF, made by our own Office instance into that folder (``session.export_pdf``), then
   copied into the temp file Morphwheel chose. Office writes nothing beside the user's files.
4. The folder is removed, also when the task fails. A folder left by a worker that was killed is
   removed by the next task, in any worker, unless its lock file is still held open.

comtypes is imported on the first Office task, never with this module: a worker that only
converts images or PDFs doesn't load it, and a build where it is missing converts those still.
"""

from __future__ import annotations

import logging
import os
import shutil
import tempfile
import time
import uuid
from pathlib import Path

from morphwheel.builtin.office.clean import private_copy
from morphwheel.core.catalog import Engine
from morphwheel.plugins.api import ConversionContext, ConversionError

log = logging.getLogger("morphwheel.builtin.office")

ENGINES = {".docx": Engine.WORD, ".xlsx": Engine.EXCEL, ".pptx": Engine.POWERPOINT}
LOCK_NAME = "in-use.lock"
SWEEP_MIN_AGE_S = 60.0  # younger folders may be between their creation and their lock


def work_root() -> Path:
    """Where the private folders go: the app's local data folder, as the app's own paths say."""
    base = os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()
    return Path(base) / "Morphwheel" / "office"


class OfficeConverter:
    def __init__(self) -> None:
        self._host: object | None = None
        self._swept = False

    def convert(self, ctx: ConversionContext) -> None:
        if ctx.target_id != "pdf":
            raise ConversionError(f"Unknown target {ctx.target_id!r}")
        suffix = ctx.input_path.suffix.lower()
        engine = ENGINES.get(suffix)
        if engine is None:
            raise ConversionError(f"not a file Office converts here: {suffix!r}")
        root = work_root()
        if not self._swept:
            self._swept = True
            sweep(root)
        with _Workspace(root) as folder:
            copy = folder / f"document{suffix}"
            blocked = private_copy(ctx.input_path, copy)
            if blocked:
                log.info("the copy points %d outward reference(s) nowhere", blocked)
            ctx.progress(0.05)
            pdf = folder / "document.pdf"
            from morphwheel.builtin.office.session import WindowsHost, export_pdf

            if self._host is None:
                self._host = WindowsHost(root / "comtypes")
            export_pdf(engine, copy, pdf, ctx.progress, self._host)  # type: ignore[arg-type]
            if not pdf.is_file() or pdf.stat().st_size == 0:
                raise ConversionError("Office reported success but wrote no PDF")
            with pdf.open("rb") as src, ctx.output_path.open("wb") as dst:
                shutil.copyfileobj(src, dst, 1024 * 1024)
        ctx.progress(1.0)


class _Workspace:
    """A new folder with a lock file held open; removed on exit."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.folder = root / uuid.uuid4().hex
        self._lock: object | None = None

    def __enter__(self) -> Path:
        self.folder.mkdir(parents=True)
        self._lock = (self.folder / LOCK_NAME).open("x")
        return self.folder

    def __exit__(self, *exc: object) -> None:
        if self._lock is not None:
            self._lock.close()  # type: ignore[attr-defined]
        shutil.rmtree(self.folder, ignore_errors=True)


def sweep(root: Path, now: float | None = None) -> None:
    """Remove the folders a killed worker left. One whose lock file can't be removed is in use
    by a task in another worker, and is left whole; so is one made in the last minute, which
    another worker may not have locked yet."""
    now = time.time() if now is None else now
    try:
        folders = [p for p in root.iterdir() if p.is_dir() and p.name != "comtypes"]
    except OSError:
        return
    for folder in folders:
        try:
            if now - folder.stat().st_mtime < SWEEP_MIN_AGE_S:
                continue
        except OSError:
            continue
        try:
            (folder / LOCK_NAME).unlink(missing_ok=True)
        except OSError:
            continue  # held open: another worker's task
        shutil.rmtree(folder, ignore_errors=True)
