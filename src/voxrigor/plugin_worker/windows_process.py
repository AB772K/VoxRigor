"""Suspended AppContainer process creation and minimal Windows worker staging.

This is a native launch/security primitive, not yet a registered VoxRigor
plugin-worker backend. It creates the child with an AppContainer token and an
explicit pipe-only handle list, assigns it to a verified Job Object before
resuming it, and checks the resulting token from the host. The staging helper
copies a minimal Python runtime and grants that AppContainer SID read/execute
access only to the private staged tree.
"""

from __future__ import annotations

import contextlib
import ctypes
import os
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path, PurePosixPath
from typing import IO, Any, cast

from voxrigor.plugin_worker.isolation import IsolationPolicy
from voxrigor.plugin_worker.windows_appcontainer import (
    WindowsAppContainerLaunchAttributes,
    WindowsAppContainerProfile,
)
from voxrigor.plugin_worker.windows_job import WindowsJobObject, WindowsJobObjectError

_CREATE_SUSPENDED = 0x00000004
_CREATE_UNICODE_ENVIRONMENT = 0x00000400
_EXTENDED_STARTUPINFO_PRESENT = 0x00080000
_STARTF_USESTDHANDLES = 0x00000100
_HANDLE_FLAG_INHERIT = 0x00000001
_WAIT_OBJECT_0 = 0x00000000
_WAIT_TIMEOUT = 0x00000102
_TOKEN_QUERY = 0x0008
_TOKEN_IS_APPCONTAINER = 29
_TOKEN_APPCONTAINER_SID = 31
_TOKEN_INTEGRITY_LEVEL = 25
_LOW_INTEGRITY_RID = 0x1000


class WindowsWorkerProcessError(RuntimeError):
    """Raised when a restricted Windows worker cannot be launched or verified."""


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


class _TokenAppContainerInformation(ctypes.Structure):
    _fields_ = [("TokenAppContainer", ctypes.c_void_p)]


class _SidAndAttributes(ctypes.Structure):
    _fields_ = [("Sid", ctypes.c_void_p), ("Attributes", ctypes.c_uint32)]


class _TokenMandatoryLabel(ctypes.Structure):
    _fields_ = [("Label", _SidAndAttributes)]


def _win32_error(operation: str) -> WindowsWorkerProcessError:
    get_last_error = cast(Any, getattr(ctypes, "get_last_error", lambda: 0))
    return WindowsWorkerProcessError(f"{operation} failed (Win32 error {get_last_error()})")


def _load_process_apis(kernel32: Any, advapi32: Any) -> None:
    """Declare the process, pipe and token APIs used by the launch path."""

    kernel32.SetHandleInformation.argtypes = [
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.c_uint32,
    ]
    kernel32.SetHandleInformation.restype = ctypes.c_int
    kernel32.CreateProcessW.argtypes = [
        ctypes.c_wchar_p,
        ctypes.c_wchar_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_int,
        ctypes.c_uint32,
        ctypes.c_void_p,
        ctypes.c_wchar_p,
        ctypes.c_void_p,
        ctypes.POINTER(_ProcessInformation),
    ]
    kernel32.CreateProcessW.restype = ctypes.c_int
    kernel32.ResumeThread.argtypes = [ctypes.c_void_p]
    kernel32.ResumeThread.restype = ctypes.c_uint32
    kernel32.CreatePipe.argtypes = [
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(_SecurityAttributes),
        ctypes.c_uint32,
    ]
    kernel32.CreatePipe.restype = ctypes.c_int
    kernel32.TerminateProcess.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    kernel32.TerminateProcess.restype = ctypes.c_int
    kernel32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    kernel32.WaitForSingleObject.restype = ctypes.c_uint32
    kernel32.GetExitCodeProcess.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_uint32),
    ]
    kernel32.GetExitCodeProcess.restype = ctypes.c_int
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    kernel32.CloseHandle.restype = ctypes.c_int

    advapi32.OpenProcessToken.argtypes = [
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.POINTER(ctypes.c_void_p),
    ]
    advapi32.OpenProcessToken.restype = ctypes.c_int
    advapi32.GetTokenInformation.argtypes = [
        ctypes.c_void_p,
        ctypes.c_int,
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.POINTER(ctypes.c_uint32),
    ]
    advapi32.GetTokenInformation.restype = ctypes.c_int
    advapi32.GetSidSubAuthorityCount.argtypes = [ctypes.c_void_p]
    advapi32.GetSidSubAuthorityCount.restype = ctypes.POINTER(ctypes.c_ubyte)
    advapi32.GetSidSubAuthority.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    advapi32.GetSidSubAuthority.restype = ctypes.POINTER(ctypes.c_uint32)
    advapi32.ConvertSidToStringSidW.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_wchar_p),
    ]
    advapi32.ConvertSidToStringSidW.restype = ctypes.c_int
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p


