"""A memory ceiling for one worker process (RD-70).

A file built to exhaust memory (a 1 MB PDF whose page unpacks to gigabytes) must end as a failed
conversion, not as a PC pushed into swapping. The converter can't stop it, so Windows does: the
worker is put in a job object whose one limit is the memory a process in it may commit. Past the
limit an allocation fails, and the worker reports it or dies; the pool handles both.

The job has no other limit and doesn't end the worker when its handle is closed, so the handle is
closed right away: the limit stays for as long as the process lives.

Never fatal: a worker that can't be given the ceiling runs without it, and the log says so.
"""

from __future__ import annotations

import ctypes
import logging
import sys
from ctypes import wintypes

log = logging.getLogger(__name__)

# Bytes a worker may commit. 2 GB stopped a 61-megapixel photo on its way to AVIF; at 4 GB
# photos up to 108 megapixels convert to every format (measured, RD-70).
DEFAULT_MEMORY_LIMIT = 4 * 1024**3

_PROCESS_SET_QUOTA = 0x0100
_PROCESS_TERMINATE = 0x0001
_JOB_OBJECT_LIMIT_PROCESS_MEMORY = 0x0100
_EXTENDED_LIMIT_INFORMATION = 9


class _BasicLimits(ctypes.Structure):
    _fields_ = (
        ("PerProcessUserTimeLimit", ctypes.c_int64),
        ("PerJobUserTimeLimit", ctypes.c_int64),
        ("LimitFlags", wintypes.DWORD),
        ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t),
        ("ActiveProcessLimit", wintypes.DWORD),
        ("Affinity", ctypes.c_size_t),
        ("PriorityClass", wintypes.DWORD),
        ("SchedulingClass", wintypes.DWORD),
    )


class _IoCounters(ctypes.Structure):
    _fields_ = tuple((name, ctypes.c_uint64) for name in ("a", "b", "c", "d", "e", "f"))


class _ExtendedLimits(ctypes.Structure):
    _fields_ = (
        ("BasicLimitInformation", _BasicLimits),
        ("IoInfo", _IoCounters),
        ("ProcessMemoryLimit", ctypes.c_size_t),
        ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t),
        ("PeakJobMemoryUsed", ctypes.c_size_t),
    )


def limit_memory(pid: int, limit_bytes: int) -> bool:
    """Give the process ``pid`` a ceiling of ``limit_bytes`` of committed memory. True if set."""
    if sys.platform != "win32" or limit_bytes <= 0:
        return False
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    kernel32.CreateJobObjectW.argtypes = (ctypes.c_void_p, wintypes.LPCWSTR)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel32.SetInformationJobObject.restype = wintypes.BOOL
    kernel32.SetInformationJobObject.argtypes = (
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
    )
    kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
    kernel32.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
    kernel32.CloseHandle.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)

    job = kernel32.CreateJobObjectW(None, None)
    if not job:
        log.warning("no memory ceiling for worker %d: job (error %d)", pid, ctypes.get_last_error())
        return False
    process = None
    try:
        info = _ExtendedLimits()
        info.BasicLimitInformation.LimitFlags = _JOB_OBJECT_LIMIT_PROCESS_MEMORY
        info.ProcessMemoryLimit = limit_bytes
        if not kernel32.SetInformationJobObject(
            job, _EXTENDED_LIMIT_INFORMATION, ctypes.byref(info), ctypes.sizeof(info)
        ):
            log.warning(
                "no memory ceiling for worker %d: limit (error %d)", pid, ctypes.get_last_error()
            )
            return False
        process = kernel32.OpenProcess(_PROCESS_SET_QUOTA | _PROCESS_TERMINATE, False, pid)
        if not process or not kernel32.AssignProcessToJobObject(job, process):
            log.warning(
                "no memory ceiling for worker %d: assign (error %d)", pid, ctypes.get_last_error()
            )
            return False
        return True
    finally:
        if process:
            kernel32.CloseHandle(process)
        kernel32.CloseHandle(job)
