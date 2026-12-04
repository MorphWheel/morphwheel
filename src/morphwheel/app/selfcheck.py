"""The build's smoke test for the bundled PDF tools (S17) and Office converter (S19):
``--worker-check``.

A converter that works from source can still fail frozen: ``pdfium.dll`` not collected, a module
PyInstaller didn't see. So the check runs both PDF tools once in the real workers, on two files
it makes itself, asks for the small picture of each (the Combine window's, S18), and reports
the first thing that goes wrong.

The inputs are written with the standard library alone (a PNG and a one-page PDF, by hand): the
GUI process never imports a converter or its libraries (R5). Everything happens in a temporary
folder of its own, which is removed afterwards.

The Office check converts a small Word document. Where Office is installed that is a real
conversion; where it isn't (the release runner), "Office couldn't be started" is the expected
answer, and it still proves the worker reached comtypes: a build without it fails otherwise.
"""

from __future__ import annotations

import struct
import tempfile
import threading
import zipfile
import zlib
from pathlib import Path

from morphwheel.core.errors import ErrorCode
from morphwheel.core.formats import FormatId
from morphwheel.core.jobs import Task, TaskResult, TaskStatus
from morphwheel.engine.worker_main import PreviewResult
from morphwheel.engine.worker_pool import WorkerPool
from morphwheel.plugins.manifest import OFFICE_PLUGIN_ID, PDF_TOOLS_PLUGIN_ID, bundled_manifest

CHECK_TIMEOUT_S = 60.0
_PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
_PNG_SIDE = 8


def write_png(path: Path) -> Path:
    """A small opaque RGB PNG."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    row = b"\x00" + bytes((200, 60, 30)) * _PNG_SIDE  # filter 0, then the pixels
    header = struct.pack(">IIBBBBB", _PNG_SIDE, _PNG_SIDE, 8, 2, 0, 0, 0)
    path.write_bytes(
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(row * _PNG_SIDE))
        + chunk(b"IEND", b"")
    )
    return path


def write_pdf(path: Path) -> Path:
    """A one-page PDF with a filled square, and a correct cross-reference table."""
    content = b"0.1 0.3 0.8 rg 10 10 52 52 re f"
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 72 72] /Contents 4 0 R >>",
        b"<< /Length %d >>\nstream\n" % len(content) + content + b"\nendstream",
    ]
    data = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(data))
        data += b"%d 0 obj\n" % number + body + b"\nendobj\n"
    xref = len(data)
    data += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    for offset in offsets:
        data += b"%010d 00000 n \n" % offset
    data += b"trailer\n<< /Size %d /Root 1 0 R >>\n" % (len(objects) + 1)
    data += b"startxref\n%d\n%%%%EOF\n" % xref
    path.write_bytes(bytes(data))
    return path


_DOCX_PARTS = {
    "[Content_Types].xml": (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" '
        'ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-'
        'officedocument.wordprocessingml.document.main+xml"/></Types>'
    ),
    "_rels/.rels": (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/'
        'relationships/officeDocument" Target="word/document.xml"/></Relationships>'
    ),
    "word/document.xml": (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body><w:p><w:r><w:t>Morphwheel</w:t></w:r></w:p></w:body></w:document>"
    ),
}


def write_docx(path: Path) -> Path:
    """The smallest Word document Word opens."""
    with zipfile.ZipFile(path, "x", zipfile.ZIP_DEFLATED) as archive:
        for name, text in _DOCX_PARTS.items():
            archive.writestr(name, text)
    return path


def check_office(pool: WorkerPool, timeout_s: float = CHECK_TIMEOUT_S) -> tuple[str | None, str]:
    """Convert a Word document. ``(None, what happened)`` when the worker did its part: the PDF
    made, or Office not found here; otherwise ``(what failed, "")``."""
    (target,) = (
        t for t in bundled_manifest(OFFICE_PLUGIN_ID).targets if FormatId.DOCX in t.accepts
    )
    with tempfile.TemporaryDirectory(prefix="morphwheel-check-", ignore_cleanup_errors=True) as tmp:
        folder = Path(tmp)
        document = write_docx(folder / "document.docx")
        task = Task("worker-check", 3, document, target, folder, source_format=FormatId.DOCX)
        result = _run(pool, task, timeout_s)
        if result is None:
            return "office: no answer from the worker", ""
        if result.status is TaskStatus.OK and result.output is not None:
            return None, "converted"
        if result.error is ErrorCode.APP_UNAVAILABLE:
            return None, "no Microsoft Office here"
        return f"office: {_why(result)}", ""


def check_pdf_tools(pool: WorkerPool, timeout_s: float = CHECK_TIMEOUT_S) -> str | None:
    """Combine an image and a PDF, then render the result's pages. ``None`` when both worked,
    otherwise what failed. ``pool`` must be running and configured with the PDF tools."""
    targets = {t.id: t for t in bundled_manifest(PDF_TOOLS_PLUGIN_ID).targets}
    with tempfile.TemporaryDirectory(prefix="morphwheel-check-", ignore_cleanup_errors=True) as tmp:
        folder = Path(tmp)
        image, document = write_png(folder / "image.png"), write_pdf(folder / "document.pdf")
        combine = Task(
            "worker-check",
            1,
            image,
            targets["combine"],
            folder,
            source_format=FormatId.PNG,
            more_sources=(document,),
        )
        combined = _run(pool, combine, timeout_s)
        if combined is None:
            return "combine: no answer from the worker"
        if combined.status is not TaskStatus.OK or combined.output is None:
            return f"combine: {_why(combined)}"
        pages = _run(
            pool,
            Task(
                "worker-check",
                2,
                combined.output.path,
                targets["pages_png"],
                folder,
                source_format=FormatId.PDF,
            ),
            timeout_s,
        )
        if pages is None:
            return "pages: no answer from the worker"
        if pages.status is not TaskStatus.OK or pages.output is None:
            return f"pages: {_why(pages)}"
        made = len(pages.output.members)
        if made != 2:
            return f"pages: {made} images from a PDF of 2 pages"
        if any(member.size == 0 for member in pages.output.members):
            return "pages: an empty image"
        for source, count in ((image, 1), (combined.output.path, 2)):
            picture = _preview(pool, source, timeout_s)
            if picture is None:
                return f"preview of {source.name}: no answer from the worker"
            if picture.png is None or not picture.png.startswith(_PNG_MAGIC):
                return f"preview of {source.name}: {picture.detail or 'not a PNG'}"
            if picture.pages != count:
                return f"preview of {source.name}: {picture.pages} pages, not {count}"
    return None


def _run(pool: WorkerPool, task: Task, timeout_s: float) -> TaskResult | None:
    done = threading.Event()
    results: list[TaskResult] = []

    def finished(result: TaskResult) -> None:
        results.append(result)
        done.set()

    pool.run(task, finished)
    done.wait(timeout_s)
    return results[0] if results else None


def _preview(pool: WorkerPool, path: Path, timeout_s: float) -> PreviewResult | None:
    done = threading.Event()
    results: list[PreviewResult] = []

    def finished(result: PreviewResult) -> None:
        results.append(result)
        done.set()

    pool.preview(PDF_TOOLS_PLUGIN_ID, path, 96, finished)
    done.wait(timeout_s)
    return results[0] if results else None


def _why(result: TaskResult) -> str:
    code = result.error.value if result.error is not None else result.status.value
    detail = (result.detail or "").strip().splitlines()
    return f"{code} ({detail[-1]})" if detail else code