class WindowsWorkerStagingArea:
    """Private, disposable tree for a minimal Python runtime and worker inputs."""

    def __init__(self) -> None:
        if os.name != "nt":
            raise WindowsWorkerProcessError("Windows worker staging is available only on Windows")
        self.root = Path(tempfile.mkdtemp(prefix="voxrigor-worker-")).resolve()
        self.runtime = self.root / "runtime"
        self.python_executable: Path | None = None
        self._closed = False

    def stage_python_runtime(self) -> Path:
        """Copy the interpreter, standard library and native extension modules.

        Third-party site-packages are deliberately not copied implicitly.
        The eventual worker broker must stage only the selected plugin and its
        verified dependencies into this same private tree.
        """

        if self._closed:
            raise WindowsWorkerProcessError("The staging area is already closed")
        if self.python_executable is not None:
            return self.python_executable

        base = Path(sys.base_prefix).resolve()
        executable = base / "python.exe"
        if not executable.is_file():
            executable = Path(sys.executable).resolve()
        if not executable.is_file():
            raise WindowsWorkerProcessError("Could not locate the current Python executable")

        self.runtime.mkdir(parents=True, exist_ok=True)
        staged_executable = self.runtime / "python.exe"
        shutil.copy2(executable, staged_executable)

        for pattern in ("*.dll", "*.zip"):
            for source in base.glob(pattern):
                if source.is_file():
                    shutil.copy2(source, self.runtime / source.name)

        for directory in ("DLLs", "Lib"):
            source_dir = base / directory
            if not source_dir.is_dir():
                raise WindowsWorkerProcessError(
                    f"The Python runtime is missing its required {directory} directory"
                )
            destination = self.runtime / directory
            if directory == "Lib":
                shutil.copytree(
                    source_dir,
                    destination,
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "site-packages"),
                )
            else:
                shutil.copytree(
                    source_dir,
                    destination,
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
                )

        self.python_executable = staged_executable
        return staged_executable

    def write_file(self, relative_path: str, content: bytes) -> Path:
        """Write one host-controlled file below the staging root."""

        if self._closed:
            raise WindowsWorkerProcessError("The staging area is already closed")
        if not isinstance(relative_path, str) or not relative_path or "\\" in relative_path:
            raise ValueError("relative_path must be a non-empty POSIX relative path")
        selected = PurePosixPath(relative_path)
        if selected.is_absolute() or any(part in {"", ".", ".."} for part in selected.parts):
            raise ValueError("relative_path must not contain traversal components")
        destination = self.root.joinpath(*selected.parts)
        if self.root not in destination.resolve().parents:
            raise ValueError("relative_path escapes the staging root")
        destination.parent.mkdir(parents=True, exist_ok=True)
        if destination.exists() or destination.is_symlink():
            raise ValueError("staging files must not overwrite existing paths")
        destination.write_bytes(content)
        return destination

    def grant_read_execute(self, profile: WindowsAppContainerProfile) -> None:
        """Grant the worker SID read/execute access only to this staged tree."""

        if self._closed:
            raise WindowsWorkerProcessError("The staging area is already closed")
        if not self.root.is_dir() or self.root.is_symlink():
            raise WindowsWorkerProcessError("The worker staging root is not a safe directory")

        kernel32 = profile._kernel32
        advapi32 = profile._advapi32
        sid_string = ctypes.c_wchar_p()
        if not advapi32.ConvertSidToStringSidW(
            ctypes.c_void_p(profile.sid),
            ctypes.byref(sid_string),
        ):
            raise _win32_error("ConvertSidToStringSidW")
        try:
            system_root = Path(os.environ.get("SYSTEMROOT", r"C:\Windows"))
            icacls = system_root / "System32" / "icacls.exe"
            if not icacls.is_file():
                raise WindowsWorkerProcessError("Windows icacls.exe is unavailable")
            grant = f"*{sid_string.value}:(OI)(CI)(RX)"
            completed = subprocess.run(
                [str(icacls), str(self.root), "/grant", grant, "/T"],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                check=False,
                timeout=60,
            )
            if completed.returncode != 0:
                detail = completed.stderr.strip().replace("\n", " ")[:300]
                raise WindowsWorkerProcessError(
                    f"Could not grant staged worker read access (icacls exit "
                    f"{completed.returncode}): {detail}"
                )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise WindowsWorkerProcessError(
                f"Could not apply worker staging ACL ({type(exc).__name__})"
            ) from exc
        finally:
            if sid_string:
                kernel32.LocalFree(ctypes.cast(sid_string, ctypes.c_void_p))

    def close(self) -> None:
        """Remove the private staging tree after all worker processes have exited."""

        if self._closed:
            return
        shutil.rmtree(self.root)
        self._closed = True

    def __enter__(self) -> WindowsWorkerStagingArea:
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        self.close()


