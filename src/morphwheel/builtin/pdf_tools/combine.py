"""Combine: images and PDFs, in the order given, into one PDF (pypdf). The rules are in
``converter``'s docstring. Imported on the first Combine task, not before."""

from __future__ import annotations

import io
import re
import zlib
from collections.abc import Mapping
from pathlib import Path
from typing import IO, Any

from PIL import Image, ImageOps
from pypdf import PdfReader, PdfWriter
from pypdf.errors import DependencyError, FileNotDecryptedError
from pypdf.generic import (
    ArrayObject,
    DecodedStreamObject,
    DictionaryObject,
    IndirectObject,
    NameObject,
    NumberObject,
    StreamObject,
)

from morphwheel.builtin.pdf_tools.options import jpeg_quality
from morphwheel.builtin.pillow_images.converter import eight_bit, flatten, is_animated, open_image
from morphwheel.plugins.api import (
    ConversionContext,
    ConversionError,
    PasswordProtectedError,
    UnreadableInputError,
    UnsupportedAnimatedError,
)

PRODUCER = "Morphwheel"
DEFAULT_DPI = 96.0  # for an image that declares no resolution
PAGE_BOX = (612.0, 842.0)  # points: Letter's width, A4's height; the largest page an image gets
MIN_PAGE_SIDE = 3.0  # points; viewers refuse a page thinner than this
MIN_DPI, MAX_DPI = 1.0, 9600.0  # a declared resolution outside this is not believed

PDF_MAGIC = b"%PDF-"
_LOSSLESS = frozenset({"PNG", "BMP", "DIB", "TIFF", "GIF"})
_JPEG_SPACES = {"L": ("/DeviceGray", 1), "RGB": ("/DeviceRGB", 3)}
_ICC_SPACES = {1: b"GRAY", 3: b"RGB "}  # the profile's own color space, at byte 16 of its header
_ICC_HEADER = 128
_ORIENTATION = 0x0112
_JPEG_FORMATS = frozenset({"JPEG", "MPO"})  # MPO: a JPEG with a second image after it
# The end of a JPEG scan: a marker that is neither a stuffed byte, a restart nor a fill byte.
SCAN_END = re.compile(rb"\xff[^\x00\xd0-\xd7\xff]")
# The lists of a PDF's default layer configuration that are carried into the result.
_LAYER_LISTS = ("/Order", "/AS", "/RBGroups", "/Locked")

# EXIF orientation -> the matrix (a b c d e f) that draws the stored image upright, with the
# displayed width W and height H to be filled in: ``x = a*u + c*v + e``, ``y = b*u + d*v + f``.
_MATRICES: Mapping[int, tuple[str, ...]] = {
    1: ("W", "0", "0", "H", "0", "0"),
    2: ("-W", "0", "0", "H", "W", "0"),
    3: ("-W", "0", "0", "-H", "W", "H"),
    4: ("W", "0", "0", "-H", "0", "H"),
    5: ("0", "-H", "-W", "0", "W", "H"),
    6: ("0", "-H", "W", "0", "0", "H"),
    7: ("0", "H", "W", "0", "0", "0"),
    8: ("0", "H", "-W", "0", "W", "0"),
}
_TURNED = frozenset({5, 6, 7, 8})  # the displayed image is the stored one on its side


def combine(ctx: ConversionContext) -> None:
    paths = ctx.input_paths
    writer = PdfWriter()
    opened: list[IO[bytes]] = []  # pypdf reads a source's streams when the result is written
    layers: dict[str, list[Any]] = {}
    try:
        for index, path in enumerate(paths):
            if _is_pdf(path):
                _append_pdf(writer, path, opened, layers)
            else:
                _append_image(writer, path, jpeg_quality(ctx.options))
            ctx.progress(0.9 * (index + 1) / len(paths))
        _write_layers(writer, layers)
        writer.add_metadata({"/Producer": PRODUCER})
        with ctx.output_path.open("wb") as out:
            try:
                writer.write(out)
            except (OSError, MemoryError):
                raise  # the disk, or the PC's memory: the worker's to report
            except Exception as e:  # a source PDF that broke only when its streams were read
                if not opened:
                    raise  # no PDF among the inputs: a fault of ours, reported as one
                raise UnreadableInputError("A PDF couldn't be read") from e
    finally:
        writer.close()
        for file in opened:
            file.close()


