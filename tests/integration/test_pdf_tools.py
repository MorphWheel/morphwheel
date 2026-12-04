"""The builtin PDF tools on real files (S17): Combine, merge, and a PDF's pages as images.

Every input is generated here; nothing binary is checked in. The tasks go through
``run_task``, so the worker's own sequence is part of each test: every source fingerprinted
before and after, the output reserved, named and committed by the engine, never by the converter.
The PDFs under test are made by Pillow and pypdf, and the results are read back with pypdf and
rendered with PDFium, so the converter is never checked against itself alone.

Traceability (RD-63, RD-69): a JPEG's bytes embedded untouched, lossless sources stored
lossless, the page-size rule, PDFs merged page for page, an encrypted PDF refused and named,
a damaged input named, pages rendered at the asked resolution into a file or a folder.
"""

from __future__ import annotations

import io
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pypdfium2 as pdfium
import pytest
from PIL import Image, ImageChops, ImageCms, ImageDraw, ImageOps, ImageStat
from pypdf import PdfReader, PdfWriter

from morphwheel.builtin.pdf_tools import combine as combine_tool
from morphwheel.builtin.pdf_tools import converter as pdf_tools
from morphwheel.builtin.pdf_tools import pages as pages_tool
from morphwheel.core.catalog import Target
from morphwheel.core.errors import ErrorCode
from morphwheel.core.formats import FormatId
from morphwheel.core.jobs import Task, TaskResult, TaskStatus
from morphwheel.engine.undo import UndoRegistry, UndoStatus
from morphwheel.engine.worker_main import Progress, run_task
from morphwheel.engine.worker_pool import WorkerPool
from morphwheel.plugins.api import ConversionError
from morphwheel.plugins.loader import ConverterCache, PluginSpec
from morphwheel.plugins.manifest import PDF_TOOLS_PLUGIN_ID, bundled_manifest

from .conftest import Collector

pytestmark = pytest.mark.integration

MANIFEST = bundled_manifest(PDF_TOOLS_PLUGIN_ID)
TARGETS: dict[str, Target] = {t.id: t for t in MANIFEST.targets}
SPEC = PluginSpec(MANIFEST.plugin.id, MANIFEST.plugin.entry, None)
SPECS = {SPEC.plugin_id: SPEC}
COMBINE, PAGES_JPEG, PAGES_PNG = "combine", "pages_jpeg", "pages_png"
A4 = (595.2, 841.92)  # 2480 x 3508 pixels at 300 dpi


