"""The Win32 calls the Office converter needs, in the worker (R2 keeps ``platform`` out of it).

- :class:`Job`: Office's process tied to the worker's life (spike rule 2). A job with
  *kill on close* holds Office; when the worker dies for any reason its handles close and
  Windows ends Office within a second. :meth:`Job.release` clears that limit first, so a job
  closed on purpose leaves the process running: the way an instance is handed back to the user
  when their own document opened inside it (S19 spike: their window survives).
- :class:`Process`: a handle opened once, as soon as the process id is known, and held for the
  whole task, so the id can't be reused by another process under it. Waiting and ending go
  through the handle, never through the id again.
- :func:`process_ids` lists the running processes of one executable (a Toolhelp snapshot; no
  ``tasklist`` child process).
- :class:`NamedMutex`: one PowerPoint task at a time across the workers (PowerPoint is one
  process for everybody). An abandoned mutex (its owner was killed) counts as acquired.
"""

from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes as wt
from types import TracebackType

if sys.platform != "win32":  # pragma: no cover - the worker runs on Windows only
    raise ImportError("the Office converter needs Windows")

_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_u32 = ctypes.WinDLL("user32", use_last_error=True)

_SYNCHRONIZE = 0x00100000
_PROCESS_TERMINATE = 0x0001
_PROCESS_SET_QUOTA = 0x0100
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_KILL_ON_JOB_CLOSE = 0x2000
_EXTENDED_LIMIT_INFORMATION = 9
_WAIT_OBJECT_0 = 0x0
_WAIT_ABANDONED = 0x80
_WAIT_TIMEOUT = 0x102
_WAIT_FAILED = 0xFFFFFFFF
_TH32CS_SNAPPROCESS = 0x2
_INVALID_HANDLE = wt.HANDLE(-1).value
_STILL_ACTIVE = 259


class _BasicLimits(ctypes.Structure):
    _fields_ = (
        ("PerProcessUserTimeLimit", ctypes.c_int64),
        ("PerJobUserTimeLimit", ctypes.c_int64),
        ("LimitFlags", wt.DWORD),
        ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t),
        ("ActiveProcessLimit", wt.DWORD),
        ("Affinity", ctypes.c_size_t),
        ("PriorityClass", wt.DWORD),
        ("SchedulingClass", wt.DWORD),
    )


class _ExtendedLimits(ctypes.Structure):
    _fields_ = (
        ("BasicLimitInformation", _BasicLimits),
        ("IoInfo", ctypes.c_uint64 * 6),
        ("ProcessMemoryLimit", ctypes.c_size_t),
        ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t),
        ("PeakJobMemoryUsed", ctypes.c_size_t),
    )


class _ProcessEntry(ctypes.Structure):
    _fields_ = (
        ("dwSize", wt.DWORD),
        ("cntUsage", wt.DWORD),
        ("th32ProcessID", wt.DWORD),
        ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", wt.DWORD),
        ("cntThreads", wt.DWORD),
        ("th32ParentProcessID", wt.DWORD),
        ("pcPriClassBase", ctypes.c_long),
        ("dwFlags", wt.DWORD),
        ("szExeFile", wt.WCHAR * 260),
    )


def _sig(fn: object, restype: object, *argtypes: object) -> None:
    fn.restype = restype  # type: ignore[attr-defined]
    fn.argtypes = argtypes  # type: ignore[attr-defined]


_sig(_k32.CreateJobObjectW, wt.HANDLE, ctypes.c_void_p, wt.LPCWSTR)
_sig(_k32.SetInformationJobObject, wt.BOOL, wt.HANDLE, ctypes.c_int, ctypes.c_void_p, wt.DWORD)
_sig(_k32.AssignProcessToJobObject, wt.BOOL, wt.HANDLE, wt.HANDLE)
_sig(_k32.OpenProcess, wt.HANDLE, wt.DWORD, wt.BOOL, wt.DWORD)
_sig(_k32.TerminateProcess, wt.BOOL, wt.HANDLE, wt.UINT)
_sig(_k32.GetExitCodeProcess, wt.BOOL, wt.HANDLE, ctypes.POINTER(wt.DWORD))
_sig(_k32.WaitForSingleObject, wt.DWORD, wt.HANDLE, wt.DWORD)
_sig(_k32.CloseHandle, wt.BOOL, wt.HANDLE)
_sig(_k32.CreateMutexW, wt.HANDLE, ctypes.c_void_p, wt.BOOL, wt.LPCWSTR)
_sig(_k32.ReleaseMutex, wt.BOOL, wt.HANDLE)
_sig(_k32.CreateToolhelp32Snapshot, wt.HANDLE, wt.DWORD, wt.DWORD)
_sig(_k32.Process32FirstW, wt.BOOL, wt.HANDLE, ctypes.POINTER(_ProcessEntry))
_sig(_k32.Process32NextW, wt.BOOL, wt.HANDLE, ctypes.POINTER(_ProcessEntry))
_sig(_u32.FindWindowW, wt.HWND, wt.LPCWSTR, wt.LPCWSTR)
_sig(_u32.GetWindowThreadProcessId, wt.DWORD, wt.HWND, ctypes.POINTER(wt.DWORD))


