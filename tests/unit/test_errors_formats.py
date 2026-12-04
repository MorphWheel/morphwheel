"""Tests for ``core.errors`` and ``core.formats``.

Real image bytes are produced with Pillow (a test dependency; core itself never imports it).
"""

from __future__ import annotations

import io
import struct
from pathlib import Path

import pytest
from PIL import Image

from morphwheel.core.errors import SEVERITY, ErrorCode, Severity, severity
from morphwheel.core.formats import (
    EXTENSIONS,
    IN_A_CONTAINER,
    OUTPUT_EXTENSION,
    Container,
    Family,
    FileInfo,
    FormatId,
    Sniff,
    format_from_path,
    sniff,
)

# --------------------------------------------------------------------------- errors


def test_every_error_code_has_a_severity() -> None:
    assert set(SEVERITY) == set(ErrorCode)


def test_only_source_changed_is_critical() -> None:
    assert [c for c in ErrorCode if severity(c) is Severity.CRITICAL] == [ErrorCode.SOURCE_CHANGED]
    assert severity(ErrorCode.NOT_SMALLER) is Severity.INFO


# --------------------------------------------------------------------------- extensions


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("a.JPG", FormatId.JPEG),
        ("a.jpeg", FormatId.JPEG),
        ("a.PNG", FormatId.PNG),
        ("a.heif", FormatId.HEIC),
        ("a.HEIC", FormatId.HEIC),
        ("a.tif", FormatId.TIFF),
        ("a.webp", FormatId.WEBP),
        ("a.txt", None),
        ("noext", None),
        ("Report.DOCX", FormatId.DOCX),
        ("old.doc", FormatId.DOC),
        ("a.rtf", FormatId.RTF),
        ("sheet.xlsx", FormatId.XLSX),
        ("sheet.xls", FormatId.XLS),
        ("data.csv", FormatId.CSV),
        ("deck.pptx", FormatId.PPTX),
        ("deck.ppt", FormatId.PPT),
        ("macro.docm", None),  # macro-enabled files are not known formats on purpose
        ("macro.xlsm", None),
        ("macro.pptm", None),
    ],
)
def test_format_from_path(name: str, expected: FormatId | None) -> None:
    assert format_from_path(Path(name)) == expected


def test_every_format_has_an_output_extension_that_maps_back() -> None:
    assert set(OUTPUT_EXTENSION) == set(FormatId)
    for fmt, ext in OUTPUT_EXTENSION.items():
        assert EXTENSIONS[ext] is fmt


def test_file_info_from_path_and_sniff_override() -> None:
    info = FileInfo.from_path(Path(r"C:\x\photo.jpg"))
    assert info.format is FormatId.JPEG
    assert info.animated is None

    really_png = info.with_sniff(Sniff(FormatId.PNG, False))
    assert really_png.format is FormatId.PNG
    assert really_png.animated is False

    unknown_bytes = info.with_sniff(Sniff(None, None))
    assert unknown_bytes.format is FormatId.JPEG  # the extension stays when the bytes aren't known

    folder = FileInfo.from_path(Path(r"C:\x\photos.png"), is_dir=True)
    assert folder.format is None


# --------------------------------------------------------------------------- sniffing


def _encode(fmt: str, frames: int = 1, **kwargs: object) -> bytes:
    images = [Image.new("RGB", (16, 16), (i * 60 % 256, 100, 200)) for i in range(frames)]
    buf = io.BytesIO()
    if frames > 1:
        images[0].save(buf, fmt, save_all=True, append_images=images[1:], **kwargs)
    else:
        images[0].save(buf, fmt, **kwargs)
    return buf.getvalue()


@pytest.mark.parametrize(
    ("pil_format", "frames", "expected"),
    [
        ("JPEG", 1, Sniff(FormatId.JPEG, False)),
        ("PNG", 1, Sniff(FormatId.PNG, False)),
        ("PNG", 3, Sniff(FormatId.PNG, True)),  # APNG
        ("GIF", 1, Sniff(FormatId.GIF, False)),
        ("GIF", 3, Sniff(FormatId.GIF, True)),
        ("WEBP", 1, Sniff(FormatId.WEBP, False)),
        ("WEBP", 3, Sniff(FormatId.WEBP, True)),
        ("AVIF", 1, Sniff(FormatId.AVIF, False)),
        ("TIFF", 1, Sniff(FormatId.TIFF, False)),
        ("BMP", 1, Sniff(FormatId.BMP, False)),
        ("ICO", 1, Sniff(FormatId.ICO, False)),
        ("PDF", 1, Sniff(FormatId.PDF, False)),
    ],
)
def test_sniff_real_images(pil_format: str, frames: int, expected: Sniff) -> None:
    assert sniff(_encode(pil_format, frames)) == expected


def test_sniff_animated_avif() -> None:
    assert sniff(_encode("AVIF", 3)) == Sniff(FormatId.AVIF, True)


def test_sniff_heic() -> None:
    pillow_heif = pytest.importorskip("pillow_heif")
    pillow_heif.register_heif_opener()
    assert sniff(_encode("HEIF")) == Sniff(FormatId.HEIC, False)