class WindowsAppContainerProcess:
    """Launch a process suspended, bind it to an AppContainer and Job Object, then resume.

    Only three standard pipe handles are inherited. The environment is
    rebuilt from a small allowlist rather than copied from the host. The
    process token is checked for the expected AppContainer SID and low
    integrity before any worker instruction is allowed to run.
    """

    def __init__(
        self,
        profile: WindowsAppContainerProfile,
        executable: Path,
        arguments: tuple[str, ...],
        *,
        working_directory: Path,
        policy: IsolationPolicy | None = None,
    ) -> None:
        if os.name != "nt":
            raise WindowsWorkerProcessError(
                "AppContainer process creation is available only on Windows"
            )
        if (
            not isinstance(executable, Path)
            or not executable.is_absolute()
            or not executable.is_file()
        ):
            raise ValueError("executable must be an existing absolute file path")
        if not isinstance(working_directory, Path) or not working_directory.is_absolute():
            raise ValueError("working_directory must be an absolute directory path")
        if not working_directory.is_dir() or working_directory.is_symlink():
            raise ValueError("working_directory must be an existing non-symlink directory")
        if any(not isinstance(arg, str) or "\x00" in arg for arg in arguments):
            raise ValueError("process arguments must be NUL-free strings")

        self._profile = profile
        self._kernel32 = profile._kernel32
        self._advapi32 = profile._advapi32
        _load_process_apis(self._kernel32, self._advapi32)
        self._job: WindowsJobObject | None = WindowsJobObject(policy)
        self._process_handle: int | None = None
        self._process_id: int | None = None
        self._job_assigned = False
        self._closed = False
        self.stdin: IO[bytes] | None = None
        self.stdout: IO[bytes] | None = None
        self.stderr: IO[bytes] | None = None
        try:
            self._launch(executable, arguments, working_directory)
        except BaseException:
            self.close()
            raise

    @property
    def process_id(self) -> int:
        if self._process_id is None:
            raise WindowsWorkerProcessError("The worker process has not been created")
        return self._process_id

    def _new_pipe(self, security: _SecurityAttributes) -> tuple[int, int]:
        read_handle = ctypes.c_void_p()
        write_handle = ctypes.c_void_p()
        if not self._kernel32.CreatePipe(
            ctypes.byref(read_handle),
            ctypes.byref(write_handle),
            ctypes.byref(security),
            0,
        ):
            raise _win32_error("CreatePipe")
        if not read_handle.value or not write_handle.value:
            raise WindowsWorkerProcessError("CreatePipe returned a null handle")
        return int(read_handle.value), int(write_handle.value)

    def _set_non_inheritable(self, handle: int) -> None:
        if not self._kernel32.SetHandleInformation(
            ctypes.c_void_p(handle),
            _HANDLE_FLAG_INHERIT,
            0,
        ):
            raise _win32_error("SetHandleInformation")

    def _close_handle(self, handle: int | None) -> None:
        if handle is not None and not self._kernel32.CloseHandle(ctypes.c_void_p(handle)):
            raise _win32_error("CloseHandle")

    def _verify_worker_token(self, process_handle: int) -> None:
        token = ctypes.c_void_p()
        if not self._advapi32.OpenProcessToken(
            ctypes.c_void_p(process_handle),
            _TOKEN_QUERY,
            ctypes.byref(token),
        ):
            raise _win32_error("OpenProcessToken")
        token_handle = token.value
        if token_handle is None:
            raise WindowsWorkerProcessError("OpenProcessToken returned a null token handle")
        try:
            is_appcontainer = ctypes.c_uint32()
            returned = ctypes.c_uint32()
            if not self._advapi32.GetTokenInformation(
                token,
                _TOKEN_IS_APPCONTAINER,
                ctypes.byref(is_appcontainer),
                ctypes.sizeof(is_appcontainer),
                ctypes.byref(returned),
            ):
                raise _win32_error("GetTokenInformation(TokenIsAppContainer)")
            if is_appcontainer.value != 1:
                raise WindowsWorkerProcessError("The worker token is not an AppContainer token")

            sid_buffer = ctypes.create_string_buffer(512)
            if not self._advapi32.GetTokenInformation(
                token,
                _TOKEN_APPCONTAINER_SID,
                ctypes.byref(sid_buffer),
                ctypes.sizeof(sid_buffer),
                ctypes.byref(returned),
            ):
                raise _win32_error("GetTokenInformation(TokenAppContainerSid)")
            appcontainer_info = ctypes.cast(
                sid_buffer,
                ctypes.POINTER(_TokenAppContainerInformation),
            ).contents
            if not appcontainer_info.TokenAppContainer or not self._advapi32.EqualSid(
                appcontainer_info.TokenAppContainer,
                ctypes.c_void_p(self._profile.sid),
            ):
                raise WindowsWorkerProcessError(
                    "The worker token does not contain the expected AppContainer SID"
                )

            integrity_buffer = ctypes.create_string_buffer(512)
            if not self._advapi32.GetTokenInformation(
                token,
                _TOKEN_INTEGRITY_LEVEL,
                ctypes.byref(integrity_buffer),
                ctypes.sizeof(integrity_buffer),
                ctypes.byref(returned),
            ):
                raise _win32_error("GetTokenInformation(TokenIntegrityLevel)")
            mandatory_label = ctypes.cast(
                integrity_buffer,
                ctypes.POINTER(_TokenMandatoryLabel),
            ).contents
            if not mandatory_label.Label.Sid:
                raise WindowsWorkerProcessError("The worker token has no integrity SID")
            subauthority_count = self._advapi32.GetSidSubAuthorityCount(mandatory_label.Label.Sid)
            if subauthority_count is None or subauthority_count.contents.value == 0:
                raise WindowsWorkerProcessError("The worker integrity SID is malformed")
            integrity_rid = self._advapi32.GetSidSubAuthority(
                mandatory_label.Label.Sid,
                int(subauthority_count.contents.value) - 1,
            )
            if integrity_rid is None or integrity_rid.contents.value > _LOW_INTEGRITY_RID:
                raise WindowsWorkerProcessError("The worker integrity level is higher than Low")
        finally:
            self._close_handle(token_handle)

    def _environment_block(self, working_directory: Path) -> ctypes.Array[Any]:
        system_root = os.environ.get("SYSTEMROOT", r"C:\Windows")
        windows_dir = os.environ.get("WINDIR", system_root)
        local_app_data = os.environ.get("LOCALAPPDATA")
        if not local_app_data:
            raise WindowsWorkerProcessError(
                "The host LOCALAPPDATA value is required to resolve the AppContainer profile"
            )
        environment = {
            "LOCALAPPDATA": local_app_data,
            "PATH": str(Path(system_root) / "System32"),
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONHOME": str(working_directory / "runtime"),
            "PYTHONNOUSERSITE": "1",
            "SystemRoot": system_root,
            "TEMP": str(working_directory),
            "TMP": str(working_directory),
            "WINDIR": windows_dir,
        }
        block = "\0".join(
            f"{key}={value}"
            for key, value in sorted(environment.items(), key=lambda item: item[0].casefold())
        )
        return ctypes.create_unicode_buffer(block + "\0\0")

    def _launch(
        self,
        executable: Path,
        arguments: tuple[str, ...],
        working_directory: Path,
    ) -> None:
        security = _SecurityAttributes(
            ctypes.sizeof(_SecurityAttributes),
            None,
            1,
        )
        stdin_read: int | None = None
        stdin_write: int | None = None
        stdout_read: int | None = None
        stdout_write: int | None = None
        stderr_read: int | None = None
        stderr_write: int | None = None
        process_info = _ProcessInformation()
        attributes: WindowsAppContainerLaunchAttributes | None = None
        parent_handles: list[int] = []
        child_handles: list[int] = []

        try:
            stdin_read, stdin_write = self._new_pipe(security)
            child_handles.append(stdin_read)
            parent_handles.append(stdin_write)
            stdout_read, stdout_write = self._new_pipe(security)
            parent_handles.append(stdout_read)
            child_handles.append(stdout_write)
            stderr_read, stderr_write = self._new_pipe(security)
            parent_handles.append(stderr_read)
            child_handles.append(stderr_write)
            for handle in parent_handles:
                self._set_non_inheritable(handle)

            attributes = WindowsAppContainerLaunchAttributes(self._profile, child_handles)
            startup = attributes.startup_info
            startup.StartupInfo.dwFlags = _STARTF_USESTDHANDLES
            startup.StartupInfo.hStdInput = ctypes.c_void_p(stdin_read)
            startup.StartupInfo.hStdOutput = ctypes.c_void_p(stdout_write)
            startup.StartupInfo.hStdError = ctypes.c_void_p(stderr_write)

            command_line = subprocess.list2cmdline([str(executable), *arguments])
            mutable_command_line = ctypes.create_unicode_buffer(command_line)
            environment = self._environment_block(working_directory)
            process_flags = (
                _CREATE_SUSPENDED | _CREATE_UNICODE_ENVIRONMENT | _EXTENDED_STARTUPINFO_PRESENT
            )
            if not self._kernel32.CreateProcessW(
                str(executable),
                mutable_command_line,
                None,
                None,
                1,
                process_flags,
                ctypes.cast(environment, ctypes.c_void_p),
                str(working_directory),
                ctypes.cast(ctypes.byref(startup), ctypes.c_void_p),
                ctypes.byref(process_info),
            ):
                raise _win32_error("CreateProcessW(AppContainer)")

            if process_info.hProcess:
                self._process_handle = int(process_info.hProcess)
            if not process_info.hProcess or not process_info.hThread:
                raise WindowsWorkerProcessError(
                    "CreateProcessW returned incomplete process handles"
                )
            self._process_id = int(process_info.dwProcessId)

            for handle in child_handles:
                self._close_handle(handle)
            child_handles.clear()

            job = self._job
            process_handle = self._process_handle
            if job is None or process_handle is None:
                raise WindowsWorkerProcessError(
                    "The worker Job Object or process handle is missing"
                )
            job.assign_process_handle(process_handle)
            self._job_assigned = True
            self._verify_worker_token(process_handle)

            previous_suspend_count = self._kernel32.ResumeThread(process_info.hThread)
            if previous_suspend_count == 0xFFFFFFFF:
                raise _win32_error("ResumeThread")
            if previous_suspend_count != 1:
                raise WindowsWorkerProcessError(
                    "The worker thread did not have exactly one suspended start count"
                )
            self._close_handle(int(process_info.hThread))
            process_info.hThread = None

            import msvcrt

            open_osfhandle = cast(
                Callable[[int, int], int],
                cast(Any, msvcrt).open_osfhandle,
            )
            binary_flag = int(getattr(os, "O_BINARY", 0))
            stdin_fd = open_osfhandle(
                stdin_write,
                os.O_WRONLY | binary_flag,
            )
            parent_handles.remove(stdin_write)
            self.stdin = os.fdopen(stdin_fd, "wb", buffering=0)

            stdout_fd = open_osfhandle(
                stdout_read,
                os.O_RDONLY | binary_flag,
            )
            parent_handles.remove(stdout_read)
            self.stdout = os.fdopen(stdout_fd, "rb", buffering=0)

            stderr_fd = open_osfhandle(
                stderr_read,
                os.O_RDONLY | binary_flag,
            )
            parent_handles.remove(stderr_read)
            self.stderr = os.fdopen(stderr_fd, "rb", buffering=0)
        finally:
            if attributes is not None:
                attributes.close()
            for handle in (*child_handles, *parent_handles):
                with contextlib.suppress(WindowsWorkerProcessError):
                    self._close_handle(handle)
            if process_info.hThread:
                with contextlib.suppress(WindowsWorkerProcessError):
                    self._close_handle(int(process_info.hThread))

    def wait(self, timeout: float) -> int:
        if self._closed or self._process_handle is None:
            raise WindowsWorkerProcessError("The worker process is closed")
        if timeout <= 0:
            raise ValueError("timeout must be positive")
        milliseconds = min(int(timeout * 1000), 0xFFFFFFFE)
        result = self._kernel32.WaitForSingleObject(
            ctypes.c_void_p(self._process_handle),
            milliseconds,
        )
        if result == _WAIT_TIMEOUT:
            raise TimeoutError("The AppContainer worker exceeded its wall-clock budget")
        if result != _WAIT_OBJECT_0:
            raise _win32_error("WaitForSingleObject")
        exit_code = ctypes.c_uint32()
        if not self._kernel32.GetExitCodeProcess(
            ctypes.c_void_p(self._process_handle),
            ctypes.byref(exit_code),
        ):
            raise _win32_error("GetExitCodeProcess")
        # 259 (STILL_ACTIVE) is also a legal process exit code once the wait
        # handle is signaled, so do not reserve or reinterpret that value.
        return int(exit_code.value)

    def close(self) -> None:
        """Close the Job Object first so every remaining worker descendant is killed."""

        if self._closed:
            return
        if self._job is not None:
            try:
                self._job.close()
            except (WindowsJobObjectError, OSError) as exc:
                # Keep the job handle and process handle so the caller can
                # retry cleanup; dropping the final job handle is the kill gate.
                raise WindowsWorkerProcessError("Could not close the worker Job Object") from exc
            self._job = None

        if self._process_handle is not None:
            process_handle = ctypes.c_void_p(self._process_handle)
            if not self._job_assigned:
                # A process that failed Job Object assignment is still
                # suspended. Kill it directly; closing an empty job would
                # otherwise leave an orphan outside the kill-on-close tree.
                initial_wait = self._kernel32.WaitForSingleObject(process_handle, 0)
                if initial_wait == _WAIT_TIMEOUT and not self._kernel32.TerminateProcess(
                    process_handle,
                    1,
                ):
                    if self._kernel32.WaitForSingleObject(process_handle, 0) == _WAIT_TIMEOUT:
                        raise _win32_error("TerminateProcess(unassigned worker)")
                elif initial_wait not in {_WAIT_OBJECT_0, _WAIT_TIMEOUT}:
                    raise _win32_error("WaitForSingleObject(unassigned worker)")
            wait_result = self._kernel32.WaitForSingleObject(
                process_handle,
                10_000,
            )
            if wait_result == _WAIT_TIMEOUT:
                raise WindowsWorkerProcessError(
                    "The AppContainer worker did not exit after Job Object closure"
                )
            if wait_result != _WAIT_OBJECT_0:
                raise _win32_error("WaitForSingleObject(worker cleanup)")

        errors: list[BaseException] = []
        for stream in (self.stdin, self.stdout, self.stderr):
            if stream is not None:
                try:
                    stream.close()
                except OSError as exc:
                    errors.append(exc)
        self.stdin = None
        self.stdout = None
        self.stderr = None

        if self._process_handle is not None:
            try:
                self._close_handle(self._process_handle)
            except WindowsWorkerProcessError as exc:
                errors.append(exc)
            self._process_handle = None
        self._closed = True
        if errors:
            raise WindowsWorkerProcessError(
                f"Could not cleanly close the AppContainer worker ({type(errors[0]).__name__})"
            ) from errors[0]

    def __enter__(self) -> WindowsAppContainerProcess:
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        self.close()
