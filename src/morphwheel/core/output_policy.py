"""Where an output goes, and what it is called (phase-2 §3.4, D2).

- **Name.** A conversion gives ``<stem><ext>``. Compress gives ``<stem> (compressed)<ext>``. It
  keeps the source's own extension when that matches the detected format; a file with no
  extension, or a mislabeled one, gets the detected format's extension instead. Only a known
  extension is cut from ``<stem>``: ``Dr. Who`` stays whole (RD-3).
- **Combine (DC-9).** One file for all the inputs, named after the first:
  ``<first stem> (combined)<ext>``, beside the first.
- **A folder of pages (DC-8).** A conversion that gives several files puts them in a new folder
  beside the source, named ``<stem>`` (then ``<stem> (1)``…), as ``page 001<ext>``,
  ``page 002<ext>``… The digits grow with the page count, so the names always sort in page order.
- **Collision.** The name gets `` (1)``, `` (2)``, … up to ``MAX_COLLISION_SUFFIX``. These are only
  *candidates*: ``engine.file_ops.reserve_unique`` claims one atomically (exclusive create), so a
  file is never overwritten, even in a race.
- **Never the source.** A candidate equal to the source path is never produced. That can happen when
  the bytes disagree with the extension, e.g. ``a.jpg`` that is really a PNG, converted to JPEG.
- **Fallback.** If the source folder can't be written to, outputs go to the fallback folder
  (``Downloads\\Morphwheel``), and the toast says so.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path

from morphwheel.core.catalog import Target, TargetKind
from morphwheel.core.formats import OUTPUT_EXTENSION, FormatId, format_from_path

MAX_COLLISION_SUFFIX = 999
COMPRESSED_TAG = "compressed"
COMBINED_TAG = "combined"
PAGE_TAG = "page"
PAGE_MIN_DIGITS = 3
PAGES_FOLDER = "pages"  # for a source whose name is nothing but dots and spaces


def output_extension(source: Path, target: Target, source_format: FormatId | None) -> str:
    """``source_format`` is the detected (sniffed) format; ``None`` if nothing better is known."""
    if target.output_format is not None:
        return OUTPUT_EXTENSION[target.output_format]
    # Compress keeps the format, so the extension follows the bytes, not the name.
    named = format_from_path(source)
    if source_format is None:
        return source.suffix if named is not None else ""
    return source.suffix if named is source_format else OUTPUT_EXTENSION[source_format]


def candidate_paths(
    source: Path,
    target: Target,
    directory: Path | None = None,
    *,
    source_format: FormatId | None,
) -> Iterator[Path]:
    """Output paths to try, in order. Finite: the base name, then ``(1)`` to ``(999)``."""
    folder = source.parent if directory is None else directory
    stem = _stem(source)
    if target.kind is TargetKind.COMPRESS:
        stem = f"{stem} ({COMPRESSED_TAG})"
    elif target.kind is TargetKind.COMBINE:
        stem = f"{stem} ({COMBINED_TAG})"
    ext = output_extension(source, target, source_format)
    forbidden = str(source).casefold()  # Windows paths are case-insensitive
    names = (f"{stem}{ext}", *(f"{stem} ({n}){ext}" for n in range(1, MAX_COLLISION_SUFFIX + 1)))
    for name in names:
        candidate = folder / name
        if str(candidate).casefold() != forbidden:
            yield candidate


def folder_candidates(source: Path, directory: Path | None = None) -> Iterator[Path]:
    """Names for a folder of ``source``'s pages, in order: ``<stem>``, then ``(1)`` to ``(999)``.

    Only candidates, as for files: the folder is claimed by a rename that fails on an existing
    name (``engine.file_ops``), so nothing that is there is ever merged into or replaced.
    """
    folder = source.parent if directory is None else directory
    # Windows drops trailing spaces and dots from a folder's name ("scan .pdf" would ask for
    # "scan " and get "scan"): ask for the name that will really be there.
    stem = _stem(source).rstrip(" .") or PAGES_FOLDER
    forbidden = str(source).casefold()
    names = (stem, *(f"{stem} ({n})" for n in range(1, MAX_COLLISION_SUFFIX + 1)))
    for name in names:
        candidate = folder / name
        if str(candidate).casefold() != forbidden:  # a source with no extension
            yield candidate


def page_name(index: int, total: int, extension: str) -> str:
    """The name of page ``index`` (from 1) of ``total``: ``page 001.jpg``."""
    width = max(PAGE_MIN_DIGITS, len(str(total)))
    return f"{PAGE_TAG} {index:0{width}d}{extension}"


def _stem(source: Path) -> str:
    """Only a known extension is dropped; in "Dr. Who", ". Who" is part of the name."""
    return source.stem if format_from_path(source) is not None else source.name


def output_directory(
    source: Path, *, writable: Callable[[Path], bool], fallback_dir: Path
) -> tuple[Path, bool]:
    """``(folder, used_fallback)``. The writability probe is injected, so this stays pure."""
    if writable(source.parent):
        return source.parent, False
    return fallback_dir, True
