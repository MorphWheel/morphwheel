"""The Office converter on this PC's own Microsoft Office (S19; RD-63, RD-65, RD-71).

Skipped where Office isn't installed (CI) and per test while the matching application is
already running, so a run never touches a window of the user's. Every input is built here.

``LOCALAPPDATA`` points at the test's own folder: the private work folders go there, and the
worker processes these tests start inherit it.

Traceability: a ``.docx``, ``.xlsx`` and ``.pptx`` become PDFs through ``run_task`` (the
engine's source fingerprint included); a picture linked to a URL makes no request (and the
uncleaned file does, the negative control); an encrypted file is refused before Office starts;
a killed worker takes its Office with it; the source and its download mark stay as they were;
macros never run (the canary, once its files exist: ``MORPHWHEEL_CANARY_DIR``).
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
import textwrap
import threading
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from pypdf import PdfReader

from morphwheel.builtin.office import _win32
from morphwheel.builtin.office import converter as office_converter
from morphwheel.builtin.office.session import APPS
from morphwheel.core.catalog import Engine, Target
from morphwheel.core.errors import ErrorCode
from morphwheel.core.formats import FormatId
from morphwheel.core.jobs import Task, TaskResult, TaskStatus
from morphwheel.engine.worker_main import run_task
from morphwheel.platform.office import find_office
from morphwheel.plugins.loader import ConverterCache, PluginSpec
from morphwheel.plugins.manifest import OFFICE_PLUGIN_ID, bundled_manifest
from office_files import OD, docx_parts, rels, write, xlsx_parts

FOUND = find_office()
pytestmark = [
    pytest.mark.integration,
    pytest.mark.office,
    pytest.mark.skipif(not FOUND, reason="Microsoft Office isn't installed here"),
]

MANIFEST = bundled_manifest(OFFICE_PLUGIN_ID)
SPEC = PluginSpec(MANIFEST.plugin.id, MANIFEST.plugin.entry, None)
SPECS = {SPEC.plugin_id: SPEC}
TARGET: dict[FormatId, Target] = {f: t for t in MANIFEST.targets for f in t.accepts}
FORMATS = {".docx": FormatId.DOCX, ".xlsx": FormatId.XLSX, ".pptx": FormatId.PPTX}
ENGINE_OF = {".docx": Engine.WORD, ".xlsx": Engine.EXCEL, ".pptx": Engine.POWERPOINT}
OLE2 = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"


# --------------------------------------------------------------------------- helpers
def needs(engine: Engine) -> None:
    if engine not in FOUND:
        pytest.skip(f"{APPS[engine].prog_id} isn't installed")
    if _win32.process_ids(APPS[engine].image):
        pytest.skip(f"{APPS[engine].image} is running: the test leaves the user's Office alone")


@pytest.fixture(autouse=True)
def _private_local_data(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))


@pytest.fixture(autouse=True)
def _office_quits_by_itself(caplog: pytest.LogCaptureFixture) -> Iterator[None]:
    """Office must go on ``Quit``: ending its process is the fallback, never the way."""
    caplog.set_level(logging.INFO, logger="morphwheel.builtin.office")
    yield
    ended = [r.getMessage() for r in caplog.records if "didn't quit" in r.getMessage()]
    assert ended == []


def task(source: Path) -> Task:
    suffix = source.suffix.lower()
    return Task(
        "job",
        1,
        source,
        TARGET[FORMATS[suffix]],
        source.parent.parent / "fallback",
        source_format=FORMATS[suffix],
    )


def run(source: Path) -> TaskResult:
    return run_task(task(source), ConverterCache(), SPECS)


def ok(result: TaskResult) -> Path:
    assert result.status is TaskStatus.OK, (result.error, result.detail)
    assert result.output is not None
    return result.output.path


def text_of(pdf: Path) -> str:
    return "".join(page.extract_text() for page in PdfReader(pdf).pages)


def no_office_left(engine: Engine, before: set[int], seconds: float = 15) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if not _win32.process_ids(APPS[engine].image) - before:
            return True
        time.sleep(0.25)
    return False


def make_pptx(path: Path, text: str) -> Path:
    """A presentation saved by PowerPoint itself (an archive it opens needs a master, a layout
    and a theme: dozens of parts). Run in its own process, with a time limit, and tied to a
    kill-on-close job: a PowerPoint that saved a file can stay after ``Quit`` (seen here)."""
    script = textwrap.dedent(
        """
        import sys, comtypes, comtypes.client
        from morphwheel.builtin.office import _win32
        before = _win32.process_ids("POWERPNT.EXE")
        comtypes.CoInitialize()
        app = comtypes.client.CreateObject("PowerPoint.Application", dynamic=True)
        (pid,) = _win32.process_ids("POWERPNT.EXE") - before
        process, job = _win32.Process(pid), _win32.Job()
        job.assign(process)
        try:
            deck = app.Presentations.Add(False)
            slide = deck.Slides.Add(1, 12)  # blank
            slide.Shapes.AddTextbox(1, 50, 50, 600, 100).TextFrame.TextRange.Text = sys.argv[2]
            deck.SaveAs(sys.argv[1], 24)  # .pptx
            deck.Close()
            deck = slide = None
        finally:
            app.Quit()
            app = None
            process.wait(10)
            job.close()  # ends it if it stayed
            process.close()
        """
    )
    before = _win32.process_ids("POWERPNT.EXE")
    subprocess.run([sys.executable, "-c", script, str(path), text], check=True, timeout=120)
    assert no_office_left(Engine.POWERPOINT, before)
    return path


@pytest.fixture(scope="module")
def pptx_source(tmp_path_factory: pytest.TempPathFactory) -> Path:
    needs(Engine.POWERPOINT)
    return make_pptx(tmp_path_factory.mktemp("pptx") / "deck.pptx", "Hello from Morphwheel")


def source(tmp_path: Path, suffix: str, pptx_source: Path | None = None) -> Path:
    folder = tmp_path / "d"
    folder.mkdir()
    path = folder / f"report{suffix}"
    if suffix == ".docx":
        return write(path, docx_parts())
    if suffix == ".xlsx":
        return write(path, xlsx_parts())
    assert pptx_source is not None
    shutil.copyfile(pptx_source, path)
    return path


class Listener:
    """An HTTP server on 127.0.0.1 that counts every request it gets."""

    def __init__(self) -> None:
        hits = self.hits = list[str]()

        class Handler(BaseHTTPRequestHandler):
            def _any(self) -> None:
                hits.append(f"{self.command} {self.path}")
                self.send_response(200)
                self.send_header("Content-Length", "0")
                self.end_headers()

            do_GET = do_HEAD = do_OPTIONS = do_PROPFIND = _any  # noqa: N815

            def log_message(self, *args: object) -> None:
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def listener() -> Iterator[Listener]:
    server = Listener()
    yield server
    server.close()


# --------------------------------------------------------------------------- conversion
@pytest.mark.parametrize("suffix", [".docx", ".xlsx"])
def test_a_document_becomes_a_pdf_beside_it(
    tmp_path: Path, suffix: str, caplog: pytest.LogCaptureFixture
) -> None:
    engine = ENGINE_OF[suffix]
    needs(engine)
    src = source(tmp_path, suffix)
    before_bytes = src.read_bytes()
    before = _win32.process_ids(APPS[engine].image)
    out = ok(run(src))
    assert out == src.with_suffix(".pdf")
    assert out.read_bytes().startswith(b"%PDF")
    assert "Hello from Morphwheel" in text_of(out)
    assert src.read_bytes() == before_bytes
    assert sorted(p.name for p in src.parent.iterdir()) == sorted([src.name, out.name])
    assert no_office_left(engine, before)
    assert not any((tmp_path / "local" / "Morphwheel" / "office").glob("*/document*"))
    # The quit guard reads these records: it sees the session's log, so it can fail.
    assert any(" started (process " in r.getMessage() for r in caplog.records)


def test_a_presentation_becomes_a_pdf(tmp_path: Path, pptx_source: Path) -> None:
    needs(Engine.POWERPOINT)
    src = source(tmp_path, ".pptx", pptx_source)
    out = ok(run(src))
    assert out == src.with_suffix(".pdf")
    assert "Hello from Morphwheel" in text_of(out)
    assert no_office_left(Engine.POWERPOINT, set())


def test_the_download_mark_stays_on_the_source(tmp_path: Path) -> None:
    needs(Engine.WORD)
    src = source(tmp_path, ".docx")
    mark = b"[ZoneTransfer]\r\nZoneId=3\r\nHostUrl=https://example.com/report.docx\r\n"
    stream = Path(f"{src}:Zone.Identifier")
    stream.write_bytes(mark)
    ok(run(src))
    assert stream.read_bytes() == mark


def test_two_documents_at_once_each_in_its_own_word(tmp_path: Path) -> None:
    """A drag of several files: two workers, two Words alive together, each found by its own
    window title and ended by its own job."""
    from morphwheel.engine.worker_pool import WorkerPool

    needs(Engine.WORD)
    folder = tmp_path / "d"
    folder.mkdir()
    sources = [write(folder / f"part {n}.docx", docx_parts(f"Part number {n}")) for n in (1, 2)]
    before = _win32.process_ids("WINWORD.EXE")
    pool = WorkerPool(size=2, task_timeout_s=120.0, plugins=[SPEC])
    pool.start()
    results: list[TaskResult] = []
    done = threading.Event()

    def finished(result: TaskResult) -> None:
        results.append(result)
        if len(results) == len(sources):
            done.set()

    try:
        pool.wait_ready()
        for n, src in enumerate(sources, 1):
            pool.run(
                Task("job", n, src, TARGET[FormatId.DOCX], tmp_path / "fallback",
                     source_format=FormatId.DOCX),
                finished,
            )  # fmt: skip
        assert done.wait(180)
    finally:
        pool.shutdown()
    for result in results:
        out = ok(result)
        assert f"Part number {result.task_id}" in text_of(out)
    assert no_office_left(Engine.WORD, before)


# --------------------------------------------------------------------------- reaching out
def test_a_linked_picture_is_never_fetched(
    tmp_path: Path, listener: Listener, monkeypatch: pytest.MonkeyPatch
) -> None:
    needs(Engine.WORD)
    folder = tmp_path / "d"
    folder.mkdir()
    src = write(folder / "linked.docx", docx_parts(linked=f"{listener.base}/picture.png"))
    ok(run(src))
    assert listener.hits == []

    # The negative control: the same file without the cleaning makes Word fetch the picture.
    def plain_copy(original: Path, copy: Path) -> int:
        shutil.copyfile(original, copy)
        return 0

    monkeypatch.setattr(office_converter, "private_copy", plain_copy)
    (folder / "linked.pdf").unlink()
    ok(run(src))
    assert listener.hits, "the uncleaned file made no request: the test proves nothing"


def test_an_embedded_web_page_is_refused_and_fetches_nothing(
    tmp_path: Path, listener: Listener, monkeypatch: pytest.MonkeyPatch
) -> None:
    """S19 review: Word imports an altChunk's HTML on open and loads its pictures. The file is
    refused before Office starts; without that refusal (the control) Word makes the request."""
    needs(Engine.WORD)
    folder = tmp_path / "d"
    folder.mkdir()
    parts = docx_parts()
    parts["[Content_Types].xml"] = str(parts["[Content_Types].xml"]).replace(
        "</Types>", '<Default Extension="htm" ContentType="text/html"/></Types>'
    )
    parts["word/afchunk.htm"] = f'<html><body><img src="{listener.base}/chunk.png"></body></html>'
    parts["word/_rels/document.xml.rels"] = rels(("rIdC", "aFChunk", "afchunk.htm", None))
    parts["word/document.xml"] = str(parts["word/document.xml"]).replace(
        "</w:body>", f'<w:altChunk xmlns:r="{OD}" r:id="rIdC"/></w:body>'
    )
    src = write(folder / "chunk.docx", parts)
    assert run(src).error is ErrorCode.ACTIVE_CONTENT
    assert listener.hits == []

    def plain_copy(original: Path, copy: Path) -> int:
        shutil.copyfile(original, copy)
        return 0

    monkeypatch.setattr(office_converter, "private_copy", plain_copy)
    ok(run(src))
    assert listener.hits, "the unrefused file made no request: the test proves nothing"


# --------------------------------------------------------------------------- refusals
def test_an_encrypted_file_is_refused_before_office_starts(tmp_path: Path) -> None:
    needs(Engine.WORD)
    folder = tmp_path / "d"
    folder.mkdir()
    src = folder / "secret.docx"
    src.write_bytes(OLE2 + b"\0" * 504 + "EncryptedPackage".encode("utf-16-le") + b"\0" * 512)
    before = _win32.process_ids("WINWORD.EXE")
    result = run(src)
    assert result.error is ErrorCode.PASSWORD_PROTECTED
    assert _win32.process_ids("WINWORD.EXE") == before
    assert sorted(p.name for p in folder.iterdir()) == ["secret.docx"]


def test_a_macro_file_under_a_document_name_is_refused(tmp_path: Path) -> None:
    needs(Engine.WORD)
    folder = tmp_path / "d"
    folder.mkdir()
    parts = docx_parts()
    parts["word/vbaProject.bin"] = b"\0" * 64
    src = write(folder / "renamed.docx", parts)
    result = run(src)
    assert result.error is ErrorCode.ACTIVE_CONTENT


# --------------------------------------------------------------------------- the worker dies
def test_a_killed_worker_takes_its_office_with_it(tmp_path: Path) -> None:
    """The worker exits on the spot once Word is open; the job object ends Word."""
    needs(Engine.WORD)
    copy = write(tmp_path / "copy.docx", docx_parts())
    script = textwrap.dedent(
        """
        import os, sys
        from pathlib import Path
        from morphwheel.builtin.office.session import WindowsHost, export_pdf
        from morphwheel.core.catalog import Engine

        def progress(fraction):
            if fraction >= 0.3:  # our Word is running and tied to the job
                print("started", flush=True)
                os._exit(3)

        copy, pdf, cache = map(Path, sys.argv[1:4])
        export_pdf(Engine.WORD, copy, pdf, progress, WindowsHost(cache))
        """
    )
    before = _win32.process_ids("WINWORD.EXE")
    done = subprocess.run(
        [sys.executable, "-c", script, str(copy), str(tmp_path / "out.pdf"), str(tmp_path / "c")],
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert done.returncode == 3, done.stderr
    assert "started" in done.stdout
    assert no_office_left(Engine.WORD, before, seconds=5)


# --------------------------------------------------------------------------- macros (canary)
CANARY_DIR = os.environ.get("MORPHWHEEL_CANARY_DIR")


@pytest.mark.skipif(not CANARY_DIR, reason="the canary files aren't there yet (spike doc §5)")
@pytest.mark.parametrize(
    ("name", "engine"), [("canary.docm", Engine.WORD), ("canary.xlsm", Engine.EXCEL)]
)
def test_a_macro_never_runs(name: str, engine: Engine, tmp_path: Path) -> None:
    """The canary's macro writes ``%TEMP%\\mw-canary.txt`` on open. Opened by plain automation
    (macros on: the control), it must; opened by our session, it must not."""
    from morphwheel.builtin.office.session import WindowsHost, export_pdf

    needs(engine)
    assert CANARY_DIR is not None
    canary = Path(CANARY_DIR) / name
    if not canary.is_file():
        pytest.skip(f"{canary} isn't there")
    marker = Path(os.environ["TEMP"]) / "mw-canary.txt"
    copy = tmp_path / name
    shutil.copyfile(canary, copy)

    control = textwrap.dedent(
        """
        import sys, comtypes, comtypes.client
        from morphwheel.builtin.office import _win32
        before = _win32.process_ids(sys.argv[4])
        comtypes.CoInitialize()
        app = comtypes.client.CreateObject(sys.argv[1], dynamic=True)
        (pid,) = _win32.process_ids(sys.argv[4]) - before
        process, job = _win32.Process(pid), _win32.Job()
        job.assign(process)
        try:
            app.AutomationSecurity = 1  # macros on, as Office's own default under automation
            doc = getattr(app, sys.argv[2]).Open(sys.argv[3])
            doc.Close(False)
            doc = None
        finally:
            app.Quit()
            app = None
            process.wait(10)
            job.close()  # ends it if it stayed: an Excel that ran a macro can (seen here)
            process.close()
        """
    )
    marker.unlink(missing_ok=True)
    before = _win32.process_ids(APPS[engine].image)
    app = APPS[engine]
    subprocess.run(
        [sys.executable, "-c", control, app.prog_id, app.documents, str(copy), app.image],
        check=True,
        timeout=120,
    )
    assert no_office_left(engine, before)
    assert marker.is_file(), "the canary's macro didn't run even with macros on"

    marker.unlink()
    export_pdf(engine, copy, tmp_path / "out.pdf", lambda _f: None, WindowsHost(tmp_path / "c"))
    assert not marker.exists(), "a macro ran under Morphwheel"
    assert no_office_left(engine, before)
