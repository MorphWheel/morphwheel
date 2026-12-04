"""``builtin.office.clean``: the private copy Office opens (RD-65). No Office needed.

Every refusal and every rewrite has a file here that would pass through without it.
"""

from __future__ import annotations

import sys
import zipfile
from pathlib import Path

import pytest

from morphwheel.builtin.office import clean
from morphwheel.builtin.office.clean import BLOCKED_TARGET, private_copy
from morphwheel.plugins.api import (
    ActiveContentError,
    PasswordProtectedError,
    UnreadableInputError,
)

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from office_files import OD, docx_parts, rels, write, xlsx_parts

HYPERLINK_STRICT = "http://purl.oclc.org/ooxml/officeDocument/relationships/hyperlink"


def copy_of(tmp_path: Path, parts: dict[str, str | bytes], name: str = "a.docx") -> Path:
    source = write(tmp_path / name, parts)
    copy = tmp_path / f"copy-{name}"
    private_copy(source, copy)
    return copy


def read(path: Path, member: str) -> str:
    with zipfile.ZipFile(path) as z:
        return z.read(member).decode("utf-8")


def test_a_plain_file_is_copied_part_for_part(tmp_path: Path) -> None:
    parts = docx_parts()
    source = write(tmp_path / "a.docx", parts)
    copy = tmp_path / "copy.docx"
    assert private_copy(source, copy) == 0
    with zipfile.ZipFile(copy) as z:
        assert {n: z.read(n) for n in z.namelist()} == {
            n: d.encode() if isinstance(d, str) else d for n, d in parts.items()
        }


def test_a_linked_picture_points_nowhere_and_the_rest_is_kept(tmp_path: Path) -> None:
    parts = docx_parts(linked="http://127.0.0.1:9/linked.png")
    source = write(tmp_path / "a.docx", parts)
    copy = tmp_path / "copy.docx"
    assert private_copy(source, copy) == 1
    text = read(copy, "word/_rels/document.xml.rels")
    assert "127.0.0.1" not in text
    assert f'Target="{BLOCKED_TARGET}"' in text
    assert 'Id="rIdL"' in text  # the picture's id still resolves: the document is unchanged
    assert read(copy, "word/document.xml") == parts["word/document.xml"]


@pytest.mark.parametrize(
    "row",
    [
        ("rIdT", "attachedTemplate", "http://example.com/t.dotm", "External"),
        ("rIdT", "attachedTemplate", r"\\server\share\t.dotm", "External"),
        ("rIdT", "attachedTemplate", "file:///C:/t.dotm", "External"),
        # Absolute, but not marked external: still outward.
        ("rIdT", "image", "http://example.com/p.png", None),
        ("rIdT", "image", "//server/share/p.png", None),
        ("rIdT", "image", r"C:\pictures\p.png", None),
        ("rIdT", "oleObject", "http://example.com/x.xlsx", "external"),  # case
    ],
)
def test_every_outward_target_is_blocked(
    tmp_path: Path, row: tuple[str, str, str, str | None]
) -> None:
    parts = docx_parts() | {"word/_rels/settings.xml.rels": rels(row)}
    text = read(copy_of(tmp_path, parts), "word/_rels/settings.xml.rels")
    assert row[2] not in text
    assert BLOCKED_TARGET in text


def test_single_quoted_attributes_are_read_like_double_ones(tmp_path: Path) -> None:
    """A parser, not a pattern: the spike's regex would have missed this one."""
    part = (
        "<?xml version='1.0'?><Relationships xmlns='http://schemas.openxmlformats.org/package/"
        f"2006/relationships'><Relationship TargetMode='External' Id='r1' Type='{OD}/image' "
        "Target='http://example.com/p.png'/></Relationships>"
    )
    text = read(
        copy_of(tmp_path, docx_parts() | {"word/_rels/x.xml.rels": part}), "word/_rels/x.xml.rels"
    )
    assert "example.com" not in text


def test_hyperlinks_are_kept(tmp_path: Path) -> None:
    part = rels(("r1", "hyperlink", "https://example.com/", "External")).replace(
        f'"{OD}/hyperlink"', f'"{OD}/hyperlink"'
    )
    strict = part.replace(f"{OD}/hyperlink", HYPERLINK_STRICT)
    copy = copy_of(
        tmp_path, docx_parts() | {"word/_rels/a.xml.rels": part, "word/_rels/b.xml.rels": strict}
    )
    assert "https://example.com/" in read(copy, "word/_rels/a.xml.rels")
    assert "https://example.com/" in read(copy, "word/_rels/b.xml.rels")