# --------------------------------------------------------------------------- helpers
def picture(size: tuple[int, int] = (120, 80), mode: str = "RGB") -> Image.Image:
    """Four flat quarters and a corner marker: every turn and mirror of it is told apart, and a
    JPEG of it differs from the original by very little."""
    im = Image.new("RGB", size, (250, 250, 250))
    draw = ImageDraw.Draw(im)
    w, h = size
    draw.rectangle((0, 0, w // 2, h // 2), fill=(200, 30, 30))
    draw.rectangle((w // 2, 0, w, h // 2), fill=(30, 160, 30))
    draw.rectangle((0, h // 2, w // 2, h), fill=(30, 30, 200))
    draw.rectangle((w // 2, h // 2, w, h), fill=(220, 200, 40))
    draw.rectangle((0, 0, w // 6, h // 6), fill=(0, 0, 0))
    return im if mode == "RGB" else im.convert(mode)


def save(folder: Path, name: str, im: Image.Image, **kw: object) -> Path:
    folder.mkdir(exist_ok=True)
    path = folder / name
    im.save(path, **kw)
    return path


def make_pdf(folder: Path, name: str, colors: list[tuple[int, int, int]], **kw: object) -> Path:
    """A PDF with one flat-colored page per color, written by Pillow (not by the converter)."""
    pages = [Image.new("RGB", (200, 300), c) for c in colors]
    folder.mkdir(exist_ok=True)
    path = folder / name
    pages[0].save(path, "PDF", save_all=True, append_images=pages[1:], resolution=72.0, **kw)
    return path


def encrypted(source: Path, name: str, user_password: str) -> Path:
    writer = PdfWriter(clone_from=source)
    writer.encrypt(user_password, owner_password="owner", algorithm="RC4-128")
    path = source.with_name(name)
    with path.open("wb") as f:
        writer.write(f)
    return path


def task(target: str, first: Path, *more: Path, **options: object) -> Task:
    return Task(
        "job",
        1,
        first,
        TARGETS[target],
        first.parent.parent / "fallback",
        options=options,
        source_format=FormatId.PDF,
        more_sources=more,
    )


def run(t: Task, sent: list[object] | None = None) -> TaskResult:
    return run_task(t, ConverterCache(), SPECS, send=sent.append if sent is not None else None)


def ok(result: TaskResult) -> Path:
    assert result.status is TaskStatus.OK, result.detail
    assert result.output is not None
    return result.output.path


def tree(folder: Path) -> list[str]:
    return sorted(str(p.relative_to(folder)).replace("\\", "/") for p in folder.rglob("*"))


def boxes(pdf: Path) -> list[tuple[float, float]]:
    reader = PdfReader(pdf)
    return [(float(p.mediabox.width), float(p.mediabox.height)) for p in reader.pages]


def xobject(pdf: Path, page: int = 0) -> dict[str, object]:
    """The image object on a page, as pypdf reads it."""
    resources = PdfReader(pdf).pages[page]["/Resources"]
    return dict(resources["/XObject"]["/Im0"].get_object())  # type: ignore[index]


def stream(pdf: Path, page: int = 0) -> bytes:
    """The image's stored bytes, as they are in the file (pypdf's ``images`` re-encode)."""
    resources = PdfReader(pdf).pages[page]["/Resources"]
    (image,) = resources["/XObject"].values()  # type: ignore[index]
    data: bytes = image.get_object()._data
    return data


def rendered(pdf: Path, page: int = 0, size: tuple[int, int] | None = None) -> Image.Image:
    """The page as PDFium draws it, at ``size`` pixels (or 72 dpi)."""
    document = pdfium.PdfDocument(pdf.read_bytes())
    try:
        p = document[page]
        scale = 1.0 if size is None else size[0] / p.get_width()
        image: Image.Image = p.render(scale=scale).to_pil().convert("RGB")
    finally:
        document.close()
    return image if size is None else image.resize(size)


def difference(a: Image.Image, b: Image.Image) -> float:
    """The mean absolute difference of two images of one size, per channel, 0 to 255."""
    assert a.size == b.size
    stat = ImageStat.Stat(ImageChops.difference(a.convert("RGB"), b.convert("RGB")))
    return max(stat.mean)


# --------------------------------------------------------------------------- combine: JPEG
def test_a_jpeg_is_embedded_as_the_files_own_bytes(tmp_path: Path) -> None:
    d = tmp_path / "d"
    a = save(d, "a.jpg", picture(), quality=85)
    b = save(d, "b.jpg", picture((90, 140), "L"), quality=70)
    before = a.read_bytes(), b.read_bytes()
    out = ok(run(task(COMBINE, a, b)))
    assert out == d / "a (combined).pdf"  # named after the first file, beside it
    reader = PdfReader(out)
    assert len(reader.pages) == 2
    assert stream(out, 0) == before[0]  # not re-encoded
    assert stream(out, 1) == before[1]
    assert xobject(out, 0)["/Filter"] == "/DCTDecode"
    assert xobject(out, 0)["/ColorSpace"] == "/DeviceRGB"
    assert xobject(out, 1)["/ColorSpace"] == "/DeviceGray"
    assert (a.read_bytes(), b.read_bytes()) == before
    assert tree(d) == ["a (combined).pdf", "a.jpg", "b.jpg"]
    assert difference(rendered(out, 0, (120, 80)), picture()) < 4


@pytest.mark.parametrize("orientation", range(1, 9))
def test_a_turned_jpeg_is_shown_upright_without_being_reencoded(
    tmp_path: Path, orientation: int
) -> None:
    """EXIF orientation is applied by the page's matrix; the stream is still the file."""
    d = tmp_path / "d"
    exif = Image.Exif()
    exif[0x0112] = orientation
    src = save(d, "turned.jpg", picture(), quality=92, exif=exif.tobytes())
    other = save(d, "z.jpg", picture(), quality=92)
    out = ok(run(task(COMBINE, src, other)))
    assert stream(out) == combine_tool.jpeg_core(src.read_bytes())  # the image, without its EXIF
    assert b"Exif" not in stream(out)
    with Image.open(src) as im:
        upright = ImageOps.exif_transpose(im)
        assert upright is not None
        upright.load()
    width, height = boxes(out)[0]
    assert (width > height) == (upright.width > upright.height)  # the page turned with it
    assert difference(rendered(out, 0, upright.size), upright) < 4


def test_a_jpegs_color_profile_travels_with_it(tmp_path: Path) -> None:
    d = tmp_path / "d"
    profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    with_profile = save(d, "p.jpg", picture(), icc_profile=profile)
    plain = save(d, "q.jpg", picture())
    broken = save(d, "r.jpg", picture(), icc_profile=b"not a profile at all" * 10)
    out = ok(run(task(COMBINE, with_profile, plain, broken)))
    space = xobject(out, 0)["/ColorSpace"]
    assert space[0] == "/ICCBased"  # type: ignore[index]
    stream = space[1].get_object()  # type: ignore[index]
    assert stream.get_data() == profile
    assert (stream["/N"], stream["/Alternate"]) == (3, "/DeviceRGB")
    assert xobject(out, 1)["/ColorSpace"] == "/DeviceRGB"
    assert xobject(out, 2)["/ColorSpace"] == "/DeviceRGB"  # a profile that isn't one is left out
    assert difference(rendered(out, 0, (120, 80)), picture()) < 6


def test_a_cmyk_jpeg_is_reencoded_as_rgb(tmp_path: Path) -> None:
    d = tmp_path / "d"
    cmyk = save(d, "print.jpg", picture().convert("CMYK"), quality=95)
    other = save(d, "z.jpg", picture())
    out = ok(run(task(COMBINE, cmyk, other)))
    image = xobject(out, 0)
    assert (image["/Filter"], image["/ColorSpace"]) == ("/DCTDecode", "/DeviceRGB")
    assert stream(out) != cmyk.read_bytes()
    assert difference(rendered(out, 0, (120, 80)), picture()) < 12


# --------------------------------------------------------------------------- combine: lossless
@pytest.mark.parametrize(
    ("name", "fmt"), [("a.png", "PNG"), ("a.bmp", "BMP"), ("a.tiff", "TIFF"), ("a.gif", "GIF")]
)
def test_a_lossless_image_keeps_every_pixel(tmp_path: Path, name: str, fmt: str) -> None:
    d = tmp_path / "d"
    original = picture()
    if fmt == "GIF":  # a GIF holds a palette image: compare with what it really stores
        original = original.quantize(64).convert("RGB")
    src = save(d, name, original, format=fmt)
    out = ok(run(task(COMBINE, src, save(d, "z.jpg", picture()))))
    assert xobject(out)["/Filter"] == "/FlateDecode"
    stored = PdfReader(out).pages[0].images[0].image
    assert stored is not None
    assert difference(stored, original) == 0
    assert difference(rendered(out, 0, original.size), original) < 2


def test_one_bit_and_grey_stay_what_they_are(tmp_path: Path) -> None:
    d = tmp_path / "d"
    bitmap = Image.new("1", (203, 77), 1)  # a width that isn't a whole number of bytes
    ImageDraw.Draw(bitmap).rectangle((10, 10, 120, 40), fill=0)
    grey = picture(mode="L")
    one = save(d, "scan.png", bitmap)
    two = save(d, "grey.png", grey)
    out = ok(run(task(COMBINE, one, two)))
    first, second = xobject(out, 0), xobject(out, 1)
    assert (first["/ColorSpace"], first["/BitsPerComponent"]) == ("/DeviceGray", 1)
    assert (second["/ColorSpace"], second["/BitsPerComponent"]) == ("/DeviceGray", 8)
    assert difference(rendered(out, 0, bitmap.size), bitmap.convert("RGB")) < 1
    assert difference(rendered(out, 1, grey.size), grey.convert("RGB")) < 1


def test_transparency_goes_on_white_and_deep_grey_is_scaled(tmp_path: Path) -> None:
    d = tmp_path / "d"
    half = save(d, "half.png", Image.new("RGBA", (40, 40), (255, 0, 0, 128)))
    deep = save(d, "deep.png", Image.new("I;16", (40, 40), 32768))  # mid grey in 16 bits
    out = ok(run(task(COMBINE, half, deep)))
    r, g, b = rendered(out, 0).getpixel((10, 10))  # type: ignore[misc]
    assert (r, abs(g - 127) <= 2, abs(b - 127) <= 2) == (255, True, True)
    assert xobject(out, 0)["/ColorSpace"] == "/DeviceRGB"
    level = rendered(out, 1).getpixel((10, 10))
    assert isinstance(level, tuple)
    assert abs(level[0] - 128) <= 2  # not clipped to white


def test_an_image_from_a_lossy_format_becomes_a_jpeg_at_the_jpg_quality(tmp_path: Path) -> None:
    d = tmp_path / "d"
    noise = Image.effect_noise((300, 200), 80).convert("RGB")
    src = save(d, "a.webp", noise, quality=95)
    other = save(d, "z.jpg", picture())
    fine = ok(run(task(COMBINE, src, other, jpeg_quality=95)))
    rough = ok(run(task(COMBINE, src, other, jpeg_quality=20)))
    assert xobject(fine)["/Filter"] == "/DCTDecode"
    assert len(stream(rough)) < len(stream(fine)) / 2


# --------------------------------------------------------------------------- combine: pages
@pytest.mark.parametrize(
    ("pixels", "dpi", "page"),
    [
        ((2480, 3508), (300, 300), A4),  # a scan of an A4 sheet is an A4 page
        ((2550, 3300), (300, 300), (612.0, 792.0)),  # and of a Letter sheet, Letter
        ((3508, 2480), (300, 300), (A4[1], A4[0])),  # landscape
        ((4000, 3000), None, (816.0, 612.0)),  # a photo with no resolution fills a sheet
        ((3000, 4000), (72, 72), (612.0, 816.0)),  # a phone's "72 dpi" is not a meter of page
        ((100, 50), None, (75.0, 37.5)),  # a small image is never scaled up (96 dpi)
        ((600, 300), (300, 150), (144.0, 144.0)),  # a resolution per axis
        ((400, 400), (0, 0), (300.0, 300.0)),  # a resolution that makes no sense is not believed
    ],
)
def test_the_page_has_the_images_shape_and_a_sheets_size_at_most(
    tmp_path: Path,
    pixels: tuple[int, int],
    dpi: tuple[int, int] | None,
    page: tuple[float, float],
) -> None:
    d = tmp_path / "d"
    kw: dict[str, object] = {} if dpi is None else {"dpi": dpi}
    im = Image.new("L", pixels, 200)
    out = ok(run(task(COMBINE, save(d, "a.png", im, **kw), save(d, "b.jpg", im, **kw))))
    for width, height in boxes(out):  # the same rule for both ways of storing an image
        assert (width, height) == pytest.approx(page, abs=0.02)


def test_a_sliver_of_an_image_sits_on_a_page_a_viewer_accepts(tmp_path: Path) -> None:
    d = tmp_path / "d"
    line = save(d, "line.png", Image.new("RGB", (400, 1), (255, 0, 0)))
    out = ok(run(task(COMBINE, line, save(d, "z.jpg", picture()))))
    width, height = boxes(out)[0]
    assert (width, height) == pytest.approx((300.0, combine_tool.MIN_PAGE_SIDE))
    shown = rendered(out, 0, (300, 3))
    assert shown.getpixel((150, 1)) == (255, 0, 0)  # the line, centered, not stretched
    assert shown.getpixel((150, 0)) != (255, 0, 0)
    assert shown.getpixel((150, 2)) != (255, 0, 0)


# --------------------------------------------------------------------------- combine: PDFs
def test_pdfs_are_merged_page_for_page_in_the_order_given(tmp_path: Path) -> None:
    d = tmp_path / "d"
    red, green, blue = (255, 0, 0), (0, 255, 0), (0, 0, 255)
    first = make_pdf(d, "b.pdf", [red, green])
    second = make_pdf(d, "a.pdf", [blue])
    before = first.read_bytes(), second.read_bytes()
    out = ok(run(task(COMBINE, first, second)))
    assert out == d / "b (combined).pdf"
    assert boxes(out) == [(200.0, 300.0)] * 3
    colors = [rendered(out, i).getpixel((100, 150)) for i in range(3)]
    for got, want in zip(colors, [red, green, blue], strict=True):
        assert isinstance(got, tuple)
        assert max(abs(g - w) for g, w in zip(got, want, strict=True)) <= 3
    # The pages are copied: the image streams are the sources' own, not re-encoded.
    assert stream(out) == stream(first)
    assert (first.read_bytes(), second.read_bytes()) == before


def test_a_pdfs_bookmarks_travel_and_point_at_its_pages_in_the_result(tmp_path: Path) -> None:
    d = tmp_path / "d"
    plain = make_pdf(d, "plain.pdf", [(1, 1, 1), (2, 2, 2)])
    writer = PdfWriter(clone_from=make_pdf(d, "seed.pdf", [(3, 3, 3), (4, 4, 4)]))
    writer.add_outline_item(title="Second page", page_number=1)
    marked = d / "marked.pdf"
    with marked.open("wb") as f:
        writer.write(f)
    (d / "seed.pdf").unlink()
    out = ok(run(task(COMBINE, plain, marked)))
    reader = PdfReader(out)
    (item,) = reader.outline
    assert item.title == "Second page"
    assert reader.get_destination_page_number(item) == 3  # the fourth page of the result


def test_images_and_pdfs_combine_in_the_order_given(tmp_path: Path) -> None:
    d = tmp_path / "d"
    photo = save(d, "photo.jpg", picture())
    report = make_pdf(d, "report.pdf", [(0, 0, 255), (0, 255, 0)])
    shot = save(d, "shot.png", picture((60, 60)))
    out = ok(run(task(COMBINE, photo, report, shot)))
    sizes = boxes(out)
    assert len(sizes) == 4
    assert sizes[1] == sizes[2] == (200.0, 300.0)
    assert sizes[0] == pytest.approx((90.0, 60.0))
    assert sizes[3] == pytest.approx((45.0, 45.0))


def test_a_pdf_is_known_by_its_content_not_its_name(tmp_path: Path) -> None:
    d = tmp_path / "d"
    disguised = make_pdf(d, "really-a-pdf.jpg", [(255, 0, 0), (0, 255, 0)])
    out = ok(run(task(COMBINE, disguised, save(d, "z.jpg", picture()))))
    assert len(boxes(out)) == 3


def test_the_result_names_its_producer_and_nothing_of_the_sources(tmp_path: Path) -> None:
    d = tmp_path / "d"
    plain = make_pdf(d, "plain.pdf", [(1, 2, 3)])
    writer = PdfWriter(clone_from=plain)
    writer.add_metadata({"/Author": "Dana Private", "/Title": "Salary 2026"})
    signed = d / "signed.pdf"
    with signed.open("wb") as f:
        writer.write(f)
    out = ok(run(task(COMBINE, signed, plain)))
    assert dict(PdfReader(out).metadata or {}) == {"/Producer": "Morphwheel"}
    assert b"Dana Private" not in out.read_bytes()


def test_names_in_hebrew_and_with_spaces_work(tmp_path: Path) -> None:
    d = tmp_path / "מסמכים שלי"
    scan = save(d, "סריקה 1.jpg", picture())
    report = make_pdf(d, "דוח שנתי.pdf", [(9, 9, 9)])
    out = ok(run(task(COMBINE, scan, report)))
    assert out == d / "סריקה 1 (combined).pdf"
    assert len(boxes(out)) == 2
    pages = ok(run(task(PAGES_PNG, out)))
    assert pages == d / "סריקה 1 (combined)"
    assert tree(pages) == ["page 001.png", "page 002.png"]


def test_no_source_is_left_open(tmp_path: Path) -> None:
    """Windows refuses to delete a file that is still open: every input must be closed."""
    d = tmp_path / "d"
    sources = [
        save(d, "a.jpg", picture()),
        save(d, "b.png", picture()),
        make_pdf(d, "c.pdf", [(5, 5, 5), (6, 6, 6)]),
    ]
    ok(run(task(COMBINE, *sources)))
    ok(run(task(PAGES_JPEG, sources[2])))
    for source in sources:
        source.unlink()


def test_combine_reports_progress_file_by_file(tmp_path: Path) -> None:
    d = tmp_path / "d"
    files = [save(d, f"{i}.jpg", picture()) for i in range(4)]
    sent: list[object] = []
    ok(run(task(COMBINE, *files), sent))
    fractions = [m.fraction for m in sent if isinstance(m, Progress)]
    assert fractions == sorted(fractions)
    assert len(fractions) >= 4
    assert fractions[-1] == 1.0


# --------------------------------------------------------------------------- combine: refusals
@pytest.mark.parametrize("user_password", ["secret", ""])
def test_an_encrypted_pdf_is_refused_and_named(tmp_path: Path, user_password: str) -> None:
    """Also one that opens without a password: the copy would have lost its protection."""
    d = tmp_path / "d"
    plain = make_pdf(d, "plain.pdf", [(1, 2, 3)])
    locked = encrypted(plain, "locked.pdf", user_password)
    result = run(task(COMBINE, plain, locked))
    assert result.error is ErrorCode.PASSWORD_PROTECTED
    assert result.culprit == locked
    assert result.source_intact
    assert tree(d) == ["locked.pdf", "plain.pdf"]


def damaged_pdf(folder: Path) -> Path:
    path = folder / "damaged.pdf"
    path.write_bytes(b"%PDF-1.7\n" + bytes(range(256)) * 20)
    return path


def _cut_short(folder: Path, name: str, fmt: str) -> Path:
    data = io.BytesIO()
    Image.effect_noise((400, 300), 90).convert("RGB").save(data, fmt)
    path = folder / name
    path.write_bytes(data.getvalue()[: len(data.getvalue()) // 3])
    return path


def truncated_png(folder: Path) -> Path:
    return _cut_short(folder, "cut.png", "PNG")


def truncated_jpeg(folder: Path) -> Path:
    """Embedded as it is, it would show as a grey band: it must be noticed first."""
    return _cut_short(folder, "cut.jpg", "JPEG")


def animated_gif(folder: Path) -> Path:
    frames = [Image.new("RGB", (20, 20), c) for c in ((255, 0, 0), (0, 255, 0), (0, 0, 255))]
    path = folder / "moving.gif"
    frames[0].save(path, save_all=True, append_images=frames[1:], duration=50)
    return path


def not_an_image(folder: Path) -> Path:
    path = folder / "notes.jpg"
    path.write_bytes(b"just some text, named as a picture")
    return path


@pytest.mark.parametrize(
    ("bad", "error"),
    [
        (damaged_pdf, ErrorCode.UNREADABLE),
        (truncated_png, ErrorCode.UNREADABLE),
        (truncated_jpeg, ErrorCode.UNREADABLE),
        (not_an_image, ErrorCode.UNREADABLE),
        (animated_gif, ErrorCode.UNSUPPORTED_ANIMATED),
    ],
)
def test_a_bad_input_fails_the_combine_names_the_file_and_leaves_nothing(
    tmp_path: Path, bad: object, error: ErrorCode
) -> None:
    d = tmp_path / "d"
    good = save(d, "good.jpg", picture())
    culprit: Path = bad(d)  # type: ignore[operator]
    result = run(task(COMBINE, good, culprit, save(d, "z.jpg", picture())))
    assert result.status is TaskStatus.FAILED
    assert result.error is error
    assert result.culprit == culprit
    assert result.source_intact
    assert tree(d) == sorted(["good.jpg", "z.jpg", culprit.name])


def test_an_unknown_target_is_a_plain_error() -> None:
    class Ctx:
        target_id = "nope"

    with pytest.raises(ConversionError, match="Unknown target"):
        pdf_tools.PdfConverter().convert(Ctx())  # type: ignore[arg-type]


# --------------------------------------------------------------------------- pages
def test_one_page_gives_one_image_beside_the_pdf(tmp_path: Path) -> None:
    d = tmp_path / "d"
    src = make_pdf(d, "letter.pdf", [(10, 120, 200)])
    before = src.read_bytes()
    out = ok(run(task(PAGES_JPEG, src)))
    assert out == d / "letter.jpg"
    with Image.open(out) as im:
        assert im.format == "JPEG"
        assert im.size == (417, 625)  # 200 x 300 points at 150 dpi
        assert im.info["dpi"] == pytest.approx((150, 150))
        color = im.getpixel((200, 300))
    assert isinstance(color, tuple)
    assert max(abs(c - w) for c, w in zip(color, (10, 120, 200), strict=True)) <= 4
    assert src.read_bytes() == before
    assert tree(d) == ["letter.jpg", "letter.pdf"]


def test_several_pages_give_a_folder_of_pages_in_order(tmp_path: Path) -> None:
    d = tmp_path / "d"
    colors = [(255, 0, 0), (0, 255, 0), (0, 0, 255)]
    src = make_pdf(d, "report.pdf", colors)
    result = run(task(PAGES_PNG, src))
    out = ok(result)
    assert out == d / "report"
    assert result.output is not None
    assert result.output.is_folder
    assert tree(d) == [
        "report",
        "report.pdf",
        "report/page 001.png",
        "report/page 002.png",
        "report/page 003.png",
    ]
    for index, want in enumerate(colors, start=1):
        with Image.open(out / f"page {index:03d}.png") as im:
            assert im.format == "PNG"
            got = im.convert("RGB").getpixel((100, 100))
            assert isinstance(got, tuple)
            assert max(abs(g - w) for g, w in zip(got, want, strict=True)) <= 3


def test_the_resolution_is_an_option_kept_within_limits(tmp_path: Path) -> None:
    d = tmp_path / "d"
    src = make_pdf(d, "a.pdf", [(0, 0, 0)])

    def width(**options: object) -> int:
        out = ok(run(task(PAGES_PNG, src, **options)))
        with Image.open(out) as im:
            return im.width

    assert width() == 417  # 150 dpi
    assert width(page_dpi=300) == 834
    assert width(page_dpi=72) == 200
    assert width(page_dpi=5) == 139  # 50 dpi at least
    assert width(page_dpi=100_000) == 1667  # 600 dpi at most
    assert width(page_dpi=True) == 417  # not a number: the default
    assert width(page_dpi="300") == 417


def test_the_jpg_quality_setting_applies_to_pages(tmp_path: Path) -> None:
    d = tmp_path / "d"
    noisy = save(d, "noise.png", Image.effect_noise((400, 300), 90).convert("RGB"))
    src = ok(run(task(COMBINE, noisy, save(d, "z.jpg", picture()))))
    fine = ok(run(task(PAGES_JPEG, src, jpeg_quality=95)))
    rough = ok(run(task(PAGES_JPEG, src, jpeg_quality=10)))
    assert (rough / "page 001.jpg").stat().st_size < (fine / "page 001.jpg").stat().st_size / 2


def test_a_turned_page_is_rendered_as_a_viewer_shows_it(tmp_path: Path) -> None:
    d = tmp_path / "d"
    upright = make_pdf(d, "upright.pdf", [(0, 0, 0)])
    writer = PdfWriter(clone_from=upright)
    writer.pages[0].rotate(90)
    turned = d / "turned.pdf"
    with turned.open("wb") as f:
        writer.write(f)
    with Image.open(ok(run(task(PAGES_PNG, turned)))) as im:
        assert im.size == (625, 417)


def test_a_very_large_page_is_rendered_smaller_never_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert pages_tool._render_scale(595, 842, 150) == pytest.approx(
        150 / 72
    )  # an A4 page: as asked
    scale = pages_tool._render_scale(14400, 14400, 600)  # the largest page a PDF can have
    assert 14400 * scale * 14400 * scale <= pages_tool.MAX_PAGE_PIXELS * 1.001
    thin = pages_tool._render_scale(14400, 72, 600)  # a banner: a JPEG has a longest side
    assert 14400 * thin <= pages_tool.MAX_PAGE_SIDE * 1.001

    monkeypatch.setattr(pages_tool, "MAX_PAGE_PIXELS", 10_000)
    d = tmp_path / "d"
    out = ok(run(task(PAGES_JPEG, make_pdf(d, "poster.pdf", [(7, 7, 7)]))))
    with Image.open(out) as im:
        assert im.width * im.height <= 10_100
        assert im.width / im.height == pytest.approx(200 / 300, rel=0.03)
        assert im.info["dpi"][0] == pytest.approx(72 * im.width / 200, rel=0.03)  # what it is


def test_a_pdf_that_needs_a_password_is_refused_and_one_that_opens_is_rendered(
    tmp_path: Path,
) -> None:
    d = tmp_path / "d"
    plain = make_pdf(d, "plain.pdf", [(40, 50, 60)])
    locked = encrypted(plain, "locked.pdf", "secret")
    result = run(task(PAGES_JPEG, locked))
    assert result.error is ErrorCode.PASSWORD_PROTECTED
    assert result.source_intact
    restricted = encrypted(plain, "restricted.pdf", "")  # any viewer opens it and shows it
    assert ok(run(task(PAGES_JPEG, restricted))) == d / "restricted.jpg"
    assert tree(d) == ["locked.pdf", "plain.pdf", "restricted.jpg", "restricted.pdf"]


@pytest.mark.parametrize("content", [b"%PDF-1.7\n" + bytes(range(256)) * 20, b"%PDF-1.4\n%%EOF\n"])
def test_a_damaged_pdf_is_unreadable_and_leaves_nothing(tmp_path: Path, content: bytes) -> None:
    d = tmp_path / "d"
    d.mkdir()
    src = d / "damaged.pdf"
    src.write_bytes(content)
    result = run(task(PAGES_PNG, src))
    assert result.error is ErrorCode.UNREADABLE
    assert tree(d) == ["damaged.pdf"]


def test_pages_combined_again_have_their_original_size(tmp_path: Path) -> None:
    """The images declare the resolution they were rendered at, so the round trip is whole."""
    d = tmp_path / "d"
    src = make_pdf(d, "doc.pdf", [(1, 1, 1), (2, 2, 2)])
    folder = ok(run(task(PAGES_JPEG, src)))
    again = ok(run(task(COMBINE, folder / "page 001.jpg", folder / "page 002.jpg")))
    for width, height in boxes(again):
        assert (width, height) == pytest.approx((200.0, 300.0), abs=0.3)


def test_pages_report_progress_and_ask_for_every_output(tmp_path: Path) -> None:
    d = tmp_path / "d"
    sent: list[object] = []
    ok(run(task(PAGES_PNG, make_pdf(d, "five.pdf", [(i, i, i) for i in range(5)])), sent))
    fractions = [m.fraction for m in sent if isinstance(m, Progress)]
    assert len(fractions) >= 5
    assert fractions == sorted(fractions)
    assert fractions[-1] == 1.0


# --------------------------------------------------------------------------- undo
def _unlink(path: Path) -> bool:
    """Stands in for the Recycle Bin, so a test run leaves nothing in the real one."""
    path.unlink()
    return True


def test_undo_takes_back_a_real_folder_of_pages_and_a_real_combined_file(tmp_path: Path) -> None:
    """What the engine recorded about real results is what Undo finds on the disk."""
    d = tmp_path / "d"
    src = make_pdf(d, "report.pdf", [(1, 1, 1), (2, 2, 2), (3, 3, 3)])
    photo = save(d, "photo.jpg", picture())
    pages, combined = run(task(PAGES_JPEG, src)), run(task(COMBINE, photo, src))
    assert pages.output is not None
    assert combined.output is not None
    assert len(pages.output.members) == 3
    undo = UndoRegistry(_unlink)
    undo.record("pages", [pages.output])
    undo.record("combined", [combined.output])
    for job in ("pages", "combined"):
        outcome = undo.undo(job)
        assert [i.status for i in outcome.items] == [UndoStatus.RECYCLED], job
    assert tree(d) == ["photo.jpg", "report.pdf"]  # the sources stay, the folder is gone


def test_undo_leaves_a_folder_of_pages_the_user_has_touched(tmp_path: Path) -> None:
    d = tmp_path / "d"
    pages = run(task(PAGES_PNG, make_pdf(d, "report.pdf", [(1, 1, 1), (2, 2, 2)])))
    assert pages.output is not None
    (pages.output.path / "notes.txt").write_text("mine", encoding="utf-8")
    undo = UndoRegistry(_unlink)
    undo.record("pages", [pages.output])
    outcome = undo.undo("pages")
    assert [i.status for i in outcome.items] != [UndoStatus.RECYCLED]
    assert tree(pages.output.path) == ["notes.txt", "page 001.png", "page 002.png"]


# --------------------------------------------------------------------------- lazy libraries
def test_importing_the_converter_loads_no_pdf_library() -> None:
    """A worker imports every bundled converter when it starts. The PDF libraries cost a third
    of a second and a native file; an image-only worker must pay for neither."""
    code = (
        "import sys, morphwheel.builtin.pdf_tools.converter as c; "
        "c.PdfConverter(); "
        "print(sorted(m for m in ('pypdf', 'pypdfium2', 'pypdfium2_raw') if m in sys.modules))"
    )
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert done.stdout.strip() == "[]"


def test_a_build_without_pdfium_fails_the_pages_task_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The library file missing or blocked: Combine still works, and nothing is left behind."""
    monkeypatch.delitem(sys.modules, "morphwheel.builtin.pdf_tools.pages", raising=False)
    monkeypatch.setitem(sys.modules, "pypdfium2", None)  # importing it now raises ImportError
    d = tmp_path / "d"
    src = make_pdf(d, "report.pdf", [(1, 2, 3), (4, 5, 6)])
    result = run(task(PAGES_JPEG, src))
    assert result.status is TaskStatus.FAILED
    assert result.error is ErrorCode.PLUGIN_ERROR
    assert "pypdfium2" in (result.detail or "")
    assert result.source_intact
    assert tree(d) == ["report.pdf"]
    assert ok(run(task(COMBINE, src, save(d, "z.jpg", picture())))) == d / "report (combined).pdf"


# --------------------------------------------------------------------------- a real worker
@pytest.fixture
def pool() -> Iterator[tuple[WorkerPool, Collector]]:
    collector = Collector()
    p = WorkerPool(
        size=1,
        task_timeout_s=60.0,
        plugins=[SPEC],
        on_progress=collector.progress.append,
        on_log=collector.records.append,
    )
    p.start()
    p.wait_ready()
    try:
        yield p, collector
    finally:
        p.shutdown()


def test_the_pdf_tools_run_in_a_real_worker_without_qt(
    pool: tuple[WorkerPool, Collector], tmp_path: Path
) -> None:
    """The libraries load in a spawned worker, and the task crosses the process boundary."""
    p, c = pool
    d = tmp_path / "d"
    photo = save(d, "photo.jpg", picture())
    report = make_pdf(d, "report.pdf", [(255, 0, 0), (0, 0, 255)])
    c.expect(1)
    p.run(task(COMBINE, photo, report), c.done)
    (combined,) = c.wait()
    out = ok(combined)
    assert len(boxes(out)) == 3
    c.expect(2)
    p.run(task(PAGES_JPEG, out), c.done)
    pages = ok(c.wait()[1])
    assert tree(pages) == ["page 001.jpg", "page 002.jpg", "page 003.jpg"]
    c.expect(3)
    p.run(task(COMBINE, photo, encrypted(report, "locked.pdf", "pw")), c.done)
    refused = c.wait()[2]
    assert refused.error is ErrorCode.PASSWORD_PROTECTED
    assert refused.culprit == d / "locked.pdf"
    assert c.progress  # progress crossed the boundary too
