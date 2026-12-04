"""The PDF tools' limits and the small pictures of the Combine window (S18, RD-70).

- A PDF with more pages than the limit is refused before the first image is written.
- One image as a PDF goes through the Combine code: the same rules, one page.
- A preview is the first page as PNG bytes and the page count, and writes nothing. Its failures
  are never errors: the row keeps a blank page.
- A worker has a memory ceiling: a conversion that asks for more fails, and the next one works.

Real files, real worker processes. The plugins that misbehave are written by the test itself.
"""

from __future__ import annotations

import io
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest
from PIL import Image
from pypdf import PdfReader

from morphwheel.builtin.pdf_tools import pages as pages_tool
from morphwheel.builtin.pdf_tools import preview as preview_tool
from morphwheel.core.errors import ErrorCode
from morphwheel.core.formats import FormatId
from morphwheel.core.jobs import Task, TaskStatus
from morphwheel.engine import worker_pool as worker_pool_module
from morphwheel.engine.worker_main import Preview, PreviewResult, run_preview
from morphwheel.engine.worker_pool import WorkerPool
from morphwheel.plugins.api import PasswordProtectedError, UnreadableInputError
from morphwheel.plugins.loader import ConverterCache, PluginSpec
from morphwheel.plugins.manifest import MANIFEST_NAME, builtin_manifest, load_manifest
from morphwheel.settings.model import DEFAULTS, PAGE_DPI_RANGE

from .conftest import Collector
from .test_pdf_tools import (
    SPEC,
    SPECS,
    TARGETS,
    difference,
    encrypted,
    make_pdf,
    ok,
    picture,
    rendered,
    run,
    save,
    task,
    tree,
)

pytestmark = pytest.mark.integration

RED, GREEN, BLUE = (200, 30, 30), (30, 160, 30), (30, 30, 200)
PILLOW = builtin_manifest()
PILLOW_SPEC = PluginSpec(PILLOW.plugin.id, PILLOW.plugin.entry, None)


# --------------------------------------------------------------------------- the page limit
def test_the_page_limit_is_two_thousand_and_the_settings_agree_with_the_converter() -> None:
    assert pages_tool.MAX_PAGES == 2000
    assert DEFAULTS.pdf.page_dpi == pages_tool.PAGE_DPI
    assert PAGE_DPI_RANGE == pages_tool.PAGE_DPI_RANGE


@pytest.mark.parametrize("target", ["pages_jpeg", "pages_png"])
def test_a_pdf_over_the_page_limit_is_refused_before_anything_is_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, target: str
) -> None:
    monkeypatch.setattr(pages_tool, "MAX_PAGES", 3)
    folder = tmp_path / "docs"
    at_limit = make_pdf(folder, "three.pdf", [RED, GREEN, BLUE])
    over = make_pdf(folder, "four.pdf", [RED, GREEN, BLUE, RED])
    before = tree(folder)
    sent: list[object] = []
    result = run(task(target, over), sent)
    assert result.status is TaskStatus.FAILED
    assert result.error is ErrorCode.TOO_MANY_PAGES
    assert "4 pages" in (result.detail or "")
    assert result.source_intact
    assert tree(folder) == before  # no folder, no first page, no temporary file
    assert not (tmp_path / "fallback").exists()

    made = ok(run(task(target, at_limit)))  # the limit itself is allowed
    assert made.is_dir()
    assert len(list(made.iterdir())) == 3


# --------------------------------------------------------------------------- one image as a PDF
@pytest.mark.parametrize(
    ("name", "fmt"),
    [
        ("photo.png", "PNG"),
        ("photo.jpg", "JPEG"),
        ("photo.webp", "WEBP"),
        ("photo.bmp", "BMP"),
        ("photo.tiff", "TIFF"),
        ("photo.gif", "GIF"),
        ("photo.avif", "AVIF"),
    ],
)
def test_one_image_becomes_a_one_page_pdf_beside_it(tmp_path: Path, name: str, fmt: str) -> None:
    folder = tmp_path / "pictures"
    original = picture()
    src = save(folder, name, original.convert("P") if fmt == "GIF" else original, format=fmt)
    out = ok(run(task("pdf", src)))
    assert out == folder / "photo.pdf"
    assert tree(folder) == sorted([name, "photo.pdf"])
    assert len(PdfReader(out).pages) == 1
    with Image.open(src) as im:
        shown = im.convert("RGB")
    assert difference(rendered(out, size=shown.size), shown) < 6.0