def test_a_type_that_only_contains_hyperlink_is_not_one(tmp_path: Path) -> None:
    part = rels(("r1", "hyperlinkTemplate", "http://example.com/t", "External"))
    assert "example.com" not in read(
        copy_of(tmp_path, docx_parts() | {"x/_rels/a.rels": part}), "x/_rels/a.rels"
    )


def test_a_rels_part_is_found_whatever_its_case_or_encoding(tmp_path: Path) -> None:
    row = ("r1", "image", "http://example.com/p.png", "External")
    for name in ("word/_rels/A.XML.RELS", "word/_rels/a.xml%2Erels"):
        copy = copy_of(tmp_path, docx_parts() | {name: rels(row)}, name=f"{len(name)}.docx")
        assert "example.com" not in read(copy, name), name


@pytest.mark.parametrize(
    ("extra", "where"),
    [
        ({"word/vbaProject.bin": b"\x00"}, "vbaproject"),
        ({"word/vbaData.xml": "<x/>"}, "vbadata"),
        ({"word/activeX/activeX1.xml": "<x/>"}, "activex"),
        ({"WORD/ACTIVEX/activeX1.bin": b"\x00"}, "activex"),
    ],
)
def test_macros_and_controls_are_refused(
    tmp_path: Path, extra: dict[str, str | bytes], where: str
) -> None:
    with pytest.raises(ActiveContentError, match=where):
        copy_of(tmp_path, docx_parts() | extra)
    assert not (tmp_path / "copy-a.docx").exists()


def altchunk_parts(content_type: str = "text/html") -> dict[str, str | bytes]:
    """A .docx that imports ``afchunk.htm`` (S19 review: Word fetched its picture)."""
    parts = docx_parts()
    parts["[Content_Types].xml"] = str(parts["[Content_Types].xml"]).replace(
        "</Types>", f'<Default Extension="htm" ContentType="{content_type}"/></Types>'
    )
    parts["word/afchunk.htm"] = '<html><body><img src="http://127.0.0.1:9/x.png"></body></html>'
    parts["word/_rels/document.xml.rels"] = rels(("rIdC", "aFChunk", "afchunk.htm", None))
    return parts


def test_an_embedded_web_page_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ActiveContentError, match="altChunk"):
        copy_of(tmp_path, altchunk_parts())
    assert not (tmp_path / "copy-a.docx").exists()


def test_an_altchunk_is_refused_whatever_its_parts_type(tmp_path: Path) -> None:
    with pytest.raises(ActiveContentError, match="altChunk"):
        copy_of(tmp_path, altchunk_parts("application/octet-stream"))


@pytest.mark.parametrize(
    "content_type",
    ["text/html", "application/xhtml+xml", "message/rfc822", "application/rtf", "text/rtf"],
)
def test_a_part_declared_as_a_foreign_document_is_refused(
    tmp_path: Path, content_type: str
) -> None:
    parts = docx_parts()
    parts["[Content_Types].xml"] = str(parts["[Content_Types].xml"]).replace(
        "</Types>", f'<Default Extension="x" ContentType="{content_type}"/></Types>'
    )
    with pytest.raises(ActiveContentError, match=content_type.replace("+", r"\+")):
        copy_of(tmp_path, parts)


def test_a_damaged_compressed_part_is_unreadable(tmp_path: Path) -> None:
    source = write(tmp_path / "a.docx", docx_parts(linked="http://127.0.0.1:9/p.png"))
    data = bytearray(source.read_bytes())
    with zipfile.ZipFile(source) as z:
        info = z.getinfo("word/document.xml")
    start = info.header_offset + 30 + len(info.filename) + len(info.extra)
    data[start : start + 8] = bytes([0xFF]) * 8  # the deflate stream's first bytes
    source.write_bytes(bytes(data))
    with pytest.raises(UnreadableInputError):
        private_copy(source, tmp_path / "copy.docx")


def test_namespaced_attributes_are_written_back_as_valid_xml(tmp_path: Path) -> None:
    parts = docx_parts(linked="http://127.0.0.1:9/p.png")
    parts["word/_rels/document.xml.rels"] = str(parts["word/_rels/document.xml.rels"]).replace(
        'TargetMode="External"',
        'TargetMode="External" xml:space="preserve" xmlns:x="urn:x" x:extra="1"',
    )
    copy = copy_of(tmp_path, parts)
    text = read(copy, "word/_rels/document.xml.rels")
    import xml.etree.ElementTree as ET

    (row,) = ET.fromstring(text)  # parses
    assert row.get("Target") == BLOCKED_TARGET
    assert row.get("{http://www.w3.org/XML/1998/namespace}space") == "preserve"
    assert "urn:x" not in text  # unknown namespaced attributes are left out


