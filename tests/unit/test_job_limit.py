"""``engine.job_limit``: the memory ceiling of a process (RD-70), on real processes.

A child Python is given a ceiling and then asks for more than it: the allocation is refused,
and the child lives to say so. The same child without a ceiling gets its memory (the control).
"""

from __future__ import annotations

import subprocess
import sys

import pytest

from morphwheel.engine.job_limit import DEFAULT_MEMORY_LIMIT, limit_memory

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="job objects are Windows")

MB = 1024 * 1024
CHILD = """
import sys
sys.stdin.readline()
try:
    block = bytearray(400 * 1024 * 1024)
    block[0] = 1
    print("got it", flush=True)
except MemoryError:
    print("refused", flush=True)
sys.stdin.readline()
"""


def child() -> subprocess.Popen[str]:
    return subprocess.Popen(
        [sys.executable, "-I", "-c", CHILD],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )


def answer(process: subprocess.Popen[str]) -> str:
    assert process.stdin is not None
    assert process.stdout is not None
    try:
        process.stdin.write("go\n")
        process.stdin.flush()
        said = process.stdout.readline().strip()
        process.stdin.write("bye\n")
        process.stdin.flush()
        assert process.wait(timeout=30) == 0  # refused, not killed
        return said
    finally:
        process.kill()
        process.wait()
        process.stdin.close()
        process.stdout.close()


def test_the_default_is_four_gigabytes() -> None:
    """RD-70: 2 GB stopped a 61-megapixel photo to AVIF, which 0.3.0 converts."""
    assert DEFAULT_MEMORY_LIMIT == 4 * 1024**3


def test_a_process_under_the_ceiling_is_refused_the_memory_and_lives() -> None:
    process = child()
    assert limit_memory(process.pid, 150 * MB) is True
    assert answer(process) == "refused"


def test_without_the_ceiling_the_same_process_gets_it() -> None:
    assert answer(child()) == "got it"


def test_a_ceiling_that_cannot_be_set_is_never_fatal(caplog: pytest.LogCaptureFixture) -> None:
    process = child()
    try:
        assert limit_memory(process.pid, 0) is False  # no limit asked for
        assert limit_memory(process.pid, -5) is False
    finally:
        assert answer(process) == "got it"
    with caplog.at_level("WARNING", logger="morphwheel.engine.job_limit"):
        assert limit_memory(process.pid, 150 * MB) is False  # the process is gone
    assert "no memory ceiling for worker" in caplog.text
