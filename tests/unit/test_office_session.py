"""``builtin.office.session`` against a fake Office: the order of the safety steps, and the end.

The real Office is driven in ``tests/integration/test_office.py``; here every rule is checked
without one, so CI (no Office) holds them too. The fake records each call in ``events``.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import pytest

from morphwheel.builtin.office import session
from morphwheel.builtin.office.session import (
    BY_UI,
    EXCEL_CALCULATION_MANUAL,
    FORCE_DISABLE,
    export_pdf,
)
from morphwheel.core.catalog import Engine
from morphwheel.plugins.api import (
    ApplicationInUseError,
    ApplicationUnavailableError,
    ConversionError,
    PasswordProtectedError,
    UnreadableInputError,
)


class Recorder:
    """An object whose attribute writes are recorded; reads give what was written."""

    def __init__(self, events: list[str], name: str, **values: Any) -> None:
        object.__setattr__(self, "_events", events)
        object.__setattr__(self, "_name", name)
        object.__setattr__(self, "_values", dict(values))

    def __getattr__(self, attr: str) -> Any:
        values = object.__getattribute__(self, "_values")
        if attr in values:
            return values[attr]
        raise AttributeError(attr)

    def __setattr__(self, attr: str, value: Any) -> None:
        self._events.append(f"{self._name}.{attr}={value}")
        if attr in self._sticky:
            return
        self._values[attr] = value

    _sticky: frozenset[str] = frozenset()


class Document:
    def __init__(self, app: FakeApp) -> None:
        self.app = app

    def ExportAsFixedFormat(self, *args: Any) -> None:  # noqa: N802
        self.app.events.append("export")
        time.sleep(self.app.export_seconds)
        if self.app.export_fails:
            raise RuntimeError("COMError: export")
        Path(str(args[0] if self.app.kind is not Engine.EXCEL else args[1])).write_bytes(b"%PDF")

    def SaveCopyAs(self, path: str, kind: int) -> None:  # noqa: N802
        self.app.events.append(f"savecopy:{kind}")
        Path(path).write_bytes(b"%PDF")

    def Close(self, *args: Any) -> None:  # noqa: N802
        self.app.events.append("close")
        if self.app.close_fails:
            raise RuntimeError("COMError: the application is busy")
        self.app.open_documents -= 1


class Collection:
    def __init__(self, app: FakeApp) -> None:
        self.app = app

    @property
    def Count(self) -> int:  # noqa: N802
        return self.app.open_documents + self.app.users_documents

    def Open(self, *args: Any) -> Document:  # noqa: N802
        self.app.events.append(f"open:{args[0]}")
        if self.app.open_error:
            raise RuntimeError(self.app.open_error)
        self.app.open_documents += 1
        return Document(self.app)

    def Add(self) -> Document:  # noqa: N802
        self.app.events.append("add")
        self.app.open_documents += 1
        return Document(self.app)


class FakeApp(Recorder):
    _sticky = frozenset()

    def __init__(self, kind: Engine, events: list[str], **behaviour: Any) -> None:
        super().__init__(events, "app", Visible=False, Hwnd=4242, Caption="")
        for k, v in {
            "kind": kind,
            "events": events,
            "open_documents": 0,
            "users_documents": 0,
            "open_error": None,
            "export_fails": False,
            "quits": True,
            "security_sticks": True,
            "close_fails": False,
            "export_seconds": 0.0,
        }.items():
            object.__setattr__(self, k, behaviour.get(k, v))
        defaults = dict.fromkeys(session.WORD_OPTIONS, False) | behaviour.get("options", {})
        options = Recorder(events, "options", **defaults)
        self._values["Options"] = options
        self._values["NormalTemplate"] = Recorder(events, "template")
        collection = Collection(self)
        self._values[session.APPS[kind].documents] = collection
        self._values["Workbooks"] = collection if kind is Engine.EXCEL else None

    def __setattr__(self, attr: str, value: Any) -> None:
        if attr in self.__dict__ or attr in (
            "open_documents",
            "users_documents",
        ):
            object.__setattr__(self, attr, value)
            return
        super().__setattr__(attr, value)
        if attr == "AutomationSecurity" and not self.security_sticks:
            self._values[attr] = 1

    def Quit(self, *args: Any) -> None:  # noqa: N802
        self.events.append("quit")
        if self.quits:
            self.host.alive = False


class FakeProcess:
    def __init__(self, host: FakeHost, pid: int) -> None:
        self.host, self.pid = host, pid

    def wait(self, seconds: float) -> bool:
        return not self.host.alive

    def terminate(self) -> None:
        self.host.events.append("terminate")
        self.host.alive = False

    def close(self) -> None:
        self.host.events.append("process.close")


class FakeJob:
    def __init__(self, host: FakeHost) -> None:
        self.host = host

    def assign(self, process: Any) -> None:
        self.host.events.append(f"job.assign:{process.pid}")

    def release(self) -> None:
        self.host.events.append("job.release")

    def close(self) -> None:
        self.host.events.append("job.close")


class FakeMutex:
    def __init__(self, host: FakeHost) -> None:
        self.host = host

    def acquire(self, seconds: float) -> bool:
        self.host.waits -= 1
        self.host.events.append("mutex.wait")
        return self.host.waits < 0

    def close(self) -> None:
        self.host.events.append("mutex.close")


class FakeHost:
    def __init__(self, kind: Engine, **behaviour: Any) -> None:
        self.events: list[str] = []
        self.kind = kind
        self.alive = True
        self.waits = behaviour.pop("waits", 0)
        self.running_before = behaviour.pop("running_before", set())
        self.create_fails = behaviour.pop("create_fails", False)
        self.pid = behaviour.pop("pid", 77)
        self.app = FakeApp(kind, self.events, **behaviour)
        object.__setattr__(self.app, "host", self)
        self.created = False
        self.missing = object()  # COM's "argument not given"

    def later(self, work: Any, name: str) -> None:
        self.events.append(f"later:{name}")  # the tests run it at once, in order
        work()

    def create(self, prog_id: str) -> Any:
        self.events.append(f"create:{prog_id}")
        if self.create_fails:
            raise OSError("class not registered")
        self.created = True
        return self.app

    def process_ids(self, image: str) -> set[int]:
        return set(self.running_before) | ({self.pid} if self.created and self.alive else set())

    def window_pid(self, class_name: str, title: str) -> int:
        assert class_name == "OpusApp"
        assert title.startswith("Morphwheel-")
        return self.pid

    def hwnd_pid(self, hwnd: int) -> int:
        assert hwnd == 4242
        return self.pid

    def open_process(self, pid: int) -> FakeProcess:
        return FakeProcess(self, pid)

    def new_job(self) -> FakeJob:
        return FakeJob(self)

    def mutex(self, name: str) -> FakeMutex:
        assert name == session.POWERPOINT_MUTEX
        return FakeMutex(self)


def run(host: FakeHost, tmp_path: Path, progress: list[float] | None = None) -> Path:
    pdf = tmp_path / "out.pdf"
    export_pdf(
        host.kind,
        tmp_path / "copy",
        pdf,
        (progress if progress is not None else []).append,
        host,  # type: ignore[arg-type]
    )
    return pdf


@pytest.fixture(autouse=True)
def _quick(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(session, "QUIT_WAIT_S", 0)
    monkeypatch.setattr(session, "END_WAIT_S", 0)


@pytest.mark.parametrize("kind", list(Engine))
def test_macros_are_off_before_anything_opens_and_office_ends(kind: Engine, tmp_path: Path) -> None:
    host = FakeHost(kind)
    assert run(host, tmp_path).read_bytes() == b"%PDF"
    events = host.events
    assert events.index(f"app.AutomationSecurity={FORCE_DISABLE}") < next(
        i for i, e in enumerate(events) if e.startswith("open:")
    )
    assert events.index("job.assign:77") < events.index(f"app.AutomationSecurity={FORCE_DISABLE}")
    ending = [e for e in events if e != "mutex.close" and not e.startswith("later:")]
    assert ending[-3:] == ["quit", "job.close", "process.close"]
    # Excel's wait for its exit runs off the worker's thread; the others' don't
    assert any(e.startswith("later:") for e in events) == (kind is Engine.EXCEL)
    assert "terminate" not in events
    assert "job.release" not in events


def test_a_macro_switch_that_does_not_read_back_refuses_and_ends_office(tmp_path: Path) -> None:
    host = FakeHost(Engine.WORD, security_sticks=False)
    with pytest.raises(ApplicationUnavailableError, match="macros"):
        run(host, tmp_path)
    assert not any(e.startswith("open:") for e in host.events)
    assert "quit" in host.events
    assert not host.alive


def test_words_link_options_are_switched_off_and_set_back_before_it_quits(tmp_path: Path) -> None:
    options = {"UpdateLinksAtOpen": True, "UpdateFieldsAtPrint": False, "UpdateLinksAtPrint": True}
    host = FakeHost(Engine.WORD, options=options)
    run(host, tmp_path)
    e = host.events
    opened = next(i for i, x in enumerate(e) if x.startswith("open:"))
    assert e.index("options.UpdateLinksAtOpen=False") < opened
    assert e.index("options.UpdateLinksAtPrint=False") < opened
    assert "options.UpdateFieldsAtPrint=False" not in e  # already off: never written
    assert opened < e.index("options.UpdateLinksAtOpen=True") < e.index("quit")
    assert e.index("options.UpdateLinksAtPrint=True") < e.index("quit")
    assert e.index("template.Saved=True") < e.index("quit")  # Normal.dotm is never written


def test_options_that_are_off_are_never_written(tmp_path: Path) -> None:
    host = FakeHost(Engine.WORD, options=dict.fromkeys(session.WORD_OPTIONS, False))
    run(host, tmp_path)
    assert not any(e.startswith("options.") for e in host.events)


def test_excel_calculates_by_hand_before_the_file_opens(tmp_path: Path) -> None:
    host = FakeHost(Engine.EXCEL)
    run(host, tmp_path)
    e = host.events
    manual = e.index(f"app.Calculation={EXCEL_CALCULATION_MANUAL}")
    assert e.index("add") < manual < next(i for i, x in enumerate(e) if x.startswith("open:"))
    assert e.count("close") == 2  # the file and the blank workbook


def test_a_document_of_the_users_in_our_instance_is_handed_back(tmp_path: Path) -> None:
    """Word and PowerPoint put a file the user opens into our instance (S19 spike)."""
    host = FakeHost(Engine.WORD, users_documents=1, options={"UpdateLinksAtOpen": True})
    run(host, tmp_path)
    e = host.events
    assert "quit" not in e
    assert "terminate" not in e
    assert "job.close" not in e
    assert "job.release" in e
    assert f"app.AutomationSecurity={BY_UI}" in e
    assert "app.DisplayAlerts=-1" in e
    assert e.index("options.UpdateLinksAtOpen=True") < e.index("job.release")
    assert host.alive


def test_word_made_visible_is_a_users_document_too(tmp_path: Path) -> None:
    host = FakeHost(Engine.WORD)

    def becomes_visible(fraction: float) -> None:
        if fraction == 0.9:
            host.app._values["Visible"] = True

    export_pdf(Engine.WORD, tmp_path / "c", tmp_path / "o.pdf", becomes_visible, host)  # type: ignore[arg-type]
    assert "job.release" in host.events
    assert "quit" not in host.events


def test_an_office_that_does_not_quit_is_ended(tmp_path: Path) -> None:
    host = FakeHost(Engine.EXCEL, quits=False)
    run(host, tmp_path)
    assert host.events[-5:] == [
        "quit", "later:Excel.Application exit", "terminate", "job.close", "process.close"
    ]  # fmt: skip


def test_excel_is_waited_for_here_when_no_thread_can_be_had(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    host = FakeHost(Engine.EXCEL, quits=False)

    def no_thread(work: Any, name: str) -> None:
        raise RuntimeError("can't start new thread")

    monkeypatch.setattr(host, "later", no_thread)
    run(host, tmp_path)
    assert host.events[-4:] == ["quit", "terminate", "job.close", "process.close"]


def test_powerpoint_already_running_is_left_alone(tmp_path: Path) -> None:
    host = FakeHost(Engine.POWERPOINT, running_before={9})
    with pytest.raises(ApplicationInUseError):
        run(host, tmp_path)
    assert not any(e.startswith("create:") for e in host.events)
    assert host.events[-1] == "mutex.close"


def test_powerpoint_waits_its_turn_with_rising_progress(tmp_path: Path) -> None:
    host = FakeHost(Engine.POWERPOINT, waits=3)
    progress: list[float] = []
    run(host, tmp_path, progress)
    assert host.events.count("mutex.wait") == 4
    waiting = progress[:3]
    assert waiting == sorted(waiting)
    assert len(set(waiting)) == 3  # each value higher: the worker's throttle passes it on
    assert max(waiting) < 0.1
    assert "savecopy:32" in host.events
    # The mutex is let go only after our PowerPoint has gone.
    assert host.events.index("process.close") < host.events.index("mutex.close")


def test_powerpoint_is_found_by_the_process_that_appeared(tmp_path: Path) -> None:
    host = FakeHost(Engine.POWERPOINT, pid=1234)
    run(host, tmp_path)
    assert "job.assign:1234" in host.events


@pytest.mark.parametrize(
    ("message", "error"),
    [
        ("The password is incorrect. Word cannot open the document.", PasswordProtectedError),
        ("Reenter the &password required to open files", PasswordProtectedError),
        ("Word found unreadable content", UnreadableInputError),
    ],
)
def test_open_failures(message: str, error: type[Exception], tmp_path: Path) -> None:
    host = FakeHost(Engine.WORD, open_error=message)
    with pytest.raises(error):
        run(host, tmp_path)
    assert "quit" in host.events


def test_an_export_failure_is_a_conversion_error_and_office_still_ends(tmp_path: Path) -> None:
    host = FakeHost(Engine.WORD, export_fails=True)
    with pytest.raises(ConversionError, match="as PDF"):
        run(host, tmp_path)
    assert "close" in host.events
    assert "quit" in host.events


def test_office_that_does_not_start_is_unavailable(tmp_path: Path) -> None:
    host = FakeHost(Engine.WORD, create_fails=True)
    with pytest.raises(ApplicationUnavailableError, match="didn't start"):
        run(host, tmp_path)


def test_a_build_without_comtypes_is_not_office_missing(tmp_path: Path) -> None:
    """The worker check tells "no Office here" from "this build is broken" (S19)."""
    host = FakeHost(Engine.WORD)

    def no_comtypes(prog_id: str) -> Any:
        raise ImportError("No module named 'comtypes'")

    host.create = no_comtypes  # type: ignore[method-assign]
    with pytest.raises(ConversionError, match="comtypes") as caught:
        run(host, tmp_path)
    assert not isinstance(caught.value, ApplicationUnavailableError)


def test_an_instance_whose_process_is_not_found_is_quit_and_refused(tmp_path: Path) -> None:
    host = FakeHost(Engine.WORD, pid=0)
    with pytest.raises(ApplicationUnavailableError, match="process"):
        run(host, tmp_path)
    assert "quit" in host.events
    assert not any(e.startswith("open:") for e in host.events)


def test_the_password_is_made_up_and_the_copy_is_read_only(tmp_path: Path) -> None:
    for kind in Engine:
        host = FakeHost(kind)
        calls: list[tuple[Any, ...]] = []
        collection = host.app._values[session.APPS[kind].documents]
        original = collection.Open

        def spy(*args: Any, _original: Any = original, _calls: Any = calls) -> Any:
            _calls.append(args)
            return _original(*args)

        collection.Open = spy
        run(host, tmp_path)
        (args,) = calls
        if kind is Engine.WORD:
            assert args[2] is True  # ReadOnly
            assert args[3] is False  # AddToRecentFiles
            assert args[4] == session.FAKE_PASSWORD
            assert args[7:11] == (host.missing,) * 4  # Word's own defaults
            assert args[11] is False  # Visible: no Reading Locations entry
        elif kind is Engine.EXCEL:
            assert args[1] == 0  # UpdateLinks: never
            assert args[2] is True  # ReadOnly
            assert args[4] == session.FAKE_PASSWORD
            assert args[12] is False  # AddToMru
        else:
            assert args[0].endswith(f"::{session.FAKE_PASSWORD}::")
            assert args[1] is True  # ReadOnly
            assert args[3] is False  # WithWindow


def test_a_document_of_ours_that_wont_close_is_no_sign_of_the_users(tmp_path: Path) -> None:
    """A failed Close left Count at 1, and Word was handed back, hidden, for good."""
    host = FakeHost(Engine.WORD, close_fails=True)
    run(host, tmp_path)
    assert "job.release" not in host.events
    assert "quit" in host.events
    assert not host.alive


def test_excel_is_never_handed_back(tmp_path: Path) -> None:
    """Excel opens the user's files in an instance of its own; a workbook in ours is ours."""
    host = FakeHost(Engine.EXCEL, users_documents=1)
    run(host, tmp_path)
    assert "job.release" not in host.events
    assert "quit" in host.events