def test_a_renamed_docm_is_refused_by_its_content_type(tmp_path: Path) -> None:
    parts = docx_parts()
    types = str(parts["[Content_Types].xml"]).replace(
        "wordprocessingml.document.main+xml", "wordprocessingml.document.macroEnabled.main+xml"
    )
    assert types != parts["[Content_Types].xml"]
    with pytest.raises(ActiveContentError):
        copy_of(tmp_path, parts | {"[Content_Types].xml": types})


def test_an_encrypted_package_is_password_protected(tmp_path: Path) -> None:
    ole2 = (
        b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 600 + "EncryptedPackage".encode("utf-16-le")
    )
    (tmp_path / "a.docx").write_bytes(ole2)
    with pytest.raises(PasswordProtectedError):
        private_copy(tmp_path / "a.docx", tmp_path / "copy.docx")


def test_the_encrypted_marker_is_found_across_a_chunk_boundary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(clean, "_CHUNK", 16)
    marker = "EncryptedPackage".encode("utf-16-le")
    for offset in range(0, 40):
        data = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x01" * offset + marker
        (tmp_path / "a.docx").write_bytes(data)
        assert clean._holds(tmp_path / "a.docx", marker), offset


def test_another_ole2_file_is_an_old_format_renamed(tmp_path: Path) -> None:
    (tmp_path / "a.docx").write_bytes(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 1024)
    with pytest.raises(UnreadableInputError):
        private_copy(tmp_path / "a.docx", tmp_path / "copy.docx")


@pytest.mark.parametrize(
    "data",
    [b"not a zip at all", b"PK\x03\x04truncated", b""],
)
def test_a_file_that_isnt_an_archive_is_unreadable(tmp_path: Path, data: bytes) -> None:
    (tmp_path / "a.docx").write_bytes(data)
    with pytest.raises(UnreadableInputError):
        private_copy(tmp_path / "a.docx", tmp_path / "copy.docx")


def test_an_archive_without_content_types_is_not_an_office_file(tmp_path: Path) -> None:
    parts = docx_parts()
    del parts["[Content_Types].xml"]
    with pytest.raises(UnreadableInputError, match="Content_Types"):
        copy_of(tmp_path, parts)


@pytest.mark.parametrize(
    "part",
    [
        "<not xml",
        f'<Other xmlns="{OD}"/>',
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><x/></Relationships>',
    ],
)
def test_a_relationship_part_that_isnt_one_is_refused(tmp_path: Path, part: str) -> None:
    with pytest.raises(UnreadableInputError):
        copy_of(tmp_path, docx_parts() | {"word/_rels/x.xml.rels": part})


def test_the_limits(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(clean, "MAX_MEMBERS", 4)
    with pytest.raises(UnreadableInputError, match="parts"):
        copy_of(tmp_path, docx_parts() | {"a": "1"}, name="members.docx")
    monkeypatch.setattr(clean, "MAX_MEMBERS", 100)
    monkeypatch.setattr(clean, "MAX_UNPACKED", 1000)
    with pytest.raises(UnreadableInputError, match="unpack"):
        copy_of(tmp_path, docx_parts() | {"big.bin": b"\x00" * 2000}, name="size.docx")
    monkeypatch.setattr(clean, "MAX_UNPACKED", 10**9)
    monkeypatch.setattr(clean, "MAX_RELS", 100)
    with pytest.raises(UnreadableInputError, match="relationship part larger"):
        copy_of(tmp_path, docx_parts(linked="http://example.com/" + "x" * 200), name="rels.docx")


def test_an_xlsx_is_cleaned_the_same_way(tmp_path: Path) -> None:
    row = ("r1", "externalLinkPath", r"\\server\share\book.xlsx", "External")
    parts = xlsx_parts() | {"xl/externalLinks/_rels/externalLink1.xml.rels": rels(row)}
    copy = copy_of(tmp_path, parts, name="a.xlsx")
    assert "server" not in read(copy, "xl/externalLinks/_rels/externalLink1.xml.rels")


def test_the_copy_is_a_new_file_and_never_replaces_one(tmp_path: Path) -> None:
    source = write(tmp_path / "a.docx", docx_parts())
    (tmp_path / "taken.docx").write_bytes(b"keep")
    with pytest.raises(FileExistsError):
        private_copy(source, tmp_path / "taken.docx")
    assert (tmp_path / "taken.docx").read_bytes() == b"keep"
