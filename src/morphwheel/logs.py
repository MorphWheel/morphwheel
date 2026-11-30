"""Logging for the GUI process: one rotating file per user, plus helpers for latency budgets.

Only the GUI process writes the log file. Worker processes must not attach file handlers, because
two processes rotating the same file collide on Windows. They forward their records to the GUI
instead (sprint S3).
"""

from __future__ import annotations

import logging
import sys
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from logging.handlers import RotatingFileHandler
from pathlib import Path
from types import TracebackType

LOGGER_NAME = "morphwheel"
LOG_FILE_NAME = "morphwheel.log"
MAX_BYTES = 1_000_000
BACKUP_COUNT = 4  # 5 files x 1 MB in total (phase-4 §5)

_FORMAT = "%(asctime)s.%(msecs)03d %(levelname)-7s %(processName)s %(name)s: %(message)s"
_DATE_FORMAT = "%Y-%m-%d %H:%M:%S"
_HANDLER_MARK = "_morphwheel_handler"


def setup_logging(log_dir: Path, *, level: int = logging.INFO, console: bool = False) -> Path:
    """Attach Morphwheel's handlers to the ``morphwheel`` logger and return the log file path.

    Calling it again replaces the handlers it added before, so tests and restarts stay idempotent.
    """
    log_dir.mkdir(parents=True, exist_ok=True)
    log_file = log_dir / LOG_FILE_NAME

    logger = logging.getLogger(LOGGER_NAME)
    for handler in [h for h in logger.handlers if getattr(h, _HANDLER_MARK, False)]:
        logger.removeHandler(handler)
        handler.close()

    formatter = logging.Formatter(_FORMAT, _DATE_FORMAT)
    handlers: list[logging.Handler] = [
        RotatingFileHandler(
            log_file, maxBytes=MAX_BYTES, backupCount=BACKUP_COUNT, encoding="utf-8", delay=True
        )
    ]
    if console:
        handlers.append(logging.StreamHandler())
    for handler in handlers:
        handler.setFormatter(formatter)
        setattr(handler, _HANDLER_MARK, True)
        logger.addHandler(handler)

    logger.setLevel(level)
    logger.propagate = False
    return log_file


def install_crash_hooks() -> None:
    """Write every uncaught exception to the log (audit 2026-11-30).

    The installed app has no console, so a traceback from a Qt slot or a thread went nowhere.
    PySide routes an exception raised in a slot to ``sys.excepthook``; threads use
    ``threading.excepthook``. The earlier hooks still run, so a debug console keeps its output.
    Ctrl+C is left alone.
    """
    if getattr(sys.excepthook, _HANDLER_MARK, False):
        return  # already installed
    logger = logging.getLogger(LOGGER_NAME)
    earlier, earlier_thread = sys.excepthook, threading.excepthook

    def on_error(
        kind: type[BaseException], value: BaseException, trace: TracebackType | None
    ) -> None:
        if not issubclass(kind, KeyboardInterrupt):
            logger.critical("uncaught exception", exc_info=(kind, value, trace))
        earlier(kind, value, trace)

    def on_thread_error(args: threading.ExceptHookArgs) -> None:
        if args.exc_value is not None and not issubclass(args.exc_type, SystemExit):
            name = args.thread.name if args.thread is not None else "?"
            logger.critical(
                "uncaught exception in thread %s",
                name,
                exc_info=(args.exc_type, args.exc_value, args.exc_traceback),
            )
        earlier_thread(args)

    setattr(on_error, _HANDLER_MARK, True)
    sys.excepthook = on_error
    threading.excepthook = on_thread_error


def elapsed_ms(start_ns: int) -> float:
    """Milliseconds since ``start_ns``, a ``time.perf_counter_ns()`` reading."""
    return (time.perf_counter_ns() - start_ns) / 1_000_000


@contextmanager
def timed(logger: logging.Logger, label: str, budget_ms: float | None = None) -> Iterator[None]:
    """Log how long the block took, as a warning if it exceeded ``budget_ms``.

    Used for the latency budgets in phase-2 §4: a drop handler under 5 ms, the wheel shown within
    50 ms, and so on.
    """
    start = time.perf_counter_ns()
    try:
        yield
    finally:
        ms = elapsed_ms(start)
        if budget_ms is not None and ms > budget_ms:
            logger.warning("%s took %.2f ms (budget %.0f ms)", label, ms, budget_ms)
        else:
            logger.debug("%s took %.2f ms", label, ms)
