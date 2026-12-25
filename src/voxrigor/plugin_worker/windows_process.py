"""Suspended native process launcher for AppContainer worker experiments.

The launcher creates a process with an explicit anonymous-pipe handle list,
assigns it to a bounded Job Object while suspended, verifies the resulting
AppContainer identity and low integrity level, and only then resumes it.

This is a process-launch primitive, not a complete plugin isolation backend:
callers must still provide a safely staged runtime and enforce filesystem and
registry ACLs before third-party plugin code can be enabled.
"""

from __future__ import annotations

import ctypes
import math
import ntpath
import os
import subprocess
from collections.abc import Mapping, Sequence
from typing import Any, BinaryIO, cast

from voxrigor.plugin_worker.isolation import IsolationPolicy
from voxrigor.plugin_worker.windows_appcontainer import (
    _HANDLE_FLAG_INHERIT,
    WindowsAppContainerLaunchAttributes,
    WindowsAppContainerProfile,
    _StartupInfoEx,
)
from voxrigor.plugin_worker.windows_job import WindowsJobLimits, WindowsJobObject

_CREATE_SUSPENDED = 0x00000004
_CREATE_UNICODE_ENVIRONMENT = 0x00000400
_EXTENDED_STARTUPINFO_PRESENT = 0x00080000
_CREATE_NO_WINDOW = 0x08000000
_STARTF_USESTDHANDLES = 0x00000100
_WAIT_OBJECT_0 = 0x00000000
_WAIT_TIMEOUT = 0x00000102
_WAIT_FAILED = 0xFFFFFFFF
_INFINITE = 0xFFFFFFFF
_TOKEN_QUERY = 0x0008
_ERROR_INSUFFICIENT_BUFFER = 122
_TOKEN_INTEGRITY_LEVEL = 25
_TOKEN_IS_APPCONTAINER = 29
_TOKEN_APPCONTAINER_SID = 31
_LOW_INTEGRITY_RID = 0x1000
_STILL_ACTIVE = 259
_MAX_ENVIRONMENT_BLOCK_CHARS = 32_767
_MAX_COMMAND_LINE_CHARS = 32_767
_WINDOWS_JOB_LIMITS_VERIFIED_ENV = "VOXRIGOR_WINDOWS_JOB_LIMITS_VERIFIED"
_WORKER_TEMP_DIRECTORY_ENV = "VOXRIGOR_WORKER_TEMP_DIR"


class WindowsAppContainerProcessError(RuntimeError):
    """Raised when a restricted Windows worker process cannot be launched safely."""


class _SecurityAttributes(ctypes.Structure):
    _fields_ = [
        ("nLength", ctypes.c_uint32),
        ("lpSecurityDescriptor", ctypes.c_void_p),
        ("bInheritHandle", ctypes.c_int),
    ]


class _ProcessInformation(ctypes.Structure):
    _fields_ = [
        ("hProcess", ctypes.c_void_p),
        ("hThread", ctypes.c_void_p),
        ("dwProcessId", ctypes.c_uint32),
        ("dwThreadId", ctypes.c_uint32),
    ]


class _SidAndAttributes(ctypes.Structure):
    _fields_ = [("Sid", ctypes.c_void_p), ("Attributes", ctypes.c_uint32)]


class _TokenAppContainerInformation(ctypes.Structure):
    _fields_ = [("AppContainerSid", ctypes.c_void_p)]


class _TokenMandatoryLabel(ctypes.Structure):
    _fields_ = [("Label", _SidAndAttributes)]


def _win32_error(operation: str) -> WindowsAppContainerProcessError:
    get_last_error = cast(Any, getattr(ctypes, "get_last_error", lambda: 0))
    return WindowsAppContainerProcessError(f"{operation} failed (Win32 error {get_last_error()})")


def _set_api_signature(
    library: Any,
    name: str,
    arguments: list[Any],
    result: Any,
) -> None:
    """Set ctypes signatures while leaving simple fake API methods untouched."""

    function = getattr(library, name)
    if hasattr(function, "argtypes"):
        function.argtypes = arguments
        function.restype = result


