"""``builtin.office._win32`` against real processes (no Office): the job that ends Office with
the worker, the release that hands a process back, the process list, the shared mutex."""

from __future__ import annotations

import os
import subprocess
import sys
import uuid
from pathlib import Path

import pytest

from morphwheel.builtin.office._win32 import Job, NamedMutex, Process, process_ids

pytestmark = pytest.mark.integration

PY = Path(sys.executable).name
SLEEPER = [sys.executable, "-c", "import time; time.sleep(60)"]


def holder(code: str) -> subprocess.Popen[str]:
    """A child that runs ``code`` with a sleeper's id in ``SLEEPER_PID``, says "ready", then
    waits for its stdin to close (that is how the test ends it)."""
    script = (
        "import os, sys\n"
        "from morphwheel.builtin.office._win32 import Job, NamedMutex, Process\n"
        f"{code}\n"
        "print('ready', flush=True)\n"
        "sys.stdin.read()\n"
    )
    return subprocess.Popen(
        [sys.executable, "-c", script],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
        env=os.environ,
    )


def ready(child: subprocess.Popen[str]) -> bool:
    assert child.stdout is not None
    return child.stdout.readline().strip() == "ready"


@pytest.fixture
def sleeper() -> subprocess.Popen[bytes]:
    p = subprocess.Popen(SLEEPER)
    yield p
    p.kill()
    p.wait()


def test_a_killed_owner_takes_the_process_with_it(sleeper: subprocess.Popen[bytes]) -> None:
    """Spike rule 2: the worker dies, the job's handle closes, Office ends."""
    owner = holder(f"j = Job(); j.assign(Process({sleeper.pid}))")
    assert ready(owner)
    owner.kill()  # no clean-up runs: this is a timeout's terminate
    owner.wait()
    assert sleeper.wait(timeout=10) is not None


def test_a_released_job_leaves_the_process_running(sleeper: subprocess.Popen[bytes]) -> None:
    """The hand-back: the user's document opened in our instance, so it must outlive us."""
    owner = holder(f"j = Job(); j.assign(Process({sleeper.pid})); j.release()")
    assert ready(owner)
    owner.kill()
    owner.wait()
    with pytest.raises(subprocess.TimeoutExpired):
        sleeper.wait(timeout=2)


def test_closing_the_job_on_purpose_ends_the_process(sleeper: subprocess.Popen[bytes]) -> None:
    job = Job()
    job.assign(Process(sleeper.pid))
    job.close()
    assert sleeper.wait(timeout=10) is not None


def test_a_process_handle_waits_and_ends(sleeper: subprocess.Popen[bytes]) -> None:
    process = Process(sleeper.pid)
    try:
        assert process.alive()
        assert not process.wait(0.1)
        process.terminate()
        assert process.wait(10)
        assert not process.alive()
        process.terminate()  # an ended process: nothing to do, no error
    finally:
        process.close()
    assert process.wait(0)  # a closed handle reads as ended


def test_opening_a_process_that_isnt_there_fails() -> None:
    with pytest.raises(OSError, match="OpenProcess"):
        Process(0xFFFFFFF0)


def test_the_process_list_finds_this_interpreter(sleeper: subprocess.Popen[bytes]) -> None:
    found = process_ids(PY.upper())  # any case
    assert {os.getpid(), sleeper.pid} <= found
    assert process_ids("morphwheel-no-such-program.exe") == set()


def test_the_mutex_is_one_holder_at_a_time_and_survives_its_holder() -> None:
    name = f"Local\\Morphwheel-test-{uuid.uuid4().hex}"
    other = holder(f"m = NamedMutex({name!r}); assert m.acquire(5)")
    assert ready(other)
    with NamedMutex(name) as mine:
        assert not mine.acquire(0.2)  # held by the other process
        other.kill()  # dies holding it: abandoned
        other.wait()
        assert mine.acquire(5)
        assert mine.owned
    again = NamedMutex(name)
    try:
        assert again.acquire(0)  # released by the with block
    finally:
        again.close()
