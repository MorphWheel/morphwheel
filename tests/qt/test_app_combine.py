"""The app's Combine flow and the PDF targets, end to end (S18; DC-9 of RD-63, RD-70).

A Combine drop makes nothing by itself: the Combine window opens once the wheel is gone, a real
worker sends the pictures, and only the confirmed order reaches the dispatcher. Cancel, Esc and
a quit make nothing. Real files, a real worker process; the wheel is never shown.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from PIL import Image
from pypdf import PdfReader
from PySide6.QtCore import QCoreApplication
from pytestqt.qtbot import QtBot

from conftest import teardown_app
from morphwheel.app.application import Application
from morphwheel.core.formats import FileInfo, FormatId, Sniff
from morphwheel.core.jobs import DropRequest, JobOutcome
from morphwheel.settings.model import Pdf
from morphwheel.settings.paths import AppPaths
from morphwheel.ui.combine_window import CombineWindow
from morphwheel.ui.toasts.model import ToastKind

pytestmark = pytest.mark.usefixtures("qapp")

RED, GREEN, BLUE = (200, 30, 30), (30, 160, 30), (30, 30, 200)


@pytest.fixture
def app(app_paths_tmp: AppPaths) -> Iterator[Application]:
    application = Application(
        ["morphwheel", "--debug", "--motion", "off"],
        paths=app_paths_tmp,
        is_elevated=lambda: False,
        pool_size=1,
    )
    try:
        application.start()
        yield application
    finally:
        teardown_app(application)


def image(folder: Path, name: str, color: tuple[int, int, int]) -> FileInfo:
    folder.mkdir(exist_ok=True)
    path = folder / name
    Image.new("RGB", (200, 300), color).save(path)
    return FileInfo.from_path(path).with_sniff(Sniff(FormatId.PNG, False))


def pdf(folder: Path, name: str, colors: list[tuple[int, int, int]]) -> FileInfo:
    folder.mkdir(exist_ok=True)
    path = folder / name
    pages = [Image.new("RGB", (200, 300), c) for c in colors]
    pages[0].save(path, "PDF", save_all=True, append_images=pages[1:], resolution=72.0)
    return FileInfo.from_path(path).with_sniff(Sniff(FormatId.PDF, False))


def tree(folder: Path) -> list[str]:
    return sorted(str(p.relative_to(folder)).replace("\\", "/") for p in folder.rglob("*"))


def drop(app: Application, target: str, *files: FileInfo) -> None:
    app.controller.drop_received.emit(DropRequest(files, target, 0))


def shown(app: Application, qtbot: QtBot) -> CombineWindow:
    qtbot.waitUntil(
        lambda: app.combine_window is not None and app.combine_window.waiting, timeout=5000
    )
    window = app.combine_window
    assert window is not None
    return window


def page_colors(path: Path) -> list[str]:
    """Each page's dominant color, by name, from the image the page holds."""
    names = []
    for page in PdfReader(path).pages:
        (picture,) = page.images
        r, g, _ = picture.image.convert("RGB").getpixel((5, 5))
        names.append("red" if r > 150 else "green" if g > 120 else "blue")
    return names


