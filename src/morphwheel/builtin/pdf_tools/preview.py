"""A small picture of a file's first page, for the Combine window (DC-9, RD-70).

The app can't decode a JPEG or a PDF itself (it never imports a converter, and its Qt carries no
image plugins), so a worker makes the picture and sends it as PNG bytes. Nothing is written to
the disk. Imported on the first preview, not before.
"""

from __future__ import annotations

import io
from pathlib import Path

from PIL import Image, ImageOps

from morphwheel.builtin.pillow_images.converter import eight_bit, flatten, open_image
from morphwheel.plugins.api import PasswordProtectedError, UnreadableInputError

PDF_MAGIC = b"%PDF-"
MAX_SIDE_RANGE = (16, 1024)
_PDFIUM_PASSWORD = 4  # FPDF_ERR_PASSWORD


def preview(path: Path, max_side: int) -> tuple[bytes, int]:
    """``(PNG bytes, page count)``: the first page, at most ``max_side`` pixels a side."""
    side = min(max(int(max_side), MAX_SIDE_RANGE[0]), MAX_SIDE_RANGE[1])
    try:
        with path.open("rb") as f:
            is_pdf = f.read(len(PDF_MAGIC)) == PDF_MAGIC
    except OSError as e:
        raise UnreadableInputError("The file couldn't be read") from e
    image, count = _pdf(path, side) if is_pdf else _image(path, side)
    data = io.BytesIO()
    with image:
        image.save(data, "PNG")
    return data.getvalue(), count


def _image(path: Path, side: int) -> tuple[Image.Image, int]:
    with open_image(path) as im:
        try:
            if im.format in ("JPEG", "MPO"):
                im.draft("RGB", (side, side))  # decode small: a phone photo in a few ms
            image = eight_bit(im)  # a deep grey scan can't be made smaller as it is
            image.thumbnail((side, side))
            image = ImageOps.exif_transpose(image) or image
            return flatten(image), 1
        except (OSError, SyntaxError, ValueError) as e:
            raise UnreadableInputError("The file couldn't be read") from e


def _pdf(path: Path, side: int) -> tuple[Image.Image, int]:
    import pypdfium2 as pdfium

    try:
        with path.open("rb") as file:
            try:
                document = pdfium.PdfDocument(file)
            except pdfium.PdfiumError as e:
                if e.err_code == _PDFIUM_PASSWORD:
                    raise PasswordProtectedError("The PDF needs a password") from e
                raise UnreadableInputError("The PDF couldn't be read") from e
            try:
                count = len(document)
                if count == 0:
                    raise UnreadableInputError("The PDF has no pages")
                page = document[0]
                try:
                    width, height = page.get_size()
                    scale = side / max(width, height, 1.0)
                    bitmap = page.render(scale=scale)
                    try:
                        image: Image.Image = bitmap.to_pil()
                        return image.convert("RGB"), count
                    finally:
                        bitmap.close()
                finally:
                    page.close()
            except pdfium.PdfiumError as e:
                raise UnreadableInputError("The PDF couldn't be read") from e
            finally:
                document.close()
    except OSError as e:
        raise UnreadableInputError("The file couldn't be read") from e