def _is_pdf(path: Path) -> bool:
    """By content, as the app sniffs it: a PDF named ``.jpg`` is still a PDF."""
    try:
        with path.open("rb") as f:
            return f.read(len(PDF_MAGIC)) == PDF_MAGIC
    except OSError as e:
        raise UnreadableInputError("The file couldn't be read", input_path=path) from e


def _append_pdf(
    writer: PdfWriter, path: Path, opened: list[IO[bytes]], layers: dict[str, list[Any]]
) -> None:
    try:
        file = path.open("rb")
    except OSError as e:
        raise UnreadableInputError("The file couldn't be read", input_path=path) from e
    opened.append(file)
    try:
        reader = PdfReader(file)
        encrypted = reader.is_encrypted
    except MemoryError:
        raise
    except (DependencyError, FileNotDecryptedError) as e:
        # AES encryption: pypdf can't even try the empty password without a library that
        # isn't bundled. Refused either way, so it is told apart from a damaged file here.
        raise PasswordProtectedError("The PDF is encrypted", input_path=path) from e
    except Exception as e:  # pypdf's own errors, and whatever a damaged file trips in it
        raise UnreadableInputError("The PDF couldn't be read", input_path=path) from e
    if encrypted:
        raise PasswordProtectedError("The PDF is encrypted", input_path=path)
    try:
        if len(reader.pages) == 0:
            raise UnreadableInputError("The PDF has no pages", input_path=path)
        writer.append(reader)
        _collect_layers(writer, reader, layers)
    except (ConversionError, MemoryError):
        raise
    except Exception as e:
        raise UnreadableInputError("The PDF couldn't be read", input_path=path) from e


def _collect_layers(writer: PdfWriter, reader: PdfReader, layers: dict[str, list[Any]]) -> None:
    """Remember which of this PDF's layers are hidden. pypdf copies the pages and not the
    document's layer settings, and without them a viewer shows every layer: a hidden draft mark
    or an alternate language would appear in the result."""
    found = reader.root_object.get("/OCProperties")
    if found is None:
        return
    properties = found.get_object()
    groups = list(properties.get("/OCGs", ArrayObject()).get_object())
    default = properties.get("/D", DictionaryObject()).get_object()

    def listed(key: str) -> list[Any]:
        return list(default.get(key, ArrayObject()).get_object())

    if default.get("/BaseState", "/ON") == "/OFF":  # everything hidden but the listed ones
        shown = {id(g.get_object()) for g in listed("/ON")}
        hidden = [g for g in groups if id(g.get_object()) not in shown]
    else:
        hidden = listed("/OFF")
    layers.setdefault("/OCGs", []).extend(g.clone(writer) for g in groups)
    layers.setdefault("/OFF", []).extend(g.clone(writer) for g in hidden)
    for key in _LAYER_LISTS:
        if key in default:
            layers.setdefault(key, []).extend(default[key].get_object().clone(writer))


def _write_layers(writer: PdfWriter, layers: dict[str, list[Any]]) -> None:
    if not layers.get("/OCGs"):
        return
    default = DictionaryObject()
    for key in ("/OFF", *_LAYER_LISTS):
        if layers.get(key):
            default[NameObject(key)] = ArrayObject(layers[key])
    properties = DictionaryObject()
    properties[NameObject("/OCGs")] = ArrayObject(layers["/OCGs"])
    properties[NameObject("/D")] = default
    writer.root_object[NameObject("/OCProperties")] = properties


