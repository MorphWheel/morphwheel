"""``tools/release.py`` (S7 file 3): the version, the tag check, the notes, the checksums, T6."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

import morphwheel
import release  # tools/ is on pytest's pythonpath

ROOT = Path(__file__).resolve().parents[2]

CHANGELOG = """# Changelog

## [Unreleased]

- Something cooking.

## [0.2.0] - 2027-01-01

- Second.
- Lines.

## [0.1.0] - 2026-12-01

- First release.

[Unreleased]: https://example.invalid/compare/v0.2.0...HEAD
[0.2.0]: https://example.invalid/compare/v0.1.0...v0.2.0
[0.1.0]: https://example.invalid/releases/tag/v0.1.0
"""


def test_the_version_is_read_as_text_and_matches_the_package_and_the_resource() -> None:
    assert release.read_version() == morphwheel.__version__  # the resource agrees, or this raises


def test_version_drift_is_refused(tmp_path: Path) -> None:
    init = tmp_path / "__init__.py"
    init.write_text('__version__ = "0.2.0"\n', encoding="utf-8")
    resource = tmp_path / "file_version_info.txt"
    resource.write_text("StringStruct('ProductVersion', '0.1.0')", encoding="utf-8")
    with pytest.raises(SystemExit, match="update the resource"):
        release.read_version(init, resource)
    init.write_text('__version__ = "0.2"\n', encoding="utf-8")
    assert release.read_version(init, None) == "0.2"
    init.write_text('__version__ = "0.2.0-beta"\n', encoding="utf-8")
    with pytest.raises(SystemExit, match="canonical"):
        release.read_version(init, None)


@pytest.mark.parametrize(
    ("version", "pre"),
    [
        ("0.1.0.dev0", True),
        ("0.1.0", False),
        ("1.0.0rc1", True),
        ("1.0.0a1", True),
        ("1.0.0b2", True),
        ("1.0.0.post1", False),
        ("1.0.0rc1.dev2", True),
        ("10.0.0", False),
    ],
)
def test_prerelease_follows_pep_440(version: str, pre: bool) -> None:
    assert release.is_prerelease(version) is pre


def test_check_tag_accepts_the_matching_tag_and_refuses_others(
    capsys: pytest.CaptureFixture[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    out = tmp_path / "gh_output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    assert release.main(["check-tag", f"v{morphwheel.__version__}"]) == 0
    assert f"version={morphwheel.__version__}" in capsys.readouterr().out
    assert out.read_text(encoding="utf-8").splitlines() == [
        f"version={morphwheel.__version__}",
        f"prerelease={'true' if release.is_prerelease(morphwheel.__version__) else 'false'}",
    ]
    assert release.main(["version"]) == 0
    assert f"version={morphwheel.__version__}" in capsys.readouterr().out
    assert release.main(["check-tag", "v9.9.9"]) == 1
    assert "is not v" in capsys.readouterr().out
    assert release.main(["check-tag", morphwheel.__version__]) == 1  # no "v": refused too


def test_notes_take_the_versions_section_without_heading_or_link_block(tmp_path: Path) -> None:
    changelog = tmp_path / "CHANGELOG.md"
    changelog.write_text(CHANGELOG, encoding="utf-8")
    assert release.notes_section("0.2.0", changelog) == "- Second.\n- Lines.\n"
    assert release.notes_section("0.1.0", changelog) == "- First release.\n"  # the last section
    assert release.notes_section("0.3.0", changelog) is None
    assert release.notes_section("0.1.0", tmp_path / "missing.md") is None
    plain = tmp_path / "plain.md"
    plain.write_text("﻿## v0.1.0\n\ntext\n\n## 0.1.0.dev0\n\nold\n", encoding="utf-8")
    assert release.notes_section("0.1.0", plain) == "text\n"  # a BOM and a "v" are tolerated
    assert release.notes_section("0.1", plain) is None  # a prefix is not a match
    assert release.notes_section("0.1.0.dev0", plain) == "old\n"


def test_notes_command_writes_utf8_lf_without_bom_and_falls_back(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    changelog = tmp_path / "CHANGELOG.md"
    changelog.write_bytes("## [0.1.0]\r\n\r\n- Hebrew: עברית\r\n- Two\r\n".encode())  # CRLF
    out = tmp_path / "notes.md"
    assert release.main(["notes", "0.1.0", "--changelog", str(changelog), "-o", str(out)]) == 0
    assert out.read_bytes() == "- Hebrew: עברית\n- Two\n".encode()
    assert release.main(["notes", "0.9.0", "--changelog", str(changelog), "-o", str(out)]) == 0
    fallback = out.read_text(encoding="utf-8")
    assert fallback.startswith("Morphwheel 0.9.0.")
    assert "sign" not in fallback.lower()  # never a claim about signing
    assert "::warning::" in capsys.readouterr().out


def test_checksums_are_sha256sum_lines_sorted_by_name_and_verify(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    b = tmp_path / "b.exe"
    a = tmp_path / "a.txt"
    b.write_bytes(b"installer")
    a.write_bytes(b"sums")
    out = tmp_path / "SHA256SUMS.txt"
    assert release.main(["checksums", str(b), str(a), "-o", str(out)]) == 0
    assert (
        out.read_bytes()
        == (
            f"{hashlib.sha256(b'sums').hexdigest()}  a.txt\n"
            f"{hashlib.sha256(b'installer').hexdigest()}  b.exe\n"
        ).encode()
    )
    assert release.main(["verify", str(out)]) == 0
    assert "b.exe: OK" in capsys.readouterr().out
    b.write_bytes(b"tampered")
    with pytest.raises(SystemExit, match="does not match"):
        release.main(["verify", str(out)])
    b.unlink()
    with pytest.raises(SystemExit, match="missing"):
        release.main(["verify", str(out)])
    out.write_text("\n", encoding="utf-8")
    with pytest.raises(SystemExit, match="lists no files"):
        release.main(["verify", str(out)])


def test_check_installer_wants_exactly_one_file_under_the_limit(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit, match="expected exactly"):
        release.check_installer(tmp_path, "0.1.0", 45)
    exe = tmp_path / "morphwheel-0.1.0-setup.exe"
    exe.write_bytes(b"x" * 2048)
    assert release.check_installer(tmp_path, "0.1.0", 45) == exe
    assert "0.0 MB (limit 45 MB)" in capsys.readouterr().out
    with pytest.raises(SystemExit, match=r"over the 0\.001 MB limit"):
        release.check_installer(tmp_path, "0.1.0", 0.001)
    (tmp_path / "morphwheel-0.1.0.dev0-setup.exe").write_bytes(b"y")
    with pytest.raises(SystemExit, match="expected exactly"):
        release.check_installer(tmp_path, "0.1.0", 45)  # two installers: ambiguous
    exe.unlink()
    assert release.main(["check-installer", str(tmp_path), "--version", "0.1.0.dev0"]) == 0


# ------------------------------------------------------------------------ the update key (RD-45)
def _sums(folder: Path) -> Path:
    installer = folder / "morphwheel-0.2.0-setup.exe"
    installer.write_bytes(b"MZ the installer")
    sums = folder / "SHA256SUMS.txt"
    digest = hashlib.sha256(installer.read_bytes()).hexdigest()
    sums.write_bytes(f"{digest}  {installer.name}\n".encode())
    return sums


def test_sign_vouches_only_for_files_it_has_checked(tmp_path: Path) -> None:
    """Review finding 5: a list naming a file that isn't here, or isn't what it says, or a line
    the app would refuse, is never signed."""
    key = tmp_path / "a.key"
    public = bytes.fromhex(release.keygen(key))
    sums = _sums(tmp_path)
    (tmp_path / "morphwheel-0.2.0-setup.exe").write_bytes(b"MZ something else")
    with pytest.raises(release.ReleaseError, match="does not match"):
        release.sign(sums, key, public)
    (tmp_path / "morphwheel-0.2.0-setup.exe").unlink()
    with pytest.raises(release.ReleaseError, match="missing"):
        release.sign(sums, key, public)
    sums.write_text(f"{'ab' * 32}  name with spaces.exe\n", encoding="utf-8")
    with pytest.raises(release.ReleaseError, match="not a sha256sum line"):
        release.sign(sums, key, public)
    assert not (tmp_path / "SHA256SUMS.txt.sig").exists()


def test_keygen_seals_the_key_and_sign_makes_a_signature_the_app_accepts(tmp_path: Path) -> None:
    from morphwheel.platform import signature

    key = tmp_path / "keys" / "morphwheel.key"
    backup = tmp_path / "usb" / "morphwheel.raw"
    public = bytes.fromhex(release.keygen(key, backup))
    assert key.read_bytes().startswith(release.KEY_MAGIC)
    assert backup.read_bytes().startswith(release.BACKUP_MAGIC)
    raw = backup.read_bytes()[len(release.BACKUP_MAGIC) :]
    assert raw not in key.read_bytes()  # the main copy is encrypted
    sums = _sums(tmp_path)
    for k in (key, backup):  # the sealed key and the offline backup both sign
        sig = release.sign(sums, k, public)
        assert sig == tmp_path / "SHA256SUMS.txt.sig"
        assert signature.verify(sums.read_bytes(), sig.read_bytes(), public)


def test_keygen_never_overwrites_and_stays_out_of_the_repository(tmp_path: Path) -> None:
    key = tmp_path / "morphwheel.key"
    key.write_bytes(b"an older key")
    with pytest.raises(release.ReleaseError, match="never overwritten"):
        release.keygen(key)
    assert key.read_bytes() == b"an older key"
    with pytest.raises(release.ReleaseError, match="outside the repository"):
        release.keygen(release.REPO / "morphwheel.key")
    assert not (release.REPO / "morphwheel.key").exists()


def test_sign_refuses_a_key_the_app_doesnt_trust_and_a_malformed_list(tmp_path: Path) -> None:
    key = tmp_path / "a.key"
    release.keygen(key)
    other = bytes.fromhex(release.keygen(tmp_path / "b.key"))
    sums = _sums(tmp_path)
    with pytest.raises(release.ReleaseError, match="not the key the app trusts"):
        release.sign(sums, key, other)
    assert not (tmp_path / "SHA256SUMS.txt.sig").exists()
    sums.write_text("not a checksum line\n", encoding="utf-8")
    with pytest.raises(release.ReleaseError, match="not a sha256sum line"):
        release.sign(sums, key, other)
    junk = tmp_path / "junk.key"
    junk.write_bytes(b"hello")
    with pytest.raises(release.ReleaseError, match="not a Morphwheel update key"):
        release.sign(_sums(tmp_path), junk, other)


def test_the_trusted_key_is_read_from_the_app(tmp_path: Path) -> None:
    source = tmp_path / "updates.py"
    source.write_text('UPDATE_PUBLIC_KEY = ""\n', encoding="utf-8")
    with pytest.raises(release.ReleaseError, match="run keygen first"):
        release.trusted_public_key(source)
    source.write_text(f'UPDATE_PUBLIC_KEY = "{"0f" * 64}"\n', encoding="utf-8")
    assert release.trusted_public_key(source) == bytes.fromhex("0f" * 64)


def test_ready_passes_only_a_complete_agreeing_signed_release(tmp_path: Path) -> None:
    """Before the draft is published: without its signature a release isn't an update at all."""
    key = tmp_path / "keys" / "morphwheel.key"
    other = tmp_path / "keys" / "other.key"
    public = bytes.fromhex(release.keygen(key))
    release.keygen(other)
    folder = tmp_path / "draft"
    folder.mkdir()
    sums = _sums(folder)
    with pytest.raises(release.ReleaseError, match=r"SHA256SUMS\.txt\.sig is missing"):
        release.ready(folder, "0.2.0", public)
    good = release.sign(sums, key, public).read_bytes()
    assert release.ready(folder, "0.2.0", public) == [
        "morphwheel-0.2.0-setup.exe",
        "SHA256SUMS.txt",
        "SHA256SUMS.txt.sig",
    ]
    with pytest.raises(release.ReleaseError, match=r"morphwheel-0\.3\.0-setup\.exe is missing"):
        release.ready(folder, "0.3.0", public)  # another version's files
    other_public = release._signature().public_key_of(release._read_private(other))
    with pytest.raises(release.ReleaseError, match="by the app's key"):
        release.ready(folder, "0.2.0", other_public)  # signed by a key the app doesn't trust
    (folder / "morphwheel-0.2.0-setup.exe").write_bytes(b"MZ rebuilt after signing")
    with pytest.raises(release.ReleaseError, match="does not match"):
        release.ready(folder, "0.2.0", public)
    rebuilt = folder / "morphwheel-0.2.0-setup.exe"
    digest = hashlib.sha256(rebuilt.read_bytes()).hexdigest()
    sums.write_bytes(f"{digest}  {rebuilt.name}\n".encode())  # a new list: a stale signature
    with pytest.raises(release.ReleaseError, match="by the app's key"):
        release.ready(folder, "0.2.0", public)
    assert (folder / "SHA256SUMS.txt.sig").read_bytes() == good  # ready never writes