def _configure_process_apis(kernel32: Any, advapi32: Any) -> None:
    """Declare the Win32 APIs used by the launcher."""

    signatures = (
        (
            kernel32,
            "SetHandleInformation",
            [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32],
            ctypes.c_int,
        ),
        (
            kernel32,
            "CreateProcessW",
            [
                ctypes.c_wchar_p,
                ctypes.POINTER(ctypes.c_wchar),
                ctypes.c_void_p,
                ctypes.c_void_p,
                ctypes.c_int,
                ctypes.c_uint32,
                ctypes.c_void_p,
                ctypes.c_wchar_p,
                ctypes.c_void_p,
                ctypes.POINTER(_ProcessInformation),
            ],
            ctypes.c_int,
        ),
        (kernel32, "ResumeThread", [ctypes.c_void_p], ctypes.c_uint32),
        (
            kernel32,
            "WaitForSingleObject",
            [ctypes.c_void_p, ctypes.c_uint32],
            ctypes.c_uint32,
        ),
        (
            kernel32,
            "GetExitCodeProcess",
            [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)],
            ctypes.c_int,
        ),
        (
            kernel32,
            "TerminateProcess",
            [ctypes.c_void_p, ctypes.c_uint32],
            ctypes.c_int,
        ),
        (
            advapi32,
            "OpenProcessToken",
            [ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p)],
            ctypes.c_int,
        ),
        (
            advapi32,
            "GetTokenInformation",
            [
                ctypes.c_void_p,
                ctypes.c_int,
                ctypes.c_void_p,
                ctypes.c_uint32,
                ctypes.POINTER(ctypes.c_uint32),
            ],
            ctypes.c_int,
        ),
        (
            advapi32,
            "GetSidSubAuthorityCount",
            [ctypes.c_void_p],
            ctypes.POINTER(ctypes.c_ubyte),
        ),
        (
            advapi32,
            "GetSidSubAuthority",
            [ctypes.c_void_p, ctypes.c_uint32],
            ctypes.POINTER(ctypes.c_uint32),
        ),
    )
    for library, name, arguments, result in signatures:
        _set_api_signature(library, name, arguments, result)


def _make_environment_block(environment: Mapping[str, str]) -> Any:
    """Build a Unicode environment block without inheriting host variables."""

    if not isinstance(environment, Mapping):
        raise TypeError("environment must be an explicit mapping of strings")
    normalized: dict[str, str] = {}
    for key, value in environment.items():
        if (
            not isinstance(key, str)
            or not key
            or "=" in key
            or "\x00" in key
            or not isinstance(value, str)
            or "\x00" in value
        ):
            raise ValueError("environment entries must have valid string names and values")
        folded = key.casefold()
        if folded in normalized:
            raise ValueError("environment names must be unique case-insensitively")
        normalized[folded] = f"{key}={value}"

    entries = [normalized[key] for key in sorted(normalized)]
    block = "\x00".join(entries) + "\x00\x00"
    if len(block) > _MAX_ENVIRONMENT_BLOCK_CHARS:
        raise ValueError("environment block exceeds the Windows 32,767-character limit")
    buffer_type = ctypes.c_wchar * len(block)
    return buffer_type(*block)


def _appcontainer_environment(
    profile: WindowsAppContainerProfile,
    environment: Mapping[str, str],
    *,
    job_limits_verified: bool = False,
) -> dict[str, str]:
    """Add OS-resolved AppContainer paths and a host-only Job Object assertion.

    The job-limit marker is emitted only by the launcher after it reads back
    the configured Job Object limits. Callers cannot set or override it.
    """

    if not isinstance(environment, Mapping):
        raise TypeError("environment must be an explicit mapping of strings")
    reserved = {
        "localappdata",
        "temp",
        "tmp",
        "tmpdir",
        _WINDOWS_JOB_LIMITS_VERIFIED_ENV.casefold(),
    }
    worker_temp: str | None = None
    worker_temp_supplied = False
    result: dict[str, str] = {}
    for key, value in environment.items():
        if not isinstance(key, str) or key.casefold() in reserved:
            raise ValueError(
                "LOCALAPPDATA, TEMP, TMP, TMPDIR and the Job Object verification marker "
                "are reserved AppContainer environment entries"
            )
        if key.casefold() == _WORKER_TEMP_DIRECTORY_ENV.casefold():
            if worker_temp_supplied:
                raise ValueError("the per-run worker temp directory must be supplied only once")
            if (
                not isinstance(value, str)
                or not value
                or "\x00" in value
                or not ntpath.isabs(value)
                or not ntpath.splitdrive(value)[0]
            ):
                raise ValueError(
                    "the per-run worker temp directory must be a fully qualified Windows path"
                )
            worker_temp = value
            worker_temp_supplied = True
            continue
        result[key] = value
    local_data = profile.local_data_folder()
    temporary = worker_temp or ntpath.join(local_data, "Temp")
    result.update(
        {
            "LOCALAPPDATA": local_data,
            "TEMP": temporary,
            "TMP": temporary,
            # CPython checks TMPDIR before TEMP/TMP. Windows may rewrite TEMP/TMP
            # for AppContainer processes, so keep its standard-library temp lookup
            # anchored to the host-created per-run directory.
            "TMPDIR": temporary,
        }
    )
    if job_limits_verified:
        result[_WINDOWS_JOB_LIMITS_VERIFIED_ENV] = "1"
    return result


