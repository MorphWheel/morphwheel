"""Pages: every page of one PDF as an image (PDFium). The rules are in ``converter``'s
docstring. Imported on the first pages task, not before."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pypdfium2 as pdfium
from PIL import Image

from morphwheel.builtin.pdf_tools.options import clamped, jpeg_quality
from morphwheel.plugins.api import (
    ConversionContext,
    PasswordProtectedError,
    TooManyPagesError,
    UnreadableInputError,
)

PAGE_DPI = 150
PAGE_DPI_RANGE = (50, 600)
MAX_PAGE_PIXELS = 80_000_000  # a rendered page: about 320 MB as a bitmap
MAX_PAGE_SIDE = 65_000  # pixels; a JPEG can't be wider or taller than 65 535
MAX_PAGES = 2000  # a PDF can declare any number of pages; each becomes a file (RD-70)
_PDFIUM_PASSWORD = 4  # FPDF_ERR_PASSWORD


def pages(ctx: ConversionContext, fmt: str) -> None:
    path = ctx.input_path
    dpi = clamped(ctx.options.get("page_dpi"), PAGE_DPI, PAGE_DPI_RANGE)
    quality = jpeg_quality(ctx.options)
    try:
        file = path.open("rb")
    except OSError as e:
        raise UnreadableInputError("The file couldn't be read", input_path=path) from e
    with file:
        try:
            document = pdfium.PdfDocument(file)
        except pdfium.PdfiumError as e:
            if e.err_code == _PDFIUM_PASSWORD:
                raise PasswordProtectedError("The PDF needs a password", input_path=path) from e
            raise UnreadableInputError("The PDF couldn't be read", input_path=path) from e
        try:
            try:
                count = len(document)
                if count:
                    document.init_forms()  # form fields are drawn, as a viewer shows them
            except pdfium.PdfiumError as e:
                raise UnreadableInputError("The PDF couldn't be read", input_path=path) from e
            if count == 0:
                raise UnreadableInputError("The PDF has no pages", input_path=path)
            if count > MAX_PAGES:  # before the first file is written
                raise TooManyPagesError(
                    f"The PDF has {count} pages; the limit is {MAX_PAGES}", input_path=path
                )
            for index in range(count):
                image, actual_dpi = _render(document, index, dpi, path)
                with image:
                    _save_page(image, ctx.next_output(), fmt, quality, actual_dpi)
                ctx.progress(0.95 * (index + 1) / count)
        finally:
            document.close()


def _render(document: Any, index: int, dpi: int, path: Path) -> tuple[Image.Image, float]:
    """The page as an RGB image, and the resolution it was really rendered at."""
    try:
        page = document[index]
        try:
            width, height = page.get_size()  # points, after the page's own rotation
            scale = _render_scale(width, height, dpi)
            bitmap = page.render(scale=scale)
            try:
                image: Image.Image = bitmap.to_pil()
                # A copy: the bitmap's memory is released below.
                return image.convert("RGB"), scale * 72.0
            finally:
                bitmap.close()
        finally:
            page.close()
    except pdfium.PdfiumError as e:
        raise UnreadableInputError(f"Page {index + 1} couldn't be rendered", input_path=path) from e


def _render_scale(width: float, height: float, dpi: int) -> float:
    """Pixels per point for a page of this size: ``dpi``, or less for a very large page."""
    scale = dpi / 72.0
    longest = max(width, height, 1.0) * scale
    if longest > MAX_PAGE_SIDE:
        scale *= MAX_PAGE_SIDE / longest
    pixels = max(1.0, width * scale) * max(1.0, height * scale)
    if pixels > MAX_PAGE_PIXELS:
        scale *= (MAX_PAGE_PIXELS / pixels) ** 0.5
    return scale


def _save_page(image: Image.Image, out: Path, fmt: str, quality: int, dpi: float) -> None:
    if fmt == "jpeg":
        image.save(out, "JPEG", quality=quality, dpi=(dpi, dpi))
    else:
        image.save(out, "PNG", dpi=(dpi, dpi))
