"""Tests for ``core.ordering``: the default page order of a combined PDF (DC-9)."""

from __future__ import annotations

import random
from pathlib import Path

from morphwheel.core.ordering import natural_key, natural_order


def test_numbers_inside_names_sort_by_value() -> None:
    names = ["scan10.png", "scan2.png", "Scan1.png", "scan.png", "a.pdf", "scan 3.png", "B.pdf"]
    expected = ["a.pdf", "B.pdf", "scan.png", "Scan1.png", "scan2.png", "scan10.png", "scan 3.png"]
    for seed in range(5):  # whatever order the drag delivered
        shuffled = names[:]
        random.Random(seed).shuffle(shuffled)
        assert [p.name for p in natural_order(Path("C:/x") / n for n in shuffled)] == expected


def test_the_folder_plays_no_part_and_equal_names_keep_their_order() -> None:
    a, b = Path("C:/z/page1.png"), Path("C:/a/page1.png")
    assert natural_order([a, b]) == (a, b)
    assert natural_order([b, a]) == (b, a)


def test_edge_names() -> None:
    assert natural_key("") == ((-1, 0, ""),)
    assert natural_key("7") < natural_key("007") < natural_key("8")  # value first, then text
    assert natural_key("2026-12-01 scan") < natural_key("2026-12-10 scan")
    assert natural_key("file") < natural_key("file1")
    huge = "9" * 400 + ".png"  # no overflow, no float
    assert natural_key("1.png") < natural_key(huge)
