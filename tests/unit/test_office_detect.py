"""``platform.office``: finding Word, Excel and PowerPoint in the registry, starting none."""

from __future__ import annotations

import winreg
from pathlib import Path

import pytest

from morphwheel.core.catalog import Engine
from morphwheel.platform.office import PROG_IDS, Reader, find_office, read_default, server_path

V64, V32 = winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY
WORD_EXE = Path(r"C:\Program Files\Microsoft Office\Root\Office16\WINWORD.EXE")


def registry(entries: dict[tuple[str, int], str]) -> Reader:
    return lambda key, view: entries.get((key, view))


def word(view: int, command: str = f"{WORD_EXE} /Automation") -> dict[tuple[str, int], str]:
    clsid = "{000209FF-0000-0000-C000-000000000046}"
    return {
        ("Word.Application\\CLSID", view): clsid,
        (f"CLSID\\{clsid}\\LocalServer32", view): command,
    }


@pytest.mark.parametrize(
    ("command", "path"),
    [
        (rf'"{WORD_EXE}" /Automation', WORD_EXE),
        (rf"{WORD_EXE} /Automation", WORD_EXE),  # unquoted, with spaces: Click-to-Run writes this
        (rf"{WORD_EXE}", WORD_EXE),
        (r"C:\Office\excel.exe /automation", Path(r"C:\Office\excel.exe")),
        ('"unterminated', None),
        ("not a program", None),
        ("", None),
    ],
)
def test_the_server_command_names_its_executable(command: str, path: Path | None) -> None:
    assert server_path(command) == path


def test_found_only_when_the_program_exists() -> None:
    read = registry(word(V64))
    assert find_office(read, exists=lambda p: p == WORD_EXE) == {Engine.WORD}
    # Registered, but the program is gone (an uninstall that left the key): not found.
    assert find_office(read, exists=lambda p: False) == frozenset()


def test_a_32_bit_office_is_found_through_the_32_bit_view() -> None:
    assert find_office(registry(word(V32)), exists=lambda p: True) == {Engine.WORD}


def test_nothing_registered_finds_nothing() -> None:
    assert find_office(registry({}), exists=lambda p: True) == frozenset()


def test_a_class_without_a_server_is_not_found() -> None:
    entries = word(V64)
    del entries[next(k for k in entries if "LocalServer32" in k[0])]
    assert find_office(registry(entries), exists=lambda p: True) == frozenset()


def test_every_application_has_its_prog_id() -> None:
    assert set(PROG_IDS) == set(Engine)


def test_reading_a_key_that_does_not_exist_is_none() -> None:
    assert read_default("Morphwheel.NoSuchClass.ForTests\\CLSID", V64) is None


def test_this_pc_reads_without_error() -> None:
    """The real registry: whatever is installed, the call returns a set and starts nothing."""
    assert find_office() <= set(Engine)