def test_a_combine_drop_makes_nothing_until_the_order_is_confirmed(
    app: Application, qtbot: QtBot, tmp_path: Path
) -> None:
    folder = tmp_path / "scans"
    files = (
        image(folder, "scan10.png", BLUE),
        image(folder, "scan2.png", GREEN),
        pdf(folder, "scan1.pdf", [RED, RED, RED]),
    )
    before = tree(folder)
    started: list[str] = []
    app.dispatcher.job_started.connect(lambda job_id, count: started.append(job_id))
    drop(app, "combine", *files)
    window = shown(app, qtbot)
    assert window.isVisible()
    assert [p.name for p in window.order()] == ["scan1.pdf", "scan2.png", "scan10.png"]
    assert started == []  # nothing was submitted
    assert app.dispatcher.active_jobs == 0
    assert app.toasts.visible == ()
    assert not app._idle  # an update must not quit the app under the question
    assert tree(folder) == before

    # The pictures come from a real worker: the PDF's row learns its page count.
    qtbot.waitUntil(lambda: "3 pages" in window.list.item(0).text(), timeout=60_000)
    assert tree(folder) == before  # a preview writes nothing

    window.list.setCurrentRow(2)
    window.move_current(-1)
    window.move_current(-1)  # scan10 first
    with qtbot.waitSignal(app.dispatcher.job_finished, timeout=60_000) as blocker:
        window.combine_button.click()
    result = blocker.args[0]
    assert result.outcome is JobOutcome.SUCCESS
    assert result.file_count == 3
    out = folder / "scan10 (combined).pdf"  # named after the first file of the chosen order
    assert tree(folder) == sorted([*before, "scan10 (combined).pdf"])
    assert page_colors(out) == ["blue", "red", "red", "red", "green"]
    assert not window.isVisible()

    (toast,) = app.toasts.visible
    assert toast.model.kind is ToastKind.SUCCESS
    assert toast.model.title == "Combined into one PDF"
    assert toast.model.body.startswith("scan10 (combined).pdf · 3 files · ")
    assert [a.label for a in toast.model.actions] == ["Show in folder", "Undo"]
    confirm = toast.model.actions[1].confirm
    assert confirm is not None
    assert confirm.title == "Move scan10 (combined).pdf to the Recycle Bin?"
    assert confirm.body == "The originals stay where they are."
    assert app.undo.can_undo(result.job_id)
    assert app._idle


