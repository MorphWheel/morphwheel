"""The PDF tools against inputs that carry more than a viewer shows, or less than they claim:
hidden layers, AES encryption, a photo's hidden data, color-keyed transparency (S17, RD-69).

Each case here was found by a code review of the first version, which got it wrong.
"""

from __future__ import annotations

import io
from pathlib import Path

import pypdfium2 as pdfium
import pytest
from PIL import Image
from pypdf import PdfReader

from morphwheel.builtin.pdf_tools import combine as combine_tool
from morphwheel.builtin.pillow_images.converter import flatten, is_animated
from morphwheel.core.errors import ErrorCode
from morphwheel.core.jobs import TaskStatus
from morphwheel.engine import worker_main
from morphwheel.engine.worker_main import Progress

from .test_pdf_tools import (
    COMBINE,
    PAGES_JPEG,
    PAGES_PNG,
    damaged_pdf,
    make_pdf,
    ok,
    picture,
    rendered,
    run,
    save,
    stream,
    task,
    tree,
    xobject,
)

FIXTURES = Path(__file__).parent.parent / "fixtures" / "pdf"
GREEN, RED = (0, 255, 0), (255, 0, 0)


# --------------------------------------------------------------------------- layers
def layered_pdf(folder: Path, name: str, default: str) -> Path:
    """One page: green, and over it a red layer. ``default`` is the layer configuration's body,
    which says whether the red layer is shown."""
    content = b"0 1 0 rg 0 0 200 300 re f /OC /L1 BDC 1 0 0 rg 0 0 200 300 re f EMC"
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R /OCProperties << /OCGs [5 0 R] /D << "
        + default.encode()
        + b" >> >> >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 300] /Contents 4 0 R "
        b"/Resources << /Properties << /L1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n" % len(content) + content + b"\nendstream",
        b"<< /Type /OCG /Name (Draft) >>",
    ]
    body = b"%PDF-1.7\n"
    offsets = []
    for number, obj in enumerate(objects, start=1):
        offsets.append(len(body))
        body += b"%d 0 obj\n" % number + obj + b"\nendobj\n"
    xref = len(body)
    body += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    body += b"".join(b"%010d 00000 n \n" % o for o in offsets)
    body += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
        len(objects) + 1,
        xref,
    )
    folder.mkdir(exist_ok=True)
    path = folder / name
    path.write_bytes(body)
    return path


def color(pdf: Path, page: int) -> tuple[int, ...]:
    got = rendered(pdf, page).getpixel((100, 150))
    assert isinstance(got, tuple)
    return got


def near(got: tuple[int, ...], want: tuple[int, int, int]) -> bool:
    return max(abs(g - w) for g, w in zip(got, want, strict=True)) <= 3


def test_a_hidden_layer_stays_hidden_and_a_shown_one_stays_shown(tmp_path: Path) -> None:
    """pypdf copies pages, not the document's layer settings; without them every layer shows."""
    d = tmp_path / "d"
    plain = make_pdf(d, "a.pdf", [(9, 9, 9)])
    off = layered_pdf(d, "off.pdf", "/OFF [5 0 R]")
    base_off = layered_pdf(d, "base-off.pdf", "/BaseState /OFF")
    base_off_on = layered_pdf(d, "base-off-on.pdf", "/BaseState /OFF /ON [5 0 R]")
    shown = layered_pdf(d, "shown.pdf", "/Order [5 0 R]")
    sources = [plain, off, base_off, base_off_on, shown]
    want = [GREEN, GREEN, RED, RED]
    assert [near(color(p, 0), w) for p, w in zip(sources[1:], want, strict=True)] == [True] * 4
    out = ok(run(task(COMBINE, *sources)))
    assert [near(color(out, i + 1), w) for i, w in enumerate(want)] == [True] * 4
    properties = PdfReader(out).trailer["/Root"]["/OCProperties"]  # type: ignore[index]
    assert len(properties["/OCGs"]) == 4
    assert len(properties["/D"]["/OFF"]) == 2
    assert len(properties["/D"]["/Order"]) == 1  # the layer list of the one that had it


def test_a_combine_without_layers_declares_none(tmp_path: Path) -> None:
    d = tmp_path / "d"
    out = ok(run(task(COMBINE, make_pdf(d, "a.pdf", [(1, 1, 1)]), save(d, "b.png", picture()))))
    assert "/OCProperties" not in PdfReader(out).trailer["/Root"]  # type: ignore[operator]


# --------------------------------------------------------------------------- AES
def fixture(folder: Path, name: str) -> Path:
    folder.mkdir(exist_ok=True)
    path = folder / name
    path.write_bytes((FIXTURES / name).read_bytes())
    return path