def test_an_image_as_a_pdf_is_the_page_combine_would_make(tmp_path: Path) -> None:
    """The same code: the lossless pixels, the page's shape, transparency on white."""
    folder = tmp_path / "pictures"
    src = save(folder, "scan.png", picture((300, 200)))
    other = save(folder, "z.png", picture((300, 200)))
    alone = ok(run(task("pdf", src)))
    both = ok(run(task("combine", other, src)))
    alone_box = PdfReader(alone).pages[0].mediabox
    both_box = PdfReader(both).pages[1].mediabox
    assert (float(alone_box.width), float(alone_box.height)) == (
        float(both_box.width),
        float(both_box.height),
    )
    assert difference(rendered(alone, size=(300, 200)), picture((300, 200))) == 0.0

    clear = Image.new("RGBA", (40, 40), (0, 0, 0, 0))
    hole = ok(run(task("pdf", save(folder, "hole.png", clear))))
    assert rendered(hole, size=(40, 40)).getpixel((20, 20)) == (255, 255, 255)


def test_the_images_own_plugin_no_longer_offers_a_pdf() -> None:
    assert "pdf" not in {t.id for t in PILLOW.targets}
    assert TARGETS["pdf"].output_format is FormatId.PDF
    assert not TARGETS["pdf"].fanout


# --------------------------------------------------------------------------- a preview
def opened(png: bytes) -> Image.Image:
    im = Image.open(io.BytesIO(png))
    assert im.format == "PNG"
    return im.convert("RGB")


def test_a_preview_of_an_image_is_small_upright_and_on_white(tmp_path: Path) -> None:
    folder = tmp_path / "pictures"
    big = save(folder, "big.jpg", picture((1200, 800)), quality=95)
    before = tree(folder)
    png, pages = preview_tool.preview(big, 192)
    assert pages == 1
    small = opened(png)
    assert small.size == (192, 128)
    assert difference(small, picture((192, 128))) < 12.0

    turned = picture((1200, 800)).transpose(Image.Transpose.ROTATE_90)
    exif = Image.Exif()
    exif[0x0112] = 6  # the camera was held on its side
    path = save(folder, "turned.jpg", turned, quality=95, exif=exif.tobytes())
    upright = opened(preview_tool.preview(path, 192)[0])
    assert upright.size == (192, 128)
    assert difference(upright, picture((192, 128))) < 12.0

    clear = save(folder, "clear.png", Image.new("RGBA", (50, 20), (0, 0, 0, 0)))
    assert opened(preview_tool.preview(clear, 192)[0]).getpixel((5, 5)) == (255, 255, 255)
    assert tree(folder) == sorted([*before, "turned.jpg", "clear.png"])  # nothing was written


