"""``builtin.office.converter`` without Office: the private folders and their sweep (S19).

A worker killed mid-task leaves its folder behind; the next Office task removes it, unless the
folder is still in use by another worker (its lock file is held open) or is too young to be
locked yet. The conversion itself is in ``tests/integration/test_office.py``.
"""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

from morphwheel.builtin.office import converter
from morphwheel.builtin.office.converter import LOCK_NAME, SWEEP_MIN_AGE_S, sweep, work_root


def folder(root: Path, name: str, age_s: float, locked: bool = True) -> Path:
    path = root / name
    path.mkdir(parents=True)
    (path / "document.docx").write_bytes(b"x")
    if locked:
        (path / LOCK_NAME).write_bytes(b"")
    then = time.time() - age_s
    os.utime(path, (then, then))
    return path


def test_a_stale_folder_goes_and_the_comtypes_cache_stays(tmp_path: Path) -> None:
    stale = folder(tmp_path, "a" * 32, age_s=3600)
    cache = folder(tmp_path, "comtypes", age_s=3600, locked=False)
    sweep(tmp_path)
    assert not stale.exists()
    assert cache.exists()


def test_a_folder_in_use_by_another_worker_stays(tmp_path: Path) -> None:
    busy = folder(tmp_path, "b" * 32, age_s=3600)
    with (busy / LOCK_NAME).open("r"):  # held open, as a running task holds it
        sweep(tmp_path)
    assert (busy / "document.docx").exists()
    assert (busy / LOCK_NAME).exists()


def test_a_folder_not_locked_yet_stays(tmp_path: Path) -> None:
    """Another worker's folder between its creation and its lock file."""
    young = folder(tmp_path, "c" * 32, age_s=SWEEP_MIN_AGE_S / 2, locked=False)
    sweep(tmp_path)
    assert young.exists()
    sweep(tmp_path, now=time.time() + SWEEP_MIN_AGE_S)  # a minute later it is fair game
    assert not young.exists()


def test_no_folder_yet_is_nothing_to_sweep(tmp_path: Path) -> None:
    sweep(tmp_path / "missing")


def test_the_work_root_is_under_the_local_app_data(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    assert work_root() == tmp_path / "Morphwheel" / "office"


def test_a_task_removes_its_folder_also_when_it_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from types import SimpleNamespace

    from morphwheel.plugins.api import PasswordProtectedError

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    source = tmp_path / "secret.docx"
    source.write_bytes(bytes.fromhex("d0cf11e0a1b11ae1") + "EncryptedPackage".encode("utf-16-le"))
    ctx = SimpleNamespace(
        input_path=source,
        output_path=tmp_path / "out.pdf",
        target_id="pdf",
        progress=lambda _f: None,
    )
    with pytest.raises(PasswordProtectedError):
        converter.OfficeConverter().convert(ctx)  # type: ignore[arg-type]
    assert list(work_root().iterdir()) == []