class Win32Error(OSError):
    def __init__(self, what: str) -> None:
        code = ctypes.get_last_error()
        super().__init__(code, f"{what} failed (error {code})")


class Process:
    """A handle on one process, held until :meth:`close`."""

    def __init__(self, pid: int) -> None:
        access = (
            _SYNCHRONIZE
            | _PROCESS_TERMINATE
            | _PROCESS_SET_QUOTA
            | _PROCESS_QUERY_LIMITED_INFORMATION
        )
        handle = _k32.OpenProcess(access, False, pid)
        if not handle:
            raise Win32Error(f"OpenProcess({pid})")
        self.pid = pid
        self.handle: int | None = handle

    def alive(self) -> bool:
        if self.handle is None:
            return False
        code = wt.DWORD(0)
        if not _k32.GetExitCodeProcess(self.handle, ctypes.byref(code)):
            return False
        return code.value == _STILL_ACTIVE

    def wait(self, seconds: float) -> bool:
        """True once the process has ended (now or within ``seconds``)."""
        if self.handle is None:
            return True
        result = _k32.WaitForSingleObject(self.handle, max(0, int(seconds * 1000)))
        return bool(result == _WAIT_OBJECT_0)

    def terminate(self) -> None:
        if self.handle is not None and self.alive():
            _k32.TerminateProcess(self.handle, 1)

    def close(self) -> None:
        if self.handle is not None:
            _k32.CloseHandle(self.handle)
            self.handle = None


class Job:
    """A job that ends its process when the job's last handle closes, unless released first."""

    def __init__(self) -> None:
        handle = _k32.CreateJobObjectW(None, None)
        if not handle:
            raise Win32Error("CreateJobObject")
        self.handle: int | None = handle
        try:
            self._limit(_KILL_ON_JOB_CLOSE)
        except Win32Error:
            self.close()
            raise

    def _limit(self, flags: int) -> None:
        info = _ExtendedLimits()
        info.BasicLimitInformation.LimitFlags = flags
        if not _k32.SetInformationJobObject(
            self.handle, _EXTENDED_LIMIT_INFORMATION, ctypes.byref(info), ctypes.sizeof(info)
        ):
            raise Win32Error("SetInformationJobObject")

    def assign(self, process: Process) -> None:
        if not _k32.AssignProcessToJobObject(self.handle, process.handle):
            raise Win32Error("AssignProcessToJobObject")

    def release(self) -> None:
        """Let the process outlive this job, then close it."""
        if self.handle is not None:
            self._limit(0)
            self.close()

    def close(self) -> None:
        """Close the job: with the limit still set, its process ends with it."""
        if self.handle is not None:
            _k32.CloseHandle(self.handle)
            self.handle = None


class NamedMutex:
    """A mutex shared by the worker processes of this user session."""

    def __init__(self, name: str) -> None:
        handle = _k32.CreateMutexW(None, False, name)
        if not handle:
            raise Win32Error(f"CreateMutex({name})")
        self.handle: int | None = handle
        self.owned = False

    def acquire(self, seconds: float) -> bool:
        result = _k32.WaitForSingleObject(self.handle, max(0, int(seconds * 1000)))
        if result == _WAIT_FAILED:  # never "not yet": the caller would wait without waiting
            raise Win32Error("WaitForSingleObject(mutex)")
        self.owned = result in (_WAIT_OBJECT_0, _WAIT_ABANDONED)
        return self.owned

    def close(self) -> None:
        if self.handle is None:
            return
        if self.owned:
            _k32.ReleaseMutex(self.handle)
            self.owned = False
        _k32.CloseHandle(self.handle)
        self.handle = None

    def __enter__(self) -> NamedMutex:
        return self

    def __exit__(
        self, kind: type[BaseException] | None, e: BaseException | None, tb: TracebackType | None
    ) -> None:
        self.close()


def process_ids(image: str) -> set[int]:
    """The ids of the running processes whose executable is named ``image`` (any case)."""
    snapshot = _k32.CreateToolhelp32Snapshot(_TH32CS_SNAPPROCESS, 0)
    if not snapshot or snapshot == _INVALID_HANDLE:
        raise Win32Error("CreateToolhelp32Snapshot")
    found: set[int] = set()
    try:
        entry = _ProcessEntry()
        entry.dwSize = ctypes.sizeof(entry)
        more = _k32.Process32FirstW(snapshot, ctypes.byref(entry))
        while more:
            if entry.szExeFile.lower() == image.lower():
                found.add(int(entry.th32ProcessID))
            more = _k32.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        _k32.CloseHandle(snapshot)
    return found


def pid_of_window(window: int) -> int:
    pid = wt.DWORD(0)
    _u32.GetWindowThreadProcessId(window, ctypes.byref(pid))
    return int(pid.value)


def find_window(class_name: str, title: str) -> int:
    return int(_u32.FindWindowW(class_name, title) or 0)