def test_a_preview_of_a_pdf_is_its_first_page_and_its_page_count(tmp_path: Path) -> None:
    folder = tmp_path / "docs"
    pdf = make_pdf(folder, "three.pdf", [RED, GREEN, BLUE])
    png, pages = preview_tool.preview(pdf, 192)
    assert pages == 3
    first = opened(png)
    assert max(first.size) == 192
    assert first.size[0] < first.size[1]  # the page is upright: 200 x 300
    r, g, b = first.getpixel((first.size[0] // 2, first.size[1] // 2))
    assert (r > 150, g < 80, b < 80) == (True, True, True)

    renamed = folder / "really-a-pdf.png"  # known by its content, as Combine knows it
    renamed.write_bytes(pdf.read_bytes())
    assert preview_tool.preview(renamed, 192)[1] == 3
    assert tree(folder) == ["really-a-pdf.png", "three.pdf"]


def test_the_size_asked_for_is_kept_within_limits(tmp_path: Path) -> None:
    src = save(tmp_path / "p", "wide.png", picture((3000, 1500)))
    assert opened(preview_tool.preview(src, 1)[0]).size == (16, 8)
    assert opened(preview_tool.preview(src, 100_000)[0]).size == (1024, 512)


def test_a_file_without_a_picture_says_why(tmp_path: Path) -> None:
    folder = tmp_path / "docs"
    pdf = make_pdf(folder, "plain.pdf", [RED])
    locked = encrypted(pdf, "locked.pdf", "secret")
    with pytest.raises(PasswordProtectedError):
        preview_tool.preview(locked, 192)
    broken = folder / "broken.pdf"
    broken.write_bytes(b"%PDF-1.7\n" + bytes(range(256)) * 20)
    with pytest.raises(UnreadableInputError):
        preview_tool.preview(broken, 192)
    text = folder / "notes.jpg"
    text.write_bytes(b"not an image at all\n")
    with pytest.raises(UnreadableInputError):
        preview_tool.preview(text, 192)
    with pytest.raises(UnreadableInputError):
        preview_tool.preview(folder / "gone.png", 192)


def test_the_worker_answers_every_preview_request_and_never_raises(tmp_path: Path) -> None:
    folder = tmp_path / "docs"
    pdf = make_pdf(folder, "two.pdf", [GREEN, RED])
    cache = ConverterCache()
    specs = {**SPECS, PILLOW_SPEC.plugin_id: PILLOW_SPEC}

    good = run_preview(Preview(7, SPEC.plugin_id, pdf, 64), cache, specs)
    assert (good.request_id, good.path, good.pages, good.detail) == (7, pdf, 2, None)
    assert good.png is not None
    assert max(opened(good.png).size) == 64

    broken = folder / "broken.pdf"
    broken.write_bytes(b"%PDF-1.4\n%%EOF\n")
    bad = run_preview(Preview(8, SPEC.plugin_id, broken, 64), cache, specs)
    assert (bad.request_id, bad.path, bad.png, bad.pages) == (8, broken, None, 0)
    assert "UnreadableInputError" in (bad.detail or "")

    unknown = run_preview(Preview(9, "no.such.plugin", pdf, 64), cache, specs)
    assert unknown.png is None
    assert "no.such.plugin" in (unknown.detail or "")
    without = run_preview(Preview(10, PILLOW_SPEC.plugin_id, pdf, 64), cache, specs)
    assert without.png is None
    assert "makes no previews" in (without.detail or "")
    assert tree(folder) == ["broken.pdf", "two.pdf"]


# --------------------------------------------------------------------------- real workers
ODD_PLUGIN = """
from __future__ import annotations

import os
import shutil
import time


class Converter:
    def convert(self, ctx):
        if ctx.input_path.name.startswith("huge"):
            block = bytearray(1024 * 1024 * 1024)  # a gigabyte, at once
            block[0] = 1
        shutil.copyfile(ctx.input_path, ctx.output_path)

    def preview(self, path, max_side):
        if path.name.startswith("slow"):
            time.sleep(600)
        if path.name.startswith("die"):
            os._exit(3)
        if path.name.startswith("empty"):
            return b"", 4
        if path.name.startswith("raise"):
            raise RuntimeError("no picture today")
        return b"a picture", 5
"""

ODD_MANIFEST = """
[plugin]
id = "test.odd"
name = "Test: odd"
version = "0.0.1"
api = "0.1"
entry = "odd_plugin:Converter"

[[targets]]
id = "copy"
label = "Copy"
output = "png"
accepts = ["jpeg"]
"""


class Answers:
    """The pool's preview answers, from its threads."""

    def __init__(self) -> None:
        self.results: list[PreviewResult] = []
        self._lock = threading.Lock()
        self._changed = threading.Event()

    def done(self, result: PreviewResult) -> None:
        with self._lock:
            self.results.append(result)
        self._changed.set()

    def wait(self, count: int, timeout: float = 60.0) -> list[PreviewResult]:
        import time

        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            with self._lock:
                if len(self.results) >= count:
                    return list(self.results)
            self._changed.wait(0.05)
            self._changed.clear()
        raise AssertionError(f"{len(self.results)} of {count} previews arrived")


@pytest.fixture
def odd(tmp_path: Path) -> tuple[PluginSpec, Task]:
    """A plugin that hogs memory, and whose previews hang, die, come back empty or raise."""
    directory = tmp_path / "test.odd"
    directory.mkdir()
    (directory / "odd_plugin.py").write_text(ODD_PLUGIN, encoding="utf-8")
    (directory / MANIFEST_NAME).write_text(ODD_MANIFEST, encoding="utf-8")
    manifest = load_manifest(directory / MANIFEST_NAME, is_builtin=False)
    spec = PluginSpec(manifest.plugin.id, manifest.plugin.entry, manifest.directory)
    source = tmp_path / "in" / "small.jpg"
    source.parent.mkdir()
    picture().save(source, quality=90)
    return spec, Task("job", 0, source, manifest.targets[0], tmp_path / "fallback")


@pytest.fixture
def pools() -> Iterator[list[WorkerPool]]:
    started: list[WorkerPool] = []
    try:
        yield started
    finally:
        for pool in started:
            pool.shutdown()


def start(pools: list[WorkerPool], *specs: PluginSpec, **kwargs: object) -> WorkerPool:
    pool = WorkerPool(size=1, task_timeout_s=30.0, plugins=list(specs), **kwargs)  # type: ignore[arg-type]
    pool.start()
    pools.append(pool)
    return pool


def test_a_real_worker_makes_previews_and_still_converts(
    tmp_path: Path, pools: list[WorkerPool]
) -> None:
    folder = tmp_path / "docs"
    pdf = make_pdf(folder, "three.pdf", [BLUE, RED, GREEN])
    image = save(folder, "photo.png", picture((400, 300)))
    broken = folder / "broken.pdf"
    broken.write_bytes(b"%PDF-1.4\n%%EOF\n")
    before = tree(folder)
    pool = start(pools, SPEC)
    answers = Answers()
    for path in (pdf, image, broken):
        pool.preview(SPEC.plugin_id, path, 96, answers.done)
    results = {r.path: r for r in answers.wait(3)}
    assert results[pdf].pages == 3
    assert max(opened(results[pdf].png or b"").size) == 96
    assert results[image].pages == 1
    assert opened(results[image].png or b"").size == (96, 72)
    assert results[broken].png is None
    assert len({r.request_id for r in results.values()}) == 3
    assert tree(folder) == before  # a preview writes nothing

    collector = Collector()
    collector.expect(1)
    pool.run(task("combine", image, pdf), collector.done)
    (result,) = collector.wait()
    assert result.status is TaskStatus.OK, result.detail
    assert len(PdfReader(ok(result)).pages) == 4
    assert all(not info.qt_loaded for info in pool.wait_ready())


def test_a_preview_that_hangs_dies_or_fails_costs_only_its_own_picture(
    tmp_path: Path,
    pools: list[WorkerPool],
    odd: tuple[PluginSpec, Task],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(worker_pool_module, "PREVIEW_TIMEOUT_S", 1.0)
    spec, convert = odd
    pool = start(pools, spec)
    first = {info.pid for info in pool.wait_ready()}
    answers = Answers()
    names = ["slow.jpg", "die.jpg", "empty.jpg", "raise.jpg", "fine.jpg"]
    for name in names:
        pool.preview(spec.plugin_id, tmp_path / name, 96, answers.done)
    results = {r.path.name: r for r in answers.wait(len(names))}
    assert results["slow.jpg"].detail == "timed out"
    assert results["die.jpg"].detail == "the worker died"
    assert results["empty.jpg"].detail == "the preview is empty"
    assert "no picture today" in (results["raise.jpg"].detail or "")
    assert all(results[name].png is None for name in names[:4])
    assert (results["fine.jpg"].png, results["fine.jpg"].pages) == (b"a picture", 5)

    collector = Collector()
    collector.expect(1)
    pool.run(convert, collector.done)  # the pool replaced the workers it had to end
    (result,) = collector.wait()
    assert result.status is TaskStatus.OK, result.detail
    assert {info.pid for info in pool.wait_ready()} != first


def test_a_pool_that_is_not_running_answers_at_once(tmp_path: Path) -> None:
    pool = WorkerPool(size=1, task_timeout_s=5.0, plugins=[SPEC])
    answers = Answers()
    pool.preview(SPEC.plugin_id, tmp_path / "a.png", 96, answers.done)
    (result,) = answers.results
    assert (result.path, result.png, result.detail) == (
        tmp_path / "a.png",
        None,
        "the pool is not running",
    )


def test_a_conversion_that_asks_for_too_much_memory_fails_and_the_next_one_works(
    tmp_path: Path, pools: list[WorkerPool], odd: tuple[PluginSpec, Task]
) -> None:
    spec, small = odd
    huge_source = small.source.with_name("huge.jpg")
    huge_source.write_bytes(small.source.read_bytes())
    huge = Task("job", 1, huge_source, small.target, small.fallback_dir)

    pool = start(pools, spec, memory_limit_bytes=400 * 1024 * 1024)
    collector = Collector()
    collector.expect(2)
    pool.run(huge, collector.done)
    pool.run(small, collector.done)
    results = {r.task_id: r for r in collector.wait()}
    assert results[1].status is TaskStatus.FAILED
    assert results[1].error in (ErrorCode.PLUGIN_ERROR, ErrorCode.WORKER_CRASHED)
    assert results[0].status is TaskStatus.OK, results[0].detail
    assert tree(small.source.parent) == ["huge.jpg", "small.jpg", "small.png"]

    # The control: without the ceiling the same conversion goes through.
    free = start(pools, spec, memory_limit_bytes=None)
    again = Collector()
    again.expect(1)
    free.run(huge, again.done)
    (result,) = again.wait()
    assert result.status is TaskStatus.OK, result.detail


def test_a_large_deep_grey_scan_has_a_picture_too(tmp_path: Path) -> None:
    """Review: Pillow can't shrink a large 16-bit image as it is, so the row stayed blank."""
    scan = Image.new("I;16", (3000, 2000), 65535)
    path = save(tmp_path / "scans", "scan.png", scan)
    png, pages = preview_tool.preview(path, 192)
    small = opened(png)
    assert (small.size, pages) == ((192, 128), 1)
    assert small.getpixel((96, 64)) == (255, 255, 255)  # scaled by its range, not clipped


def test_previews_no_longer_wanted_cost_no_worker_time(
    tmp_path: Path,
    pools: list[WorkerPool],
    odd: tuple[PluginSpec, Task],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The Combine window was answered while its pictures were still queued: they are answered
    without a picture at once, and what comes after them is served."""
    monkeypatch.setattr(worker_pool_module, "PREVIEW_TIMEOUT_S", 1.5)
    spec, convert = odd
    pool = start(pools, spec)
    pool.wait_ready()
    answers = Answers()
    pool.preview(spec.plugin_id, tmp_path / "slow.jpg", 96, answers.done)  # holds the worker
    for name in ("slow-2.jpg", "slow-3.jpg", "slow-4.jpg"):  # each would cost the whole wait
        pool.preview(spec.plugin_id, tmp_path / name, 96, answers.done)
    pool.cancel_previews()
    pool.preview(spec.plugin_id, tmp_path / "fine.jpg", 96, answers.done)  # asked for after
    collector = Collector()
    collector.expect(1)
    pool.run(convert, collector.done)
    results = {r.path.name: r for r in answers.wait(5, timeout=20.0)}
    assert [results[f"slow-{n}.jpg"].detail for n in (2, 3, 4)] == ["no longer wanted"] * 3
    # The first was at the worker already, or still queued: either way it has its one answer.
    assert results["slow.jpg"].detail in ("timed out", "no longer wanted")
    assert results["fine.jpg"].png == b"a picture"
    (result,) = collector.wait()
    assert result.status is TaskStatus.OK, result.detail