@pytest.mark.parametrize("name", ["aes256-open.pdf", "aes256-locked.pdf"])
def test_an_aes_encrypted_pdf_is_password_protected_not_unreadable(
    tmp_path: Path, name: str
) -> None:
    """What current editors write. pypdf can't try even the empty password without a library
    that isn't bundled, and says so with an error of its own."""
    d = tmp_path / "d"
    locked = fixture(d, name)
    result = run(task(COMBINE, make_pdf(d, "plain.pdf", [(1, 2, 3)]), locked))
    assert result.error is ErrorCode.PASSWORD_PROTECTED
    assert result.culprit == locked
    assert tree(d) == [name, "plain.pdf"]


def test_pages_tell_an_aes_pdf_that_opens_from_one_that_needs_a_password(tmp_path: Path) -> None:
    d = tmp_path / "d"
    assert run(task(PAGES_JPEG, fixture(d, "aes256-open.pdf"))).status is TaskStatus.OK
    result = run(task(PAGES_JPEG, fixture(d, "aes256-locked.pdf")))
    assert result.error is ErrorCode.PASSWORD_PROTECTED


# --------------------------------------------------------------------------- a photo's hidden data
def phone_photo(folder: Path, name: str, *, orientation: int = 1) -> Path:
    """A JPEG as a phone writes it: EXIF with the device and the place, and a clip after it."""
    exif = Image.Exif()
    exif[0x010F] = "SecretCam"
    exif[0x0112] = orientation
    exif.get_ifd(0x8825)[1] = "N"
    exif.get_ifd(0x8825)[2] = (32.0, 5.0, 7.0)
    data = io.BytesIO()
    picture().save(data, "JPEG", quality=90, exif=exif, comment=b"a private note")
    folder.mkdir(exist_ok=True)
    path = folder / name
    path.write_bytes(data.getvalue() + b"MotionPhoto_Data" + bytes(range(256)) * 400)
    return path


def test_a_photo_goes_in_without_its_place_its_device_or_what_follows_it(tmp_path: Path) -> None:
    d = tmp_path / "d"
    photo = phone_photo(d, "photo.jpg")
    source = photo.read_bytes()
    assert b"SecretCam" in source
    out = ok(run(task(COMBINE, photo, save(d, "z.png", picture()))))
    result = out.read_bytes()
    for hidden in (b"SecretCam", b"Exif", b"MotionPhoto_Data", b"a private note"):
        assert hidden not in result, hidden
    assert out.stat().st_size < len(source) // 2  # the clip stayed behind
    assert xobject(out)["/Filter"] == "/DCTDecode"
    # And the image is the file's own, not encoded again: every decoded pixel is the same.
    with Image.open(io.BytesIO(stream(out))) as embedded, Image.open(photo) as original:
        assert embedded.tobytes() == original.tobytes()
    assert photo.read_bytes() == source


def test_a_turned_photo_is_still_upright_without_its_exif(tmp_path: Path) -> None:
    d = tmp_path / "d"
    out = ok(
        run(task(COMBINE, phone_photo(d, "photo.jpg", orientation=6), save(d, "z.png", picture())))
    )
    width, height = PdfReader(out).pages[0].mediabox.width, PdfReader(out).pages[0].mediabox.height
    assert width < height  # the 120x80 picture, on its side


def test_a_plain_jpeg_is_still_embedded_byte_for_byte(tmp_path: Path) -> None:
    d = tmp_path / "d"
    photo = save(d, "plain.jpg", picture(), quality=90)
    out = ok(run(task(COMBINE, photo, save(d, "z.png", picture()))))
    assert stream(out) == photo.read_bytes()


@pytest.mark.parametrize("progressive", [False, True])
def test_the_core_of_a_jpeg_decodes_to_the_same_pixels(progressive: bool) -> None:
    data = io.BytesIO()
    Image.effect_noise((300, 200), 60).convert("RGB").save(
        data, "JPEG", quality=85, progressive=progressive, comment=b"hello", icc_profile=b"x" * 300
    )
    core = combine_tool.jpeg_core(data.getvalue() + b"trailer")
    assert core is not None
    assert b"hello" not in core
    assert not core.endswith(b"trailer")
    with Image.open(io.BytesIO(core)) as a, Image.open(data) as b:
        assert a.tobytes() == b.tobytes()


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"\xff\xd8",
        b"not a jpeg at all",
        b"\xff\xd8\xff\xe0\xff\xff",
        b"\xff\xd8\xff\xda\x00\x02abc",
    ],
)
def test_a_jpeg_that_is_not_laid_out_as_expected_has_no_core(data: bytes) -> None:
    assert combine_tool.jpeg_core(data) is None