def test_the_window_waits_for_the_wheel_to_hide(
    app: Application, qtbot: QtBot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """C1: no window opens while a drag may be alive. The wheel's ``hidden`` opens it."""
    folder = tmp_path / "scans"
    files = (image(folder, "a.png", RED), image(folder, "b.png", GREEN))
    up = [True]
    monkeypatch.setattr(app.window, "isVisible", lambda: up[0])
    drop(app, "combine", *files)
    for _ in range(5):
        QCoreApplication.processEvents()
    assert app.combine_window is None
    assert app.dispatcher.active_jobs == 0
    up[0] = False
    app.window.hidden.emit()
    window = shown(app, qtbot)
    assert [p.name for p in window.order()] == ["a.png", "b.png"]
    assert tree(folder) == ["a.png", "b.png"]


@pytest.mark.parametrize("how", ["button", "close", "stop"])
def test_a_cancelled_combine_makes_nothing(
    app: Application, qtbot: QtBot, tmp_path: Path, how: str
) -> None:
    folder = tmp_path / "scans"
    files = (image(folder, "a.png", RED), image(folder, "b.png", GREEN))
    started: list[str] = []
    app.dispatcher.job_started.connect(lambda job_id, count: started.append(job_id))
    drop(app, "combine", *files)
    window = shown(app, qtbot)
    cancels: dict[str, Callable[[], object]] = {
        "button": window.cancel_button.click,
        "close": window.close,
        "stop": app.stop,
    }
    cancels[how]()
    for _ in range(5):
        QCoreApplication.processEvents()
    assert not window.isVisible()
    assert not window.waiting
    assert started == []
    assert app.dispatcher.active_jobs == 0
    assert app.toasts.visible == ()
    assert tree(folder) == ["a.png", "b.png"]
    assert not (tmp_path / "Downloads").exists() or not list(
        (tmp_path / "Downloads").rglob("*.pdf")
    )
    if how != "stop":
        assert app._idle
        window.confirm()  # an answer after the answer changes nothing
        for _ in range(5):
            QCoreApplication.processEvents()
        assert started == []


def test_a_second_combine_drop_replaces_the_files_of_the_first(
    app: Application, qtbot: QtBot, tmp_path: Path
) -> None:
    first = tmp_path / "first"
    second = tmp_path / "second"
    drop(app, "combine", image(first, "a.png", RED), image(first, "b.png", GREEN))
    window = shown(app, qtbot)
    drop(app, "combine", image(second, "y.png", BLUE), image(second, "x.png", GREEN))
    qtbot.waitUntil(lambda: [p.name for p in window.order()] == ["x.png", "y.png"], timeout=5000)
    with qtbot.waitSignal(app.dispatcher.job_finished, timeout=60_000) as blocker:
        window.confirm()
    assert blocker.args[0].outcome is JobOutcome.SUCCESS
    assert tree(first) == ["a.png", "b.png"]  # the first drop was never made
    assert tree(second) == ["x (combined).pdf", "x.png", "y.png"]
    assert page_colors(second / "x (combined).pdf") == ["green", "blue"]


def test_one_image_dropped_on_pdf_goes_through_the_pdf_tools(
    app: Application, qtbot: QtBot, tmp_path: Path
) -> None:
    folder = tmp_path / "pictures"
    info = image(folder, "photo.png", GREEN)
    route = app.catalog.route("pdf", FormatId.PNG)
    assert route is not None
    assert route.provider == "pdf_tools"
    with qtbot.waitSignal(app.dispatcher.job_finished, timeout=60_000) as blocker:
        drop(app, "pdf", info)
    assert blocker.args[0].outcome is JobOutcome.SUCCESS
    assert app.combine_window is None  # one file, one PDF: no question
    assert tree(folder) == ["photo.pdf", "photo.png"]
    assert page_colors(folder / "photo.pdf") == ["green"]
    (toast,) = app.toasts.visible
    assert toast.model.title == "Converted to PDF"


def test_the_page_resolution_setting_reaches_the_pages_and_the_toast_names_the_folder(
    app: Application, qtbot: QtBot, tmp_path: Path
) -> None:
    folder = tmp_path / "docs"
    info = pdf(folder, "report.pdf", [RED, GREEN])
    app.settings_store.update(pdf=Pdf(page_dpi=72))
    with qtbot.waitSignal(app.dispatcher.job_finished, timeout=60_000) as blocker:
        drop(app, "pages_png", info)
    result = blocker.args[0]
    assert result.outcome is JobOutcome.SUCCESS
    (made,) = [p for p in folder.iterdir() if p.is_dir()]
    pages = sorted(made.iterdir())
    assert len(pages) == 2
    with Image.open(pages[0]) as im:
        assert im.size == (200, 300)  # 72 dpi: one pixel a point; the default would give 417
    (toast,) = app.toasts.visible
    assert toast.model.title == "2 pages saved as PNG"
    assert toast.model.body == f"In the new folder {made.name}"
    assert [a.label for a in toast.model.actions] == ["Show in folder", "Undo"]


def test_an_answer_drops_the_pictures_still_queued(
    app: Application, qtbot: QtBot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review: the confirmed job waited behind the pictures of its own window."""
    dropped: list[int] = []
    cancel_previews = app.pool.cancel_previews

    def spy() -> None:
        dropped.append(1)
        cancel_previews()

    monkeypatch.setattr(app.pool, "cancel_previews", spy)
    folder = tmp_path / "scans"
    files = (image(folder, "a.png", RED), image(folder, "b.png", GREEN))
    drop(app, "combine", *files)
    window = shown(app, qtbot)
    assert len(dropped) == 1  # a newer set replaces what was asked for before
    window.cancel()
    assert len(dropped) == 2
    drop(app, "combine", *files)
    shown(app, qtbot)
    with qtbot.waitSignal(app.dispatcher.job_finished, timeout=60_000):
        window.confirm()
    assert len(dropped) == 4


def test_quitting_under_the_question_starts_no_update(
    app: Application, qtbot: QtBot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review: the cancel that a quit sends went on to start a waiting update's download."""
    started: list[int] = []
    monkeypatch.setattr(app, "start_update", lambda: started.append(1))
    folder = tmp_path / "scans"
    drop(app, "combine", image(folder, "a.png", RED), image(folder, "b.png", GREEN))
    window = shown(app, qtbot)
    app._update_wanted = True  # Update was clicked while the window waited
    app.stop()
    for _ in range(5):
        QCoreApplication.processEvents()
    assert started == []
    assert not window.waiting
    assert tree(folder) == ["a.png", "b.png"]


def test_stop_lets_go_of_the_window(app: Application, qtbot: QtBot, tmp_path: Path) -> None:
    """A window still held when Python finalizes is destroyed by Qt too late: a crash at exit
    (0xC0000409, seen on CI after S18). ``stop()`` lets go of it while Qt is alive."""
    import gc
    import weakref

    folder = tmp_path / "scans"
    drop(app, "combine", image(folder, "a.png", RED), image(folder, "b.png", GREEN))
    gone = weakref.ref(shown(app, qtbot))
    app.stop()
    gc.collect()
    assert app.combine_window is None
    assert gone() is None