def _append_image(writer: PdfWriter, path: Path, quality: int) -> None:
    try:
        with open_image(path) as im:
            try:
                animated = is_animated(im)
                source_format = im.format or ""
                orientation = im.getexif().get(_ORIENTATION, 1)
                dpi = _dpi(im)
                size, mode, icc = im.size, im.mode, im.info.get("icc_profile")
                core = None
                if source_format in _JPEG_FORMATS and mode in _JPEG_SPACES and not animated:
                    core = jpeg_core(path.read_bytes())
                as_it_is = core is not None  # else it is decoded and stored again
                if as_it_is:
                    # Decoded once, small and fast, only to know the file is whole: a JPEG cut
                    # short would be embedded as it is and show as a grey band.
                    im.draft(mode, (max(1, size[0] // 8), max(1, size[1] // 8)))
                im.load()
            except (OSError, SyntaxError, ValueError) as e:  # truncated / damaged data
                raise UnreadableInputError("The file couldn't be read") from e
            if animated:
                raise UnsupportedAnimatedError("Animated images aren't supported")
            if orientation not in _MATRICES:
                orientation = 1
            if core is not None:
                _jpeg_page(writer, core, size, mode, icc, orientation, dpi)
                return
            image = ImageOps.exif_transpose(im) or im
    except ConversionError as e:
        if e.input_path is None:
            e.input_path = path
        raise
    if orientation in _TURNED:
        dpi = (dpi[1], dpi[0])
    if source_format in _LOSSLESS:
        stream = _flate_stream(image)
    else:
        stream = _dct_stream(flatten(image), quality)
    _image_page(writer, stream, image.size, 1, dpi)


def _dpi(im: Image.Image) -> tuple[float, float]:
    """The resolution the image declares, per axis; ``DEFAULT_DPI`` where it declares none."""
    declared: Any = im.info.get("dpi")
    values: list[float] = []
    for axis in (0, 1):
        try:
            value = float(declared[axis])
        except (TypeError, ValueError, IndexError, KeyError, ZeroDivisionError):
            value = 0.0
        values.append(value if MIN_DPI <= value <= MAX_DPI else DEFAULT_DPI)
    return values[0], values[1]


def _page_size(pixels: tuple[int, int], dpi: tuple[float, float]) -> tuple[float, float]:
    """The page for an upright image of ``pixels``: its natural size, shrunk to ``PAGE_BOX``."""
    width = pixels[0] * 72.0 / dpi[0]
    height = pixels[1] * 72.0 / dpi[1]
    box = PAGE_BOX if height >= width else (PAGE_BOX[1], PAGE_BOX[0])
    scale = min(1.0, box[0] / width, box[1] / height)
    return width * scale, height * scale


def jpeg_core(data: bytes) -> bytes | None:
    """The image of a JPEG file and nothing else, byte for byte: the tables, the frame and the
    scans, up to the end of the first image.

    Left out: EXIF (the place, the device, a thumbnail), XMP, the color profile (carried as the
    PDF's own), comments, and whatever follows the image (a phone's motion clip, a second image).
    A viewer shows none of it, so it would travel unseen. ``None`` when the file isn't laid out
    as expected; the caller then decodes the image and stores it again."""
    if data[:2] != b"\xff\xd8":
        return None
    kept = [data[:2]]
    pos, size = 2, len(data)
    while True:
        if pos + 2 > size or data[pos] != 0xFF:
            return None
        marker = data[pos + 1]
        if marker == 0xFF:  # a fill byte before a marker
            pos += 1
            continue
        if marker == 0xD9:  # the end of the image
            kept.append(b"\xff\xd9")
            return b"".join(kept)
        if marker in (0x00, 0x01, 0xD8) or 0xD0 <= marker <= 0xD7 or pos + 4 > size:
            return None
        end = pos + 2 + int.from_bytes(data[pos + 2 : pos + 4], "big")
        if end < pos + 4 or end > size:
            return None
        if _is_image_segment(marker, data[pos + 4 : end]):
            kept.append(data[pos:end])
        pos = end
        if marker == 0xDA:  # a scan: its data runs to the next real marker
            found = SCAN_END.search(data, pos)
            if found is None:
                return None
            kept.append(data[pos : found.start()])
            pos = found.start()


def _is_image_segment(marker: int, payload: bytes) -> bool:
    if marker == 0xE0:  # JFIF, when it holds no thumbnail
        return payload[:5] == b"JFIF\x00" and payload[12:14] == b"\x00\x00"
    if marker == 0xEE:  # Adobe: how the colors are stored
        return True
    return not (0xE0 <= marker <= 0xEF or marker == 0xFE)  # other APPn and comments go


def _jpeg_page(
    writer: PdfWriter,
    data: bytes,
    stored: tuple[int, int],
    mode: str,
    icc: object,
    orientation: int,
    dpi: tuple[float, float],
) -> None:
    """A page whose image is the JPEG file's own image data (``jpeg_core``)."""
    space, components = _JPEG_SPACES[mode]
    stream = StreamObject()
    stream.set_data(data)
    stream[NameObject("/Filter")] = NameObject("/DCTDecode")
    stream[NameObject("/ColorSpace")] = _color_space(writer, space, components, icc)
    stream[NameObject("/BitsPerComponent")] = NumberObject(8)
    if orientation in _TURNED:
        shown, dpi = (stored[1], stored[0]), (dpi[1], dpi[0])
    else:
        shown = stored
    _image_page(writer, stream, shown, orientation, dpi, stored=stored)


def _color_space(writer: PdfWriter, device: str, components: int, icc: object) -> Any:
    """The device space, or the image's own profile with the device space as the fallback."""
    if (
        not isinstance(icc, bytes)
        or len(icc) < _ICC_HEADER
        or icc[16:20] != _ICC_SPACES[components]
    ):
        return NameObject(device)  # no profile, or one for another kind of image
    profile = StreamObject()
    profile.set_data(zlib.compress(icc))
    profile[NameObject("/Filter")] = NameObject("/FlateDecode")
    profile[NameObject("/N")] = NumberObject(components)
    profile[NameObject("/Alternate")] = NameObject(device)
    return ArrayObject([NameObject("/ICCBased"), _add(writer, profile)])


def _flate_stream(image: Image.Image) -> StreamObject:
    """The pixels, lossless: 1-bit, 8-bit grey, or RGB on white."""
    image = eight_bit(image)
    has_alpha = image.mode in ("LA", "PA", "RGBA") or "transparency" in image.info
    if image.mode == "1" and not has_alpha:
        space, bits = "/DeviceGray", 1
    elif image.mode == "L" and not has_alpha:
        space, bits = "/DeviceGray", 8
    else:
        image = flatten(image)
        space, bits = "/DeviceRGB", 8
    stream = StreamObject()
    stream.set_data(zlib.compress(image.tobytes(), 6))
    stream[NameObject("/Filter")] = NameObject("/FlateDecode")
    stream[NameObject("/ColorSpace")] = NameObject(space)
    stream[NameObject("/BitsPerComponent")] = NumberObject(bits)
    return stream


def _dct_stream(image: Image.Image, quality: int) -> StreamObject:
    """The pixels as a JPEG: for sources that were lossy already."""
    data = io.BytesIO()
    try:
        image.save(data, "JPEG", quality=quality)
    except (ValueError, TypeError, KeyError) as e:
        raise ConversionError("Can't encode this image for a PDF") from e
    stream = StreamObject()
    stream.set_data(data.getvalue())
    stream[NameObject("/Filter")] = NameObject("/DCTDecode")
    stream[NameObject("/ColorSpace")] = NameObject("/DeviceRGB")
    stream[NameObject("/BitsPerComponent")] = NumberObject(8)
    return stream


def _image_page(
    writer: PdfWriter,
    stream: StreamObject,
    shown: tuple[int, int],
    orientation: int,
    dpi: tuple[float, float],
    *,
    stored: tuple[int, int] | None = None,
) -> None:
    """Add a page of the image's shape and draw ``stream`` on all of it."""
    stored = stored or shown
    stream[NameObject("/Type")] = NameObject("/XObject")
    stream[NameObject("/Subtype")] = NameObject("/Image")
    stream[NameObject("/Width")] = NumberObject(stored[0])
    stream[NameObject("/Height")] = NumberObject(stored[1])
    width, height = _page_size(shown, dpi)
    # A sliver of an image keeps its size on a page a viewer accepts, centered.
    page_width, page_height = max(width, MIN_PAGE_SIDE), max(height, MIN_PAGE_SIDE)
    left, bottom = (page_width - width) / 2, (page_height - height) / 2
    values = {"W": width, "-W": -width, "H": height, "-H": -height, "0": 0.0}
    a, b, c, d, e, f = (values[k] for k in _MATRICES[orientation])
    matrix = (a, b, c, d, e + left, f + bottom)
    page = writer.add_blank_page(page_width, page_height)
    page[NameObject("/Resources")] = DictionaryObject(
        {NameObject("/XObject"): DictionaryObject({NameObject("/Im0"): _add(writer, stream)})}
    )
    content = DecodedStreamObject()
    content.set_data(("q " + " ".join(f"{v:.4f}" for v in matrix) + " cm /Im0 Do Q").encode())
    page[NameObject("/Contents")] = _add(writer, content)


def _add(writer: PdfWriter, obj: StreamObject) -> IndirectObject:
    # pypdf has no public name for this; the version is pinned, and the tests read the result
    # back with PDFium.
    return writer._add_object(obj)
