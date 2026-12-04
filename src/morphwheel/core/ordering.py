"""Natural name order: ``scan2`` before ``scan10`` (RD-63, DC-9).

The order of a selection in a drag is not something the user can see, so the files of a combined
PDF start in an order close to Explorer's own *Name* column: runs of digits compare as numbers,
everything else without regard to case. It is not Explorer's exact rule (that one depends on the
PC's language): it is pure and the same on every PC, and the user can still reorder the pages
before the PDF is made.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from pathlib import Path

_DIGITS = re.compile(r"(\d+)")


def natural_key(name: str) -> tuple[tuple[int, int, str], ...]:
    """A sort key for a file name: ``a2`` < ``a10``, and ``scan.png`` < ``scan1.png``.

    The name without its extension is compared first, so a longer name never slips in front of
    the one it extends. Digit runs sort before text and by value; of two runs with the same
    value the shorter is first (``7`` < ``007``).
    """
    stem, dot, extension = name.rpartition(".")
    if not stem:  # no extension, or a name that is only one (".gitignore")
        stem, dot, extension = name, "", ""
    return (*_chunks(stem), (-1, 0, ""), *_chunks(dot + extension))


def _chunks(text: str) -> list[tuple[int, int, str]]:
    parts = []
    for chunk in _DIGITS.split(text.casefold()):
        if chunk.isdigit():
            parts.append((0, int(chunk), "0" * len(chunk)))
        elif chunk:
            parts.append((1, 0, chunk))
    return parts


def natural_order(paths: Iterable[Path]) -> tuple[Path, ...]:
    """``paths`` by name, naturally; files with the same name keep the order they came in."""
    return tuple(sorted(paths, key=lambda p: natural_key(p.name)))