def test_a_powerpoint_the_user_started_meanwhile_is_left_alone(tmp_path: Path) -> None:
    """COM hands over the user's PowerPoint if it started between the check and the request."""
    host = FakeHost(Engine.POWERPOINT, users_documents=1)
    with pytest.raises(ApplicationInUseError, match="meanwhile"):
        run(host, tmp_path)
    touched = [e for e in host.events if e.startswith(("app.", "job.", "open:", "quit"))]
    assert touched == []  # no setting written, not tied to the worker, not quit
    assert host.alive
    assert host.events[-1] == "mutex.close"


def test_a_long_export_keeps_reporting_progress(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(session, "HEARTBEAT_S", 0.01)
    monkeypatch.setattr(session, "HEARTBEAT_MAX_S", 0.05)
    host = FakeHost(Engine.WORD, export_seconds=0.3)
    progress: list[float] = []
    run(host, tmp_path, progress)
    beats = [f for f in progress if 0.3 < f < 0.9]
    assert 3 <= len(beats) <= 5  # every beat until the cap, then silence: a hang still times out
    assert beats == sorted(beats)
    assert len(set(beats)) == len(beats)
    assert progress[-1] == 0.9  # reported after the side thread has stopped


def test_a_mutex_that_cant_be_waited_for_is_unavailable(tmp_path: Path) -> None:
    host = FakeHost(Engine.POWERPOINT)

    def broken(seconds: float) -> bool:
        raise OSError(6, "WaitForSingleObject(mutex) failed (error 6)")

    mutex = FakeMutex(host)
    mutex.acquire = broken  # type: ignore[method-assign]
    host.mutex = lambda name: mutex  # type: ignore[method-assign]
    with pytest.raises(ApplicationUnavailableError, match="turn"):
        run(host, tmp_path)
    assert not any(e.startswith("create:") for e in host.events)
