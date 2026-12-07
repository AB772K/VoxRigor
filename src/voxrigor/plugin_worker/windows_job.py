"""Native Windows Job Object resource controls for the future AppContainer worker.

This module deliberately does not launch plugins or claim to provide a
sandbox. The caller must create a worker process suspended, assign its
process handle to this job, verify the assignment, and only then resume it.
The separate AppContainer identity, filesystem ACL and handle-inheritance
boundary is not implemented yet.
"""

from __future__ import annotations

import ctypes
import os
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, cast

from voxrigor.plugin_worker.isolation import IsolationPolicy

_JOB_OBJECT_EXTENDED_LIMIT_INFORMATION = 9

_JOB_OBJECT_LIMIT_JOB_TIME = 0x00000004
_JOB_OBJECT_LIMIT_ACTIVE_PROCESS = 0x00000008
_JOB_OBJECT_LIMIT_JOB_MEMORY = 0x00000200
_JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000

_REQUIRED_LIMIT_FLAGS = (
    _JOB_OBJECT_LIMIT_JOB_TIME
    | _JOB_OBJECT_LIMIT_ACTIVE_PROCESS
    | _JOB_OBJECT_LIMIT_JOB_MEMORY
    | _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
)
_TICKS_PER_SECOND = 10_000_000


class WindowsJobObjectError(RuntimeError):
    """Raised when a Windows Job Object cannot enforce or verify its limits."""


class _IoCounters(ctypes.Structure):
    _fields_ = [
        ("ReadOperationCount", ctypes.c_ulonglong),
        ("WriteOperationCount", ctypes.c_ulonglong),
        ("OtherOperationCount", ctypes.c_ulonglong),
        ("ReadTransferCount", ctypes.c_ulonglong),
        ("WriteTransferCount", ctypes.c_ulonglong),
        ("OtherTransferCount", ctypes.c_ulonglong),
    ]


class _BasicLimitInformation(ctypes.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", ctypes.c_longlong),
        ("PerJobUserTimeLimit", ctypes.c_longlong),
        ("LimitFlags", ctypes.c_uint32),
        ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t),
        ("ActiveProcessLimit", ctypes.c_uint32),
        ("Affinity", ctypes.c_size_t),
        ("PriorityClass", ctypes.c_uint32),
        ("SchedulingClass", ctypes.c_uint32),
    ]


class _ExtendedLimitInformation(ctypes.Structure):
    _fields_ = [
        ("BasicLimitInformation", _BasicLimitInformation),
        ("IoInfo", _IoCounters),
        ("ProcessMemoryLimit", ctypes.c_size_t),
        ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t),
        ("PeakJobMemoryUsed", ctypes.c_size_t),
    ]


@dataclass(frozen=True, slots=True)
class WindowsJobLimits:
    """Resource limits read back from the kernel after Job Object configuration."""

    memory_bytes: int
    process_count: int
    cpu_time_seconds: int
    kill_on_close: bool


def _load_kernel32() -> Any:
    """Load and type the small Win32 API surface used by this module."""

    if os.name != "nt":
        raise WindowsJobObjectError("Windows Job Objects are available only on Windows")
    loader = cast(Callable[..., Any], getattr(ctypes, "WinDLL", None))
    if not callable(loader):
        raise WindowsJobObjectError("The Windows kernel32 API loader is unavailable")

    kernel32 = loader("kernel32", use_last_error=True)
    kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p]
    kernel32.CreateJobObjectW.restype = ctypes.c_void_p
    kernel32.SetInformationJobObject.argtypes = [
        ctypes.c_void_p,
        ctypes.c_int,
        ctypes.c_void_p,
        ctypes.c_uint32,
    ]
    kernel32.SetInformationJobObject.restype = ctypes.c_int
    kernel32.QueryInformationJobObject.argtypes = [
        ctypes.c_void_p,
        ctypes.c_int,
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.POINTER(ctypes.c_uint32),
    ]
    kernel32.QueryInformationJobObject.restype = ctypes.c_int
    kernel32.AssignProcessToJobObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    kernel32.AssignProcessToJobObject.restype = ctypes.c_int
    kernel32.IsProcessInJob.argtypes = [
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_int),
    ]
    kernel32.IsProcessInJob.restype = ctypes.c_int
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    kernel32.CloseHandle.restype = ctypes.c_int
    return kernel32


def _win32_error(operation: str) -> WindowsJobObjectError:
    get_last_error = cast(Callable[[], int], getattr(ctypes, "get_last_error", lambda: 0))
    return WindowsJobObjectError(f"{operation} failed (Win32 error {get_last_error()})")