def two_image_jpeg(folder: Path, name: str) -> Path:
    """A JPEG with a second image after it, as phones write an HDR photo (MPO)."""
    folder.mkdir(exist_ok=True)
    path = folder / name
    picture().save(path, "MPO", save_all=True, append_images=[Image.new("RGB", (60, 40), RED)])
    with Image.open(path) as im:
        assert im.format == "MPO"
        assert getattr(im, "n_frames", 1) == 2
        assert not is_animated(im)
    return path


def test_a_photo_with_a_second_image_in_it_is_one_photo(tmp_path: Path) -> None:
    d = tmp_path / "d"
    photo = two_image_jpeg(d, "hdr.jpg")
    out = ok(run(task(COMBINE, photo, save(d, "z.png", picture()))))
    assert len(PdfReader(out).pages) == 2
    assert xobject(out)["/Filter"] == "/DCTDecode"
    with Image.open(io.BytesIO(stream(out))) as embedded:
        assert embedded.format == "JPEG"  # the photo alone; the second image stayed behind
        assert embedded.size == (120, 80)
    assert len(stream(out)) < photo.stat().st_size


# --------------------------------------------------------------------------- color keys
def keyed_png(folder: Path, name: str, mode: str) -> Path:
    """A PNG whose background is one color named as see-through (what PNG optimizers write)."""
    background = {"1": 0, "L": 100, "RGB": (10, 20, 30)}[mode]
    im = Image.new(mode, (40, 40), background)
    im.paste({"1": 1, "L": 200, "RGB": (200, 0, 0)}[mode], (0, 0, 20, 40))
    return save(folder, name, im, transparency=background)


@pytest.mark.parametrize("mode", ["1", "L", "RGB"])
def test_a_color_keyed_png_goes_on_white(tmp_path: Path, mode: str) -> None:
    d = tmp_path / "d"
    png = keyed_png(d, "keyed.png", mode)
    with Image.open(png) as im:
        assert "transparency" in im.info
        flat = flatten(im)
        assert flat.getpixel((30, 20)) == (255, 255, 255)  # image conversion (JPG, PDF) too
        if mode != "1":  # there the drawing itself is white
            assert flat.getpixel((5, 20)) != (255, 255, 255)
    out = ok(run(task(COMBINE, png, save(d, "z.jpg", picture()))))
    shown = rendered(out, 0, (40, 40))
    assert shown.getpixel((30, 20)) == (255, 255, 255)
    if mode != "1":
        assert shown.getpixel((5, 20)) != (255, 255, 255)


# --------------------------------------------------------------------------- failures
def test_a_refused_combine_holds_no_source(tmp_path: Path) -> None:
    """After a failure every source can be renamed at once: nothing was left open."""
    d = tmp_path / "d"
    plain = make_pdf(d, "plain.pdf", [(1, 2, 3)])
    for bad in (fixture(d, "aes256-locked.pdf"), damaged_pdf(d)):
        assert run(task(COMBINE, plain, bad)).status is TaskStatus.FAILED
        for source in (plain, bad):
            moved = source.with_name("moved-" + source.name)
            source.rename(moved)
            moved.rename(source)


def test_a_pdf_whose_forms_cannot_be_read_is_unreadable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(self: object) -> None:
        raise pdfium.PdfiumError("no forms")

    monkeypatch.setattr(pdfium.PdfDocument, "init_forms", broken)
    d = tmp_path / "d"
    src = make_pdf(d, "report.pdf", [(1, 2, 3)])
    result = run(task(PAGES_JPEG, src))
    assert result.error is ErrorCode.UNREADABLE
    assert tree(d) == ["report.pdf"]


# --------------------------------------------------------------------------- a long document
@pytest.mark.parametrize(("seconds", "every_page"), [(0.0, True), (3600.0, False)])
def test_slow_progress_is_still_reported_so_a_long_document_is_not_stopped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, seconds: float, every_page: bool
) -> None:
    """Only a progress message restarts a conversion's time limit. A page of a long PDF moves
    the fraction by less than the 5 % step, so time has to count too."""
    monkeypatch.setattr(worker_main, "_PROGRESS_SECONDS", seconds)
    d = tmp_path / "d"
    sent: list[object] = []
    ok(run(task(PAGES_PNG, make_pdf(d, "long.pdf", [(i, i, i) for i in range(60)])), sent))
    count = len([m for m in sent if isinstance(m, Progress)])
    assert (count >= 60) is every_page, count