def test_sniff_bytes_win_over_a_misleading_extension() -> None:
    png_bytes = _encode("PNG")
    info = FileInfo.from_path(Path("not-really.jpg")).with_sniff(sniff(png_bytes))
    assert info.format is FormatId.PNG


def test_sniff_truncated_animated_gif_is_unknown_or_animated() -> None:
    data = _encode("GIF", 3)
    first_frame_only = data[: data.index(b"\x2c") + 12]  # cut inside the first image
    assert sniff(first_frame_only).animated in (None, True)


@pytest.mark.parametrize(
    "junk",
    [
        b"",
        b"hello world",
        b"\x00" * 64,
        b"RIFF\x00\x00\x00\x00AVI ",
        b"BMW 3 Series price list, 2026 edition\r\n",  # RF-14: "BM" alone is not a bitmap
        b"BM" + b"\x00" * 30,
        b"BM" + b"\x00" * 10,  # too short for a DIB header
    ],
)
def test_sniff_unknown(junk: bytes) -> None:
    assert sniff(junk) == Sniff(None, None)


@pytest.mark.parametrize("dib_header_size", [12, 40, 52, 56, 64, 108, 124])
def test_sniff_bmp_by_its_dib_header(dib_header_size: int) -> None:
    """The DIB header sizes Pillow's BMP reader accepts: OS/2 v1 up to BITMAPV5HEADER."""
    header = b"BM" + struct.pack("<IHHII", 1000, 0, 0, 14 + dib_header_size, dib_header_size)
    assert sniff(header + b"\x00" * 64) == Sniff(FormatId.BMP, False)


def test_every_format_has_the_label_the_wheel_shows_and_the_builtin_manifest_agrees() -> None:
    from morphwheel.plugins.manifest import builtin_manifest

    assert FormatId.JPEG.label == "JPG"
    assert [f.label for f in FormatId] == [
        "JPG",
        "PNG",
        "WebP",
        "AVIF",
        "HEIC",
        "BMP",
        "TIFF",
        "GIF",
        "ICO",
        "PDF",
        "Word",
        "DOC",
        "RTF",
        "Excel",
        "XLS",
        "CSV",
        "PowerPoint",
        "PPT",
    ]
    for target in builtin_manifest().targets:
        if target.output_format is not None:
            assert target.label == target.output_format.label, target.id


# --------------------------------------------------------------------------- families, documents


def test_every_format_has_one_family() -> None:
    images = {f for f in FormatId if f.family is Family.IMAGE}
    assert images == {
        FormatId.JPEG,
        FormatId.PNG,
        FormatId.WEBP,
        FormatId.AVIF,
        FormatId.HEIC,
        FormatId.BMP,
        FormatId.TIFF,
        FormatId.GIF,
        FormatId.ICO,
    }
    assert FormatId.PDF.family is Family.PDF
    assert {f for f in FormatId if f.family is Family.WORD} == {
        FormatId.DOCX,
        FormatId.DOC,
        FormatId.RTF,
    }
    assert {f for f in FormatId if f.family is Family.EXCEL} == {
        FormatId.XLSX,
        FormatId.XLS,
        FormatId.CSV,
    }
    assert {f for f in FormatId if f.family is Family.POWERPOINT} == {FormatId.PPTX, FormatId.PPT}


def test_an_office_file_is_known_by_its_container_only() -> None:
    assert sniff(b"PK\x03\x04" + b"\x00" * 40) == Sniff(None, None, Container.ZIP)
    assert sniff(bytes.fromhex("d0cf11e0a1b11ae1") + b"\x00" * 40) == Sniff(
        None, None, Container.OLE2
    )
    assert sniff(b"{\\rtf1\\ansi") == Sniff(FormatId.RTF, False)
    assert sniff(b"PK\x05\x06") == Sniff(None, None)  # an empty archive is not a document


@pytest.mark.parametrize("fmt", sorted(IN_A_CONTAINER))
def test_a_name_that_claims_an_office_file_needs_a_container(fmt: FormatId) -> None:
    info = FileInfo.from_path(Path("C:/x/file" + OUTPUT_EXTENSION[fmt]))
    assert info.format is fmt  # the extension decides until the bytes are read
    for container in Container:  # a password turns a .docx into an OLE2 file: both are fine
        confirmed = info.with_sniff(Sniff(None, None, container))
        assert confirmed.format is fmt
        assert confirmed.sniffed
    junk = info.with_sniff(Sniff(None, None))
    assert junk.format is None  # not a document: the wheel says so, nothing is offered
    assert junk.sniffed
    assert info.with_sniff(Sniff(FormatId.PDF, False)).format is FormatId.PDF  # the bytes win


@pytest.mark.parametrize("fmt", [FormatId.RTF, FormatId.CSV, FormatId.JPEG, FormatId.PDF])
def test_other_formats_keep_their_extension_over_unknown_bytes(fmt: FormatId) -> None:
    info = FileInfo.from_path(Path("C:/x/file" + OUTPUT_EXTENSION[fmt]))
    assert info.with_sniff(Sniff(None, None)).format is fmt
    assert info.with_sniff(Sniff(None, None, Container.ZIP)).format is fmt  # as before S16