class WindowsJobObject:
    """Apply and verify finite process-tree limits using a native Job Object.

    This is a resource-control primitive, not a complete isolation backend.
    It does not create an AppContainer token, restrict filesystem/registry
    access, remove inherited credentials, or limit open handles.
    """

    def __init__(self, policy: IsolationPolicy | None = None) -> None:
        if os.name != "nt":
            raise WindowsJobObjectError("Windows Job Objects are available only on Windows")
        selected = policy or IsolationPolicy()
        self._kernel32 = _load_kernel32()
        raw_handle = self._kernel32.CreateJobObjectW(None, None)
        if not raw_handle:
            raise _win32_error("CreateJobObjectW")
        self._handle: int | None = int(raw_handle)

        information = _ExtendedLimitInformation()
        basic = information.BasicLimitInformation
        basic.LimitFlags = _REQUIRED_LIMIT_FLAGS
        basic.PerJobUserTimeLimit = selected.cpu_time_seconds * _TICKS_PER_SECOND
        basic.ActiveProcessLimit = selected.process_count
        information.JobMemoryLimit = selected.memory_bytes

        try:
            if not self._kernel32.SetInformationJobObject(
                ctypes.c_void_p(self._handle),
                _JOB_OBJECT_EXTENDED_LIMIT_INFORMATION,
                ctypes.byref(information),
                ctypes.sizeof(information),
            ):
                raise _win32_error("SetInformationJobObject")
            self.verify_limits(
                memory_bytes=selected.memory_bytes,
                process_count=selected.process_count,
                cpu_time_seconds=selected.cpu_time_seconds,
            )
        except BaseException:
            self.close()
            raise

    @property
    def handle(self) -> int:
        """Return the host-owned Job Object handle for controlled host-side use."""

        if self._handle is None:
            raise WindowsJobObjectError("The Job Object has already been closed")
        return self._handle

    def assign_process_handle(self, process_handle: int) -> None:
        """Assign a process to the job; callers must assign before resuming it."""

        if process_handle <= 0:
            raise ValueError("process_handle must be a valid non-zero Windows handle")
        if not self._kernel32.AssignProcessToJobObject(
            ctypes.c_void_p(self.handle),
            ctypes.c_void_p(process_handle),
        ):
            raise _win32_error("AssignProcessToJobObject")
        if not self.is_process_assigned(process_handle):
            raise WindowsJobObjectError("The worker process was not retained in its Job Object")

    def is_process_assigned(self, process_handle: int) -> bool:
        """Ask the kernel whether the supplied process belongs to this exact job."""

        if process_handle <= 0:
            raise ValueError("process_handle must be a valid non-zero Windows handle")
        assigned = ctypes.c_int()
        if not self._kernel32.IsProcessInJob(
            ctypes.c_void_p(process_handle),
            ctypes.c_void_p(self.handle),
            ctypes.byref(assigned),
        ):
            raise _win32_error("IsProcessInJob")
        return bool(assigned.value)

    def read_limits(self) -> WindowsJobLimits:
        """Query effective configured limits from the kernel."""

        information = _ExtendedLimitInformation()
        returned = ctypes.c_uint32()
        if not self._kernel32.QueryInformationJobObject(
            ctypes.c_void_p(self.handle),
            _JOB_OBJECT_EXTENDED_LIMIT_INFORMATION,
            ctypes.byref(information),
            ctypes.sizeof(information),
            ctypes.byref(returned),
        ):
            raise _win32_error("QueryInformationJobObject")

        basic = information.BasicLimitInformation
        flags = basic.LimitFlags
        return WindowsJobLimits(
            memory_bytes=int(information.JobMemoryLimit),
            process_count=int(basic.ActiveProcessLimit),
            cpu_time_seconds=int(basic.PerJobUserTimeLimit // _TICKS_PER_SECOND),
            kill_on_close=bool(flags & _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE),
        )

    def verify_limits(
        self,
        *,
        memory_bytes: int,
        process_count: int,
        cpu_time_seconds: int,
    ) -> WindowsJobLimits:
        """Fail closed unless all requested limits are visible in kernel readback."""

        actual = self.read_limits()
        if (
            actual.memory_bytes != memory_bytes
            or actual.process_count != process_count
            or actual.cpu_time_seconds != cpu_time_seconds
            or not actual.kill_on_close
        ):
            raise WindowsJobObjectError(
                "Windows Job Object limits did not match the requested policy"
            )

        information = _ExtendedLimitInformation()
        returned = ctypes.c_uint32()
        if not self._kernel32.QueryInformationJobObject(
            ctypes.c_void_p(self.handle),
            _JOB_OBJECT_EXTENDED_LIMIT_INFORMATION,
            ctypes.byref(information),
            ctypes.sizeof(information),
            ctypes.byref(returned),
        ):
            raise _win32_error("QueryInformationJobObject")
        if (
            information.BasicLimitInformation.LimitFlags & _REQUIRED_LIMIT_FLAGS
            != _REQUIRED_LIMIT_FLAGS
        ):
            raise WindowsJobObjectError(
                "The Job Object is missing one or more required limit flags"
            )
        return actual

    def close(self) -> None:
        """Close the host's last job handle; KILL_ON_JOB_CLOSE terminates its members."""

        if self._handle is None:
            return
        handle = self._handle
        if not self._kernel32.CloseHandle(ctypes.c_void_p(handle)):
            raise _win32_error("CloseHandle")
        self._handle = None

    def __enter__(self) -> WindowsJobObject:
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        self.close()