def _verify_appcontainer_token(
    process_handle: int,
    profile: WindowsAppContainerProfile,
    kernel32: Any,
    advapi32: Any,
) -> None:
    """Verify AppContainer membership, the exact profile SID and low integrity."""

    token = ctypes.c_void_p()
    if not advapi32.OpenProcessToken(
        ctypes.c_void_p(process_handle),
        _TOKEN_QUERY,
        ctypes.byref(token),
    ):
        raise _win32_error("OpenProcessToken")
    if not token.value:
        raise WindowsAppContainerProcessError("OpenProcessToken returned a null token handle")
    try:
        returned = ctypes.c_uint32()
        get_last_error = cast(Any, getattr(ctypes, "get_last_error", lambda: 0))
        is_appcontainer = ctypes.c_uint32()
        if not advapi32.GetTokenInformation(
            token,
            _TOKEN_IS_APPCONTAINER,
            ctypes.byref(is_appcontainer),
            ctypes.sizeof(is_appcontainer),
            ctypes.byref(returned),
        ):
            raise _win32_error("GetTokenInformation(TokenIsAppContainer)")
        if is_appcontainer.value != 1:
            raise WindowsAppContainerProcessError(
                "The worker token is not an AppContainer; refusing to resume it"
            )

        appcontainer_required = ctypes.c_uint32()
        sid_size_query_succeeded = advapi32.GetTokenInformation(
            token,
            _TOKEN_APPCONTAINER_SID,
            None,
            0,
            ctypes.byref(appcontainer_required),
        )
        if sid_size_query_succeeded:
            raise WindowsAppContainerProcessError(
                "The AppContainer SID size query unexpectedly succeeded"
            )
        if get_last_error() != _ERROR_INSUFFICIENT_BUFFER:
            raise _win32_error("GetTokenInformation(TokenAppContainerSid size query)")
        if appcontainer_required.value < ctypes.sizeof(_TokenAppContainerInformation):
            raise WindowsAppContainerProcessError(
                "The worker AppContainer SID response was smaller than its native structure"
            )

        appcontainer_buffer = ctypes.create_string_buffer(appcontainer_required.value)
        if not advapi32.GetTokenInformation(
            token,
            _TOKEN_APPCONTAINER_SID,
            appcontainer_buffer,
            appcontainer_required.value,
            ctypes.byref(returned),
        ):
            raise _win32_error("GetTokenInformation(TokenAppContainerSid)")
        if returned.value < ctypes.sizeof(_TokenAppContainerInformation):
            raise WindowsAppContainerProcessError(
                "The worker AppContainer SID response was truncated"
            )
        appcontainer_info = ctypes.cast(
            appcontainer_buffer,
            ctypes.POINTER(_TokenAppContainerInformation),
        ).contents
        if not appcontainer_info.AppContainerSid or not advapi32.EqualSid(
            appcontainer_info.AppContainerSid,
            ctypes.c_void_p(profile.sid),
        ):
            raise WindowsAppContainerProcessError(
                "The worker AppContainer SID does not match the requested profile"
            )

        required = ctypes.c_uint32()
        size_query_succeeded = advapi32.GetTokenInformation(
            token,
            _TOKEN_INTEGRITY_LEVEL,
            None,
            0,
            ctypes.byref(required),
        )
        if size_query_succeeded:
            raise WindowsAppContainerProcessError(
                "The worker token integrity-size query unexpectedly succeeded"
            )
        if get_last_error() != _ERROR_INSUFFICIENT_BUFFER:
            raise _win32_error("GetTokenInformation(TokenIntegrityLevel size query)")
        if required.value < ctypes.sizeof(_TokenMandatoryLabel):
            raise WindowsAppContainerProcessError(
                "The worker token did not return a valid mandatory integrity label"
            )
        integrity_buffer = ctypes.create_string_buffer(required.value)
        if not advapi32.GetTokenInformation(
            token,
            _TOKEN_INTEGRITY_LEVEL,
            integrity_buffer,
            required.value,
            ctypes.byref(returned),
        ):
            raise _win32_error("GetTokenInformation(TokenIntegrityLevel)")
        mandatory_label = ctypes.cast(
            integrity_buffer,
            ctypes.POINTER(_TokenMandatoryLabel),
        ).contents
        sid = mandatory_label.Label.Sid
        if not sid:
            raise WindowsAppContainerProcessError(
                "The worker token integrity label contains a null SID"
            )
        subauthority_count = advapi32.GetSidSubAuthorityCount(sid)
        if not subauthority_count or subauthority_count.contents.value == 0:
            raise WindowsAppContainerProcessError("The worker token integrity SID is malformed")
        integrity_rid = advapi32.GetSidSubAuthority(
            sid,
            int(subauthority_count.contents.value) - 1,
        )
        if not integrity_rid or integrity_rid.contents.value != _LOW_INTEGRITY_RID:
            raise WindowsAppContainerProcessError(
                "The worker token does not have Low Integrity; refusing to resume it"
            )
    except BaseException as exc:
        if token.value and not kernel32.CloseHandle(token):
            exc.add_note(str(_win32_error("CloseHandle(process token)")))
        raise
    else:
        if token.value and not kernel32.CloseHandle(token):
            raise _win32_error("CloseHandle(process token)")


