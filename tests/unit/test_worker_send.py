"""The worker writes one message at a time to its pipe (RD-72: a converter's thread may log)."""

from __future__ import annotations

import logging
import threading
import time
from pathlib import Path

from morphwheel.engine.worker_main import Preview, Shutdown, worker_loop


class Pipe:
    """A child end that fails if two sends ever overlap."""

    def __init__(self, rounds: int) -> None:
        self.rounds = rounds
        self.sent = 0
        self.overlaps = 0
        self._busy = threading.Lock()
        self.side: threading.Thread | None = None

    def send(self, message: object) -> None:
        if not self._busy.acquire(blocking=False):
            self.overlaps += 1
            return
        try:
            time.sleep(0.0005)  # a write takes a while: room for another thread to collide
            self.sent += 1
        finally:
            self._busy.release()

    def recv(self) -> object:
        if self.side is None:  # a converter's own thread, logging while the loop works

            def chatter() -> None:
                for i in range(200):
                    # outside "morphwheel", which the GUI's log setup (run by other tests)
                    # stops at its own handlers; a worker process never runs that setup
                    logging.getLogger("worker_send_test.side").info("side %d", i)

            self.side = threading.Thread(target=chatter)
            self.side.start()
        if self.rounds:
            self.rounds -= 1
            # answered on the loop's thread with a plain send, not through logging
            return Preview(self.rounds, "no.such.plugin", Path("a.pdf"), 64)
        self.side.join()
        return Shutdown()


def test_sends_from_two_threads_never_overlap() -> None:
    root = logging.getLogger()
    handlers, level = root.handlers[:], root.level
    pipe = Pipe(rounds=200)
    try:
        worker_loop(pipe)
    finally:
        root.handlers[:] = handlers
        root.setLevel(level)
    assert pipe.sent >= 400  # Ready, 200 previews, 200 side records
    assert pipe.overlaps == 0