class WindowsAppContainerProcess:
    """Launch a command in a verified AppContainer and bounded Job Object.

    The command executable and working directory must be absolute paths that
    the AppContainer can already read. Only an explicit environment mapping
    and three anonymous IPC pipe handles are provided to the child. The
    process is created suspended; it is assigned to a Job Object and its
    AppContainer SID/Low Integrity token are verified before it resumes.

    This class does not grant filesystem access, stage Python/plugin runtimes,
    configure registry ACLs, or enforce an output-directory quota. It must not
    be treated as a complete plugin isolation backend.
    """

    def __init__(
        self,
        profile: WindowsAppContainerProfile,
        command: Sequence[str],
        *,
        cwd: str,
        environment: Mapping[str, str],
        policy: IsolationPolicy | None = None,
    ) -> None:
        if os.name != "nt":
            raise WindowsAppContainerProcessError(
                "AppContainer process launching is available only on Windows"
            )
        if (
            isinstance(command, (str, bytes))
            or not isinstance(command, Sequence)
            or not command
            or any(not isinstance(item, str) or "\x00" in item for item in command)
        ):
            raise ValueError("command must be a non-empty sequence of valid strings")
        if not command[0] or not os.path.isabs(command[0]) or not os.path.isfile(command[0]):
            raise ValueError("command[0] must be an existing absolute executable path")
        if not isinstance(cwd, str) or not os.path.isabs(cwd) or not os.path.isdir(cwd):
            raise ValueError("cwd must be an existing absolute directory path")

        command_line_text = subprocess.list2cmdline(tuple(command))
        if len(command_line_text) >= _MAX_COMMAND_LINE_CHARS:
            raise ValueError("command line exceeds the Windows 32,767-character limit")
        self._policy = policy or IsolationPolicy()
        self._kernel32 = profile._kernel32
        self._advapi32 = profile._advapi32
        _configure_process_apis(self._kernel32, self._advapi32)
        self._job: WindowsJobObject | None = WindowsJobObject(self._policy)
        self._process_handle: int | None = None
        self._process_id = 0
        self._exit_code: int | None = None
        self._closed = False
        self.stdin: BinaryIO | None = None
        self.stdout: BinaryIO | None = None
        self.stderr: BinaryIO | None = None

        raw_handles: list[int] = []
        process_info = _ProcessInformation()
        assigned_to_job = False
        try:
            if self._job is None:
                raise WindowsAppContainerProcessError("The worker Job Object is unavailable")
            job_limits = self._job.read_limits()
            if (
                job_limits.memory_bytes != self._policy.memory_bytes
                or job_limits.process_count != self._policy.process_count
                or job_limits.cpu_time_seconds != self._policy.cpu_time_seconds
                or not job_limits.kill_on_close
            ):
                raise WindowsAppContainerProcessError(
                    "Windows Job Object limits did not match the worker policy"
                )

            security_attributes = _SecurityAttributes(
                ctypes.sizeof(_SecurityAttributes),
                None,
                1,
            )
            child_stdin, parent_stdin = self._create_pipe(security_attributes)
            raw_handles.extend([child_stdin, parent_stdin])
            parent_stdout, child_stdout = self._create_pipe(security_attributes)
            raw_handles.extend([child_stdout, parent_stdout])
            parent_stderr, child_stderr = self._create_pipe(security_attributes)
            raw_handles.extend([child_stderr, parent_stderr])

            for parent_handle in (parent_stdin, parent_stdout, parent_stderr):
                if not self._kernel32.SetHandleInformation(
                    ctypes.c_void_p(parent_handle),
                    _HANDLE_FLAG_INHERIT,
                    0,
                ):
                    raise _win32_error("SetHandleInformation(parent pipe)")
                flags = ctypes.c_uint32()
                if not self._kernel32.GetHandleInformation(
                    ctypes.c_void_p(parent_handle),
                    ctypes.byref(flags),
                ):
                    raise _win32_error("GetHandleInformation(parent pipe)")
                if flags.value & _HANDLE_FLAG_INHERIT:
                    raise WindowsAppContainerProcessError(
                        "A host-side IPC pipe handle remains inheritable"
                    )

            inherited_handles = (child_stdin, child_stdout, child_stderr)
            startup_info: _StartupInfoEx
            with WindowsAppContainerLaunchAttributes(profile, inherited_handles) as attributes:
                startup_info = attributes.startup_info
                startup = startup_info.StartupInfo
                startup.dwFlags |= _STARTF_USESTDHANDLES
                startup.hStdInput = child_stdin
                startup.hStdOutput = child_stdout
                startup.hStdError = child_stderr

                command_line = ctypes.create_unicode_buffer(command_line_text)
                worker_environment = _appcontainer_environment(
                    profile,
                    environment,
                    job_limits_verified=True,
                )
                environment_block = _make_environment_block(worker_environment)
                if not self._kernel32.CreateProcessW(
                    command[0],
                    command_line,
                    None,
                    None,
                    1,
                    (
                        _CREATE_SUSPENDED
                        | _CREATE_UNICODE_ENVIRONMENT
                        | _EXTENDED_STARTUPINFO_PRESENT
                        | _CREATE_NO_WINDOW
                    ),
                    ctypes.cast(environment_block, ctypes.c_void_p),
                    cwd,
                    ctypes.byref(startup_info),
                    ctypes.byref(process_info),
                ):
                    raise _win32_error("CreateProcessW(AppContainer)")

            process_handle = int(process_info.hProcess or 0)
            thread_handle = int(process_info.hThread or 0)
            if not process_handle or not thread_handle or not process_info.dwProcessId:
                raise WindowsAppContainerProcessError(
                    "CreateProcessW returned incomplete process information"
                )

            self._close_raw_handle(child_stdin)
            raw_handles.remove(child_stdin)
            self._close_raw_handle(child_stdout)
            raw_handles.remove(child_stdout)
            self._close_raw_handle(child_stderr)
            raw_handles.remove(child_stderr)

            if self._job is None:
                raise WindowsAppContainerProcessError("The worker Job Object is unavailable")
            self._job.assign_process_handle(process_handle)
            assigned_to_job = True
            _verify_appcontainer_token(
                process_handle,
                profile,
                self._kernel32,
                self._advapi32,
            )

            previous_suspend_count = int(
                self._kernel32.ResumeThread(ctypes.c_void_p(thread_handle))
            )
            if previous_suspend_count == _WAIT_FAILED:
                raise _win32_error("ResumeThread(AppContainer worker)")
            if previous_suspend_count != 1:
                raise WindowsAppContainerProcessError(
                    "The AppContainer worker did not have exactly one initial suspend count"
                )
            if not self._kernel32.CloseHandle(ctypes.c_void_p(thread_handle)):
                raise _win32_error("CloseHandle(worker thread)")
            thread_handle = 0

            self.stdin = self._stream_from_handle(parent_stdin, write=True)
            raw_handles.remove(parent_stdin)
            self.stdout = self._stream_from_handle(parent_stdout, write=False)
            raw_handles.remove(parent_stdout)
            self.stderr = self._stream_from_handle(parent_stderr, write=False)
            raw_handles.remove(parent_stderr)
            self._process_handle = process_handle
            self._process_id = int(process_info.dwProcessId)
            process_handle = 0
        except BaseException as exc:
            for stream in (self.stdin, self.stdout, self.stderr):
                if stream is not None:
                    try:
                        stream.close()
                    except OSError as cleanup_error:
                        exc.add_note(f"Closing a worker pipe also failed: {cleanup_error}")
            process_handle = int(process_info.hProcess or 0)
            thread_handle = int(process_info.hThread or 0)
            if process_handle:
                if assigned_to_job and self._job is not None:
                    try:
                        self._job.close()
                        self._job = None
                    except Exception as cleanup_error:
                        exc.add_note(f"Closing the worker Job Object also failed: {cleanup_error}")
                else:
                    if not self._kernel32.TerminateProcess(
                        ctypes.c_void_p(process_handle),
                        1,
                    ):
                        exc.add_note(
                            "Terminating a suspended worker also failed: "
                            + str(_win32_error("TerminateProcess"))
                        )
                wait_result = int(
                    self._kernel32.WaitForSingleObject(
                        ctypes.c_void_p(process_handle),
                        5000,
                    )
                )
                if wait_result != _WAIT_OBJECT_0:
                    exc.add_note(
                        "The failed worker launch could not be confirmed stopped "
                        f"(WaitForSingleObject status 0x{wait_result:08X})"
                    )
            if thread_handle and not self._kernel32.CloseHandle(ctypes.c_void_p(thread_handle)):
                exc.add_note(
                    "Closing the worker thread handle also failed: "
                    + str(_win32_error("CloseHandle(worker thread)"))
                )
            if process_handle and not self._kernel32.CloseHandle(ctypes.c_void_p(process_handle)):
                exc.add_note(
                    "Closing the worker process handle also failed: "
                    + str(_win32_error("CloseHandle(worker process)"))
                )
            for handle in raw_handles:
                if not self._kernel32.CloseHandle(ctypes.c_void_p(handle)):
                    exc.add_note(
                        "Closing a worker pipe handle also failed: "
                        + str(_win32_error("CloseHandle(worker pipe)"))
                    )
            if self._job is not None:
                try:
                    self._job.close()
                    self._job = None
                except Exception as cleanup_error:
                    exc.add_note(f"Closing the worker Job Object also failed: {cleanup_error}")
            raise

    def _create_pipe(self, security_attributes: _SecurityAttributes) -> tuple[int, int]:
        read_handle = ctypes.c_void_p()
        write_handle = ctypes.c_void_p()
        created = self._kernel32.CreatePipe(
            ctypes.byref(read_handle),
            ctypes.byref(write_handle),
            ctypes.byref(security_attributes),
            0,
        )
        if not created:
            error = _win32_error("CreatePipe(worker IPC)")
            for handle in (read_handle.value, write_handle.value):
                if handle and not self._kernel32.CloseHandle(ctypes.c_void_p(handle)):
                    error.add_note(str(_win32_error("CloseHandle(partial worker pipe)")))
            raise error
        if not read_handle.value or not write_handle.value:
            error = WindowsAppContainerProcessError("CreatePipe returned a null pipe handle")
            for handle in (read_handle.value, write_handle.value):
                if handle and not self._kernel32.CloseHandle(ctypes.c_void_p(handle)):
                    error.add_note(str(_win32_error("CloseHandle(partial worker pipe)")))
            raise error
        return int(read_handle.value), int(write_handle.value)

    def _close_raw_handle(self, handle: int) -> None:
        if not self._kernel32.CloseHandle(ctypes.c_void_p(handle)):
            raise _win32_error("CloseHandle(worker pipe)")

    @staticmethod
    def _stream_from_handle(handle: int, *, write: bool) -> BinaryIO:
        import msvcrt

        flags = getattr(os, "O_BINARY", 0) | (os.O_WRONLY if write else os.O_RDONLY)
        open_osfhandle = cast(Any, msvcrt).open_osfhandle
        descriptor = open_osfhandle(handle, flags)
        return os.fdopen(descriptor, "wb" if write else "rb", buffering=0)

    @property
    def process_id(self) -> int:
        """Return the Windows process ID assigned by CreateProcessW."""

        return self._process_id

    @property
    def exit_code(self) -> int | None:
        """Return the exit code after wait() has completed."""

        return self._exit_code

    @property
    def job_limits(self) -> WindowsJobLimits:
        """Return kernel-read-back Job Object limits for this worker."""

        if self._job is None:
            raise WindowsAppContainerProcessError("The worker Job Object has been closed")
        return self._job.read_limits()

    def wait(self, timeout_seconds: float | None = None) -> int:
        """Wait for the worker, terminating its entire Job Object on timeout."""

        if self._process_handle is None or self._closed:
            raise WindowsAppContainerProcessError("The worker process is closed")
        timeout = self._policy.wall_time_seconds if timeout_seconds is None else timeout_seconds
        if (
            isinstance(timeout, bool)
            or not isinstance(timeout, (int, float))
            or (isinstance(timeout, float) and not math.isfinite(timeout))
            or timeout <= 0
        ):
            raise ValueError("timeout_seconds must be a finite positive number")
        timeout = min(timeout, self._policy.wall_time_seconds)
        timeout_ms = max(1, min(int(float(timeout) * 1000), _INFINITE - 1))
        result = int(
            self._kernel32.WaitForSingleObject(
                ctypes.c_void_p(self._process_handle),
                timeout_ms,
            )
        )
        if result == _WAIT_TIMEOUT:
            self.terminate()
            raise TimeoutError(
                f"AppContainer worker exceeded its {timeout:g}-second wall-clock deadline"
            )
        if result == _WAIT_FAILED:
            raise _win32_error("WaitForSingleObject(worker)")
        if result != _WAIT_OBJECT_0:
            raise WindowsAppContainerProcessError(
                f"WaitForSingleObject returned unexpected status 0x{result:08X}"
            )

        exit_code = ctypes.c_uint32()
        if not self._kernel32.GetExitCodeProcess(
            ctypes.c_void_p(self._process_handle),
            ctypes.byref(exit_code),
        ):
            raise _win32_error("GetExitCodeProcess(worker)")
        if exit_code.value == _STILL_ACTIVE:
            raise WindowsAppContainerProcessError(
                "The worker remained active after its process handle was signaled"
            )
        self._exit_code = int(exit_code.value)
        return self._exit_code

    def terminate(self) -> None:
        """Close the kill-on-job-close boundary and wait for the process to stop."""

        if self._job is not None:
            self._job.close()
            self._job = None
        if self._process_handle is not None:
            result = int(
                self._kernel32.WaitForSingleObject(
                    ctypes.c_void_p(self._process_handle),
                    5000,
                )
            )
            if result != _WAIT_OBJECT_0:
                raise WindowsAppContainerProcessError(
                    "The AppContainer worker did not stop after its Job Object was closed"
                )

    def close(self) -> None:
        """Close IPC streams and the Job Object, terminating remaining children."""

        if self._closed:
            return

        cleanup_errors: list[Exception] = []
        if self.stdin is not None:
            try:
                self.stdin.close()
            except Exception as exc:
                cleanup_errors.append(exc)
            else:
                self.stdin = None

        termination_confirmed = False
        try:
            self.terminate()
            termination_confirmed = True
        except Exception as exc:
            cleanup_errors.append(exc)

        for stream_name in ("stdout", "stderr"):
            stream = getattr(self, stream_name)
            if stream is not None:
                try:
                    stream.close()
                except Exception as exc:
                    cleanup_errors.append(exc)
                else:
                    setattr(self, stream_name, None)

        if termination_confirmed and self._process_handle is not None:
            handle = self._process_handle
            if not self._kernel32.CloseHandle(ctypes.c_void_p(handle)):
                cleanup_errors.append(_win32_error("CloseHandle(worker process)"))
            else:
                self._process_handle = None

        self._closed = (
            self._job is None
            and self._process_handle is None
            and self.stdin is None
            and self.stdout is None
            and self.stderr is None
        )
        if cleanup_errors:
            error = WindowsAppContainerProcessError(
                f"Windows worker cleanup encountered {len(cleanup_errors)} error(s)"
            )
            for cleanup_error in cleanup_errors:
                error.add_note(str(cleanup_error))
            raise error from cleanup_errors[0]

    def __enter__(self) -> WindowsAppContainerProcess:
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        self.close()
