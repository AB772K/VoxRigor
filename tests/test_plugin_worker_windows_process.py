from __future__ import annotations

import ctypes
import io
import os
import sys
import types
import uuid
from collections.abc import Mapping
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

from voxrigor.plugin_worker import windows_appcontainer, windows_process
from voxrigor.plugin_worker.isolation import IsolationPolicy
from voxrigor.plugin_worker.windows_appcontainer import WindowsAppContainerProfile
from voxrigor.plugin_worker.windows_job import WindowsJobLimits


class _FakeSid(ctypes.Structure):
    _fields_ = [
        ("revision", ctypes.c_ubyte),
        ("subauthority_count", ctypes.c_ubyte),
        ("identifier_authority", ctypes.c_ubyte * 6),
        ("rid", ctypes.c_uint32),
    ]


class _FakeKernel32:
    def __init__(self, events: list[str]) -> None:
        self.events = events
        self.next_handle = 10
        self.inheritable: set[int] = set()
        self.closed: list[int] = []
        self.created_flags = 0
        self.created_inherit_handles = False
        self.resume_count = 1
        self.close_failures: set[int] = set()
        self.create_pipe_result = 1
        self.null_pipe_read = False
        self.null_pipe_write = False
        self.fail_set_handle_information = False
        self.fail_get_handle_information = False
        self.fail_create_process = False
        self.incomplete_process_info = False
        self.wait_result = windows_process._WAIT_OBJECT_0
        self.wait_results: list[int] = []
        self.wait_timeouts: list[int] = []
        self.exit_code = 0
        self.fail_get_exit_code = False

    @staticmethod
    def _handle_value(value: object) -> int:
        return int(ctypes.cast(value, ctypes.c_void_p).value or 0)

    def CreatePipe(
        self,
        read_pointer: object,
        write_pointer: object,
        _security_attributes: object,
        _size: int,
    ) -> int:
        read_handle = self.next_handle + 1
        write_handle = self.next_handle + 2
        self.next_handle += 2
        if not self.null_pipe_read:
            self.inheritable.add(read_handle)
            ctypes.cast(read_pointer, ctypes.POINTER(ctypes.c_void_p)).contents.value = read_handle
        if not self.null_pipe_write:
            self.inheritable.add(write_handle)
            ctypes.cast(
                write_pointer, ctypes.POINTER(ctypes.c_void_p)
            ).contents.value = write_handle
        return self.create_pipe_result

    def SetHandleInformation(self, handle: object, _mask: int, flags: int) -> int:
        value = self._handle_value(handle)
        if self.fail_set_handle_information:
            return 0
        if flags & windows_process._HANDLE_FLAG_INHERIT:
            self.inheritable.add(value)
        else:
            self.inheritable.discard(value)
        return 1

    def GetHandleInformation(self, handle: object, flags_pointer: object) -> int:
        value = self._handle_value(handle)
        if self.fail_get_handle_information:
            return 0
        flags = windows_process._HANDLE_FLAG_INHERIT if value in self.inheritable else 0
        ctypes.cast(flags_pointer, ctypes.POINTER(ctypes.c_uint32)).contents.value = flags
        return 1

    def GetFileType(self, handle: object) -> int:
        _ = self._handle_value(handle)
        return windows_appcontainer._FILE_TYPE_PIPE

    def InitializeProcThreadAttributeList(
        self,
        attribute_list: object,
        _count: int,
        _flags: int,
        size_pointer: object,
    ) -> int:
        ctypes.cast(size_pointer, ctypes.POINTER(ctypes.c_size_t)).contents.value = 128
        return int(attribute_list is not None)

    def UpdateProcThreadAttribute(
        self,
        _attribute_list: object,
        _flags: int,
        _attribute: int,
        _value: object,
        _size: int,
        _previous: object,
        _returned: object,
    ) -> int:
        return 1

    def DeleteProcThreadAttributeList(self, _attribute_list: object) -> None:
        return None

    def CreateProcessW(
        self,
        _application: object,
        _command_line: object,
        _process_attributes: object,
        _thread_attributes: object,
        inherit_handles: int,
        creation_flags: int,
        _environment: object,
        _cwd: object,
        _startup_info: object,
        process_info_pointer: object,
    ) -> int:
        self.events.append("create_process")
        self.created_flags = creation_flags
        if self.fail_create_process:
            return 0
        self.created_inherit_handles = bool(inherit_handles)
        info = ctypes.cast(
            process_info_pointer,
            ctypes.POINTER(windows_process._ProcessInformation),
        ).contents
        info.hProcess = 0x500
        info.hThread = 0 if self.incomplete_process_info else 0x501
        info.dwProcessId = 0 if self.incomplete_process_info else 1200
        info.dwThreadId = 1201
        return 1

    def ResumeThread(self, _thread: object) -> int:
        self.events.append("resume_thread")
        return self.resume_count

    def WaitForSingleObject(self, _handle: object, timeout: int) -> int:
        self.wait_timeouts.append(timeout)
        if self.wait_results:
            return self.wait_results.pop(0)
        return self.wait_result

    def GetExitCodeProcess(self, _handle: object, exit_code_pointer: object) -> int:
        if self.fail_get_exit_code:
            return 0
        ctypes.cast(
            exit_code_pointer, ctypes.POINTER(ctypes.c_uint32)
        ).contents.value = self.exit_code
        return 1

    def TerminateProcess(self, _handle: object, _exit_code: int) -> int:
        self.events.append("terminate_process")
        return 1

    def CloseHandle(self, handle: object) -> int:
        value = self._handle_value(handle)
        self.closed.append(value)
        return int(value not in self.close_failures)


class _FakeAdvapi32:
    def __init__(self, sid: _FakeSid) -> None:
        self.sid = sid
        self.sid_address = ctypes.addressof(sid)
        self.appcontainer_sid_address = self.sid_address
        self.appcontainer_size_query_succeeds = False
        self.appcontainer_required_size = ctypes.sizeof(
            windows_process._TokenAppContainerInformation
        )
        self.appcontainer_read_succeeds = True
        self.is_appcontainer = True
        self.open_token_result = 1
        self.token_handle = 0x777
        self.failed_information_classes: set[int] = set()
        self.integrity_size_query_succeeds = False
        self.integrity_required_size = ctypes.sizeof(windows_process._TokenMandatoryLabel)
        self.integrity_read_succeeds = True
        self.integrity_sid_address = self.sid_address
        self.null_subauthority_pointer = False

    @staticmethod
    def _handle_value(value: object) -> int:
        if isinstance(value, int):
            return value
        return int(ctypes.cast(value, ctypes.c_void_p).value or 0)

    def OpenProcessToken(
        self,
        _process: object,
        _access: int,
        token_pointer: object,
    ) -> int:
        ctypes.cast(
            token_pointer, ctypes.POINTER(ctypes.c_void_p)
        ).contents.value = self.token_handle
        return self.open_token_result

    def GetTokenInformation(
        self,
        _token: object,
        information_class: int,
        information: object,
        _size: int,
        returned_pointer: object,
    ) -> int:
        returned = ctypes.cast(returned_pointer, ctypes.POINTER(ctypes.c_uint32))
        if information_class in self.failed_information_classes:
            return 0
        if information_class == windows_process._TOKEN_IS_APPCONTAINER:
            ctypes.cast(information, ctypes.POINTER(ctypes.c_uint32)).contents.value = int(
                self.is_appcontainer
            )
            returned.contents.value = ctypes.sizeof(ctypes.c_uint32)
            return 1
        if information_class == windows_process._TOKEN_APPCONTAINER_SID:
            if not information:
                returned.contents.value = self.appcontainer_required_size
                return int(self.appcontainer_size_query_succeeds)
            if not self.appcontainer_read_succeeds:
                return 0
            value = ctypes.cast(
                information,
                ctypes.POINTER(windows_process._TokenAppContainerInformation),
            ).contents
            value.AppContainerSid = self.appcontainer_sid_address
            returned.contents.value = ctypes.sizeof(windows_process._TokenAppContainerInformation)
            return 1
        if information_class == windows_process._TOKEN_INTEGRITY_LEVEL:
            if not information:
                returned.contents.value = self.integrity_required_size
                return int(self.integrity_size_query_succeeds)
            if not self.integrity_read_succeeds:
                return 0
            value = ctypes.cast(
                information,
                ctypes.POINTER(windows_process._TokenMandatoryLabel),
            ).contents
            value.Label.Sid = self.integrity_sid_address
            returned.contents.value = ctypes.sizeof(windows_process._TokenMandatoryLabel)
            return 1
        return 0

    def EqualSid(self, left: object, right: object) -> int:
        return int(self._handle_value(left) == self._handle_value(right))

    def GetSidSubAuthorityCount(self, _sid: object) -> object:
        address = ctypes.addressof(self.sid) + _FakeSid.subauthority_count.offset
        return ctypes.cast(address, ctypes.POINTER(ctypes.c_ubyte))

    def GetSidSubAuthority(self, _sid: object, index: int) -> object:
        if self.null_subauthority_pointer or index != 0:
            return ctypes.POINTER(ctypes.c_uint32)()
        address = ctypes.addressof(self.sid) + _FakeSid.rid.offset
        return ctypes.cast(address, ctypes.POINTER(ctypes.c_uint32))


class _FakeProfile:
    def __init__(self, kernel32: _FakeKernel32, advapi32: _FakeAdvapi32) -> None:
        self._kernel32 = kernel32
        self._advapi32 = advapi32
        self._sid = advapi32.sid_address
        self._active_attribute_lists = 0
        self._local_data_folder = r"C:\Users\Test\AppData\Local\Packages\VoxRigor\AC"

    @property
    def sid(self) -> int:
        return self._sid

    def _acquire_sid(self) -> int:
        self._active_attribute_lists += 1
        return self.sid

    def _release_sid(self) -> None:
        self._active_attribute_lists -= 1

    def local_data_folder(self) -> str:
        return self._local_data_folder


class _FakeJob:
    def __init__(self, policy: IsolationPolicy, events: list[str]) -> None:
        self.policy = policy
        self.events = events
        self.closed = False
        self.assigned: int | None = None
        self.events.append("create_job")

    def assign_process_handle(self, process_handle: int) -> None:
        self.assigned = process_handle
        self.events.append("assign_job")

    def read_limits(self) -> WindowsJobLimits:
        return WindowsJobLimits(
            memory_bytes=self.policy.memory_bytes,
            process_count=self.policy.process_count,
            cpu_time_seconds=self.policy.cpu_time_seconds,
            kill_on_close=True,
        )

    def close(self) -> None:
        self.closed = True
        self.events.append("close_job")


def test_appcontainer_environment_injects_profile_local_and_temp_paths() -> None:
    profile = SimpleNamespace(
        local_data_folder=lambda: r"C:\Users\Test\Packages\VoxRigor\AC",
    )
    environment = windows_process._appcontainer_environment(
        cast(WindowsAppContainerProfile, profile),
        {"SystemRoot": r"C:\Windows", "PATH": r"C:\Windows\System32"},
    )
    assert environment["LOCALAPPDATA"] == r"C:\Users\Test\Packages\VoxRigor\AC"
    assert environment["TEMP"] == r"C:\Users\Test\Packages\VoxRigor\AC\Temp"
    assert environment["TMP"] == environment["TEMP"]
    assert environment["TMPDIR"] == environment["TEMP"]
    assert environment["SystemRoot"] == r"C:\Windows"
    assert windows_process._WINDOWS_JOB_LIMITS_VERIFIED_ENV not in environment


@pytest.mark.parametrize(
    "reserved",
    [
        "LOCALAPPDATA",
        "LocalAppData",
        "TEMP",
        "tmp",
        "TMP",
        "TMPDIR",
        windows_process._WINDOWS_JOB_LIMITS_VERIFIED_ENV,
    ],
)
def test_appcontainer_environment_rejects_caller_overrides(reserved: str) -> None:
    profile = SimpleNamespace(local_data_folder=lambda: r"C:\Profile")
    with pytest.raises(ValueError, match="reserved AppContainer"):
        windows_process._appcontainer_environment(
            cast(WindowsAppContainerProfile, profile),
            {reserved: r"C:\Outside"},
        )


def test_appcontainer_environment_uses_private_per_run_temp_directory() -> None:
    profile = SimpleNamespace(
        local_data_folder=lambda: r"C:\Users\Test\Packages\VoxRigor\AC",
    )
    private_temp = r"C:\Users\Test\Packages\VoxRigor\AC\run-123\temp"
    environment = windows_process._appcontainer_environment(
        cast(WindowsAppContainerProfile, profile),
        {
            "SystemRoot": r"C:\Windows",
            windows_process._WORKER_TEMP_DIRECTORY_ENV: private_temp,
        },
    )

    assert environment["TEMP"] == private_temp
    assert environment["TMP"] == private_temp
    assert environment["TMPDIR"] == private_temp
    assert windows_process._WORKER_TEMP_DIRECTORY_ENV not in environment


@pytest.mark.parametrize(
    "worker_temp",
    [r"relative\temp", r"\rooted\temp", r"C:drive-relative\temp"],
)
def test_appcontainer_environment_rejects_not_fully_qualified_worker_temp_directory(
    worker_temp: str,
) -> None:
    profile = SimpleNamespace(local_data_folder=lambda: r"C:\Profile")
    with pytest.raises(ValueError, match="fully qualified Windows path"):
        windows_process._appcontainer_environment(
            cast(WindowsAppContainerProfile, profile),
            {windows_process._WORKER_TEMP_DIRECTORY_ENV: worker_temp},
        )


def test_appcontainer_environment_rejects_duplicate_worker_temp_keys() -> None:
    profile = SimpleNamespace(local_data_folder=lambda: r"C:\Profile")
    with pytest.raises(ValueError, match="supplied only once"):
        windows_process._appcontainer_environment(
            cast(WindowsAppContainerProfile, profile),
            {
                windows_process._WORKER_TEMP_DIRECTORY_ENV: r"C:\Profile\run\temp",
                "voxrigor_worker_temp_dir": r"C:\Profile\other\temp",
            },
        )


def test_explicit_environment_block_is_sorted_and_double_terminated() -> None:
    block = windows_process._make_environment_block(
        {"SystemRoot": r"C:\Windows", "PATH": r"C:\Windows\System32"}
    )
    assert "".join(block) == ("PATH=C:\\Windows\\System32\x00SystemRoot=C:\\Windows\x00\x00")


def test_environment_block_enforces_windows_size_limit() -> None:
    with pytest.raises(ValueError, match="32,767-character limit"):
        windows_process._make_environment_block({"V": "x" * 32_767})


@pytest.mark.parametrize(
    "environment",
    [
        {"Path": "one", "PATH": "two"},
        {"BAD=NAME": "value"},
        {"PATH": "bad\x00value"},
        {1: "not a string"},  # type: ignore[dict-item]
    ],
)
def test_environment_block_rejects_ambiguous_or_invalid_entries(
    environment: dict[object, object],
) -> None:
    with pytest.raises(ValueError):
        windows_process._make_environment_block(cast(dict[str, str], environment))


def test_launcher_fails_closed_off_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(windows_process.os, "name", "posix")
    with pytest.raises(windows_process.WindowsAppContainerProcessError, match="only on Windows"):
        windows_process.WindowsAppContainerProcess(
            cast(WindowsAppContainerProfile, object()),
            (),
            cwd="",
            environment={},
        )


def test_suspended_launch_assigns_job_and_verifies_token_before_resume(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setattr(windows_process.os, "name", "nt")
    monkeypatch.setattr(windows_process.ctypes, "get_last_error", lambda: 122, raising=False)
    events: list[str] = []
    kernel32 = _FakeKernel32(events)
    sid = _FakeSid(1, 1, (ctypes.c_ubyte * 6)(0, 0, 0, 0, 0, 16), 0x1000)
    advapi32 = _FakeAdvapi32(sid)
    profile = _FakeProfile(kernel32, advapi32)
    policy = IsolationPolicy(memory_bytes=268_435_456, process_count=2, cpu_time_seconds=30)
    jobs: list[_FakeJob] = []

    def make_job(selected: IsolationPolicy) -> _FakeJob:
        job = _FakeJob(selected, events)
        jobs.append(job)
        return job

    monkeypatch.setattr(windows_process, "WindowsJobObject", make_job)
    monkeypatch.setattr(
        windows_process.WindowsAppContainerProcess,
        "_stream_from_handle",
        staticmethod(lambda _handle, *, write: io.BytesIO()),
    )
    captured_environment: dict[str, str] = {}
    make_environment_block = windows_process._make_environment_block

    def capture_environment(environment: Mapping[str, str]) -> Any:
        captured_environment.update(environment)
        return make_environment_block(environment)

    monkeypatch.setattr(
        windows_process,
        "_make_environment_block",
        capture_environment,
    )
    executable = tmp_path / "worker.exe"
    executable.write_bytes(b"test executable placeholder")

    process = windows_process.WindowsAppContainerProcess(
        cast(WindowsAppContainerProfile, profile),
        (str(executable), "--probe"),
        cwd=str(tmp_path),
        environment={"SystemRoot": r"C:\Windows"},
        policy=policy,
    )
    try:
        assert process.process_id == 1200
        assert process.job_limits.memory_bytes == policy.memory_bytes
        assert process.job_limits.process_count == policy.process_count
        assert kernel32.created_inherit_handles
        assert kernel32.created_flags & windows_process._CREATE_SUSPENDED
        assert events.index("create_process") < events.index("assign_job")
        assert events.index("assign_job") < events.index("resume_thread")
        assert jobs[0].assigned == 0x500
        assert captured_environment[windows_process._WINDOWS_JOB_LIMITS_VERIFIED_ENV] == "1"
        assert process.wait(timeout_seconds=10) == 0
    finally:
        process.close()

    assert jobs[0].closed
    assert profile._active_attribute_lists == 0
    assert {11, 14, 16}.issubset(set(kernel32.closed))
    assert all(handle not in kernel32.inheritable for handle in (12, 13, 15))


def test_worker_is_not_created_when_job_limit_readback_does_not_match(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setattr(windows_process.os, "name", "nt")
    events: list[str] = []
    kernel32 = _FakeKernel32(events)
    sid = _FakeSid(1, 1, (ctypes.c_ubyte * 6)(0, 0, 0, 0, 0, 16), 0x1000)
    advapi32 = _FakeAdvapi32(sid)
    profile = _FakeProfile(kernel32, advapi32)
    policy = IsolationPolicy(memory_bytes=268_435_456, process_count=2, cpu_time_seconds=30)

    class _MismatchedJob(_FakeJob):
        def read_limits(self) -> WindowsJobLimits:
            actual = super().read_limits()
            return WindowsJobLimits(
                memory_bytes=actual.memory_bytes,
                process_count=actual.process_count,
                cpu_time_seconds=actual.cpu_time_seconds + 1,
                kill_on_close=actual.kill_on_close,
            )

    monkeypatch.setattr(
        windows_process,
        "WindowsJobObject",
        lambda selected: _MismatchedJob(selected, events),
    )
    executable = tmp_path / "worker.exe"
    executable.write_bytes(b"test executable placeholder")

    with pytest.raises(
        windows_process.WindowsAppContainerProcessError,
        match="Job Object limits did not match",
    ):
        windows_process.WindowsAppContainerProcess(
            cast(WindowsAppContainerProfile, profile),
            (str(executable), "--probe"),
            cwd=str(tmp_path),
            environment={"SystemRoot": r"C:\Windows"},
            policy=policy,
        )

    assert "create_process" not in events
    assert "close_job" in events


@pytest.mark.parametrize("failure", ["not_appcontainer", "wrong_sid", "high_integrity"])
def test_worker_is_not_resumed_when_token_verification_fails(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    failure: str,
) -> None:
    monkeypatch.setattr(windows_process.os, "name", "nt")
    monkeypatch.setattr(windows_process.ctypes, "get_last_error", lambda: 122, raising=False)
    events: list[str] = []
    kernel32 = _FakeKernel32(events)
    sid = _FakeSid(1, 1, (ctypes.c_ubyte * 6)(0, 0, 0, 0, 0, 16), 0x1000)
    advapi32 = _FakeAdvapi32(sid)
    if failure == "not_appcontainer":
        advapi32.is_appcontainer = False
    elif failure == "wrong_sid":
        advapi32.appcontainer_sid_address += 16
    else:
        sid.rid = 0x2000
    profile = _FakeProfile(kernel32, advapi32)
    monkeypatch.setattr(
        windows_process,
        "WindowsJobObject",
        lambda policy: _FakeJob(policy, events),
    )
    executable = tmp_path / "worker.exe"
    executable.write_bytes(b"test executable placeholder")

    with pytest.raises(windows_process.WindowsAppContainerProcessError):
        windows_process.WindowsAppContainerProcess(
            cast(WindowsAppContainerProfile, profile),
            (str(executable), "--probe"),
            cwd=str(tmp_path),
            environment={"SystemRoot": r"C:\\Windows"},
        )

    assert "create_process" in events
    assert "assign_job" in events
    assert "resume_thread" not in events
    assert "close_job" in events


def test_worker_is_terminated_if_resume_does_not_release_exactly_one_suspend(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setattr(windows_process.os, "name", "nt")
    monkeypatch.setattr(windows_process.ctypes, "get_last_error", lambda: 122, raising=False)
    events: list[str] = []
    kernel32 = _FakeKernel32(events)
    kernel32.resume_count = 0
    sid = _FakeSid(1, 1, (ctypes.c_ubyte * 6)(0, 0, 0, 0, 0, 16), 0x1000)
    advapi32 = _FakeAdvapi32(sid)
    profile = _FakeProfile(kernel32, advapi32)
    monkeypatch.setattr(
        windows_process,
        "WindowsJobObject",
        lambda policy: _FakeJob(policy, events),
    )
    executable = tmp_path / "worker.exe"
    executable.write_bytes(b"test executable placeholder")

    with pytest.raises(windows_process.WindowsAppContainerProcessError, match="suspend count"):
        windows_process.WindowsAppContainerProcess(
            cast(WindowsAppContainerProfile, profile),
            (str(executable), "--probe"),
            cwd=str(tmp_path),
            environment={"SystemRoot": r"C:\\Windows"},
        )

    assert events.index("assign_job") < events.index("resume_thread")
    assert "close_job" in events


class _FakeApiFunction:
    def __init__(self) -> None:
        self.argtypes: list[object] | None = None
        self.restype: object | None = None


def _token_probe() -> tuple[_FakeKernel32, _FakeAdvapi32, _FakeProfile]:
    events: list[str] = []
    kernel32 = _FakeKernel32(events)
    sid = _FakeSid(1, 1, (ctypes.c_ubyte * 6)(0, 0, 0, 0, 0, 16), 0x1000)
    advapi32 = _FakeAdvapi32(sid)
    return kernel32, advapi32, _FakeProfile(kernel32, advapi32)


def _bare_process(
    kernel32: _FakeKernel32,
    policy: IsolationPolicy | None = None,
) -> tuple[windows_process.WindowsAppContainerProcess, _FakeJob]:
    selected = policy or IsolationPolicy()
    events: list[str] = []
    process = windows_process.WindowsAppContainerProcess.__new__(
        windows_process.WindowsAppContainerProcess
    )
    fake_job = _FakeJob(selected, events)
    process._policy = selected
    process._kernel32 = kernel32
    process._job = cast(Any, fake_job)
    process._process_handle = 0x500
    process._process_id = 1200
    process._exit_code = None
    process._closed = False
    process.stdin = None
    process.stdout = None
    process.stderr = None
    return process, fake_job


def test_configure_process_api_signatures_and_skip_plain_python_callables() -> None:
    names = [
        "SetHandleInformation",
        "CreateProcessW",
        "ResumeThread",
        "WaitForSingleObject",
        "GetExitCodeProcess",
        "TerminateProcess",
        "OpenProcessToken",
        "GetTokenInformation",
        "GetSidSubAuthorityCount",
        "GetSidSubAuthority",
    ]
    kernel32 = SimpleNamespace(**{name: _FakeApiFunction() for name in names[:6]})
    advapi32 = SimpleNamespace(**{name: _FakeApiFunction() for name in names[6:]})
    windows_process._configure_process_apis(kernel32, advapi32)
    assert kernel32.CreateProcessW.argtypes is not None
    assert kernel32.CreateProcessW.restype is ctypes.c_int
    assert advapi32.GetTokenInformation.argtypes is not None
    windows_process._set_api_signature(
        SimpleNamespace(plain_callable=lambda: None),
        "plain_callable",
        [],
        None,
    )


def test_win32_error_includes_the_last_error_code(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(windows_process.ctypes, "get_last_error", lambda: 5, raising=False)
    error = windows_process._win32_error("Probe")
    assert "Win32 error 5" in str(error)


def test_environment_builder_requires_a_mapping() -> None:
    with pytest.raises(TypeError, match="explicit mapping"):
        windows_process._make_environment_block(None)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("command_kind", "path_kind", "message"),
    [
        ("string", "valid", "command"),
        ("empty", "valid", "command"),
        ("relative", "valid", "absolute executable"),
        ("missing", "valid", "existing absolute executable"),
        ("valid", "relative-cwd", "cwd"),
        ("too-long", "valid", "32,767-character limit"),
    ],
)
def test_launcher_rejects_invalid_command_and_paths(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    command_kind: str,
    path_kind: str,
    message: str,
) -> None:
    monkeypatch.setattr(windows_process.os, "name", "nt")
    executable = tmp_path / "worker.exe"
    executable.write_bytes(b"placeholder")
    if command_kind == "string":
        command: object = str(executable)
    elif command_kind == "empty":
        command = ()
    elif command_kind == "relative":
        command = ("worker.exe",)
    elif command_kind == "missing":
        command = (str(tmp_path / "missing.exe"),)
    elif command_kind == "too-long":
        command = (str(executable), "x" * 32_768)
    else:
        command = (str(executable),)
    cwd = "relative" if path_kind == "relative-cwd" else str(tmp_path)
    with pytest.raises(ValueError, match=message):
        windows_process.WindowsAppContainerProcess(
            cast(WindowsAppContainerProfile, object()),
            cast(tuple[str, ...], command),
            cwd=cwd,
            environment={},
        )


@pytest.mark.parametrize(
    "failure",
    [
        "open-failed",
        "null-token",
        "appcontainer-query",
        "sid-query",
        "sid-size-query-success",
        "sid-size-too-small",
        "sid-size-query-wrong-error",
        "size-query-success",
        "size-query-wrong-error",
        "size-too-small",
        "integrity-read",
        "null-integrity-sid",
        "malformed-integrity-sid",
        "null-subauthority",
        "token-close",
    ],
)
def test_token_verification_fails_closed_on_win32_api_errors(
    monkeypatch: pytest.MonkeyPatch,
    failure: str,
) -> None:
    monkeypatch.setattr(windows_process.ctypes, "get_last_error", lambda: 122, raising=False)
    kernel32, advapi32, profile = _token_probe()
    if failure == "open-failed":
        advapi32.open_token_result = 0
    elif failure == "null-token":
        advapi32.token_handle = 0
    elif failure == "appcontainer-query":
        advapi32.failed_information_classes.add(windows_process._TOKEN_IS_APPCONTAINER)
    elif failure == "sid-query":
        advapi32.failed_information_classes.add(windows_process._TOKEN_APPCONTAINER_SID)
    elif failure == "sid-size-query-success":
        advapi32.appcontainer_size_query_succeeds = True
    elif failure == "sid-size-too-small":
        advapi32.appcontainer_required_size = 1
    elif failure == "sid-size-query-wrong-error":
        monkeypatch.setattr(
            windows_process.ctypes,
            "get_last_error",
            lambda: 5,
            raising=False,
        )
    elif failure == "size-query-success":
        advapi32.integrity_size_query_succeeds = True
    elif failure == "size-query-wrong-error":
        monkeypatch.setattr(
            windows_process.ctypes,
            "get_last_error",
            lambda: 5,
            raising=False,
        )
    elif failure == "size-too-small":
        advapi32.integrity_required_size = 1
    elif failure == "integrity-read":
        advapi32.integrity_read_succeeds = False
    elif failure == "null-integrity-sid":
        advapi32.integrity_sid_address = 0
    elif failure == "malformed-integrity-sid":
        advapi32.sid.subauthority_count = 0
    elif failure == "null-subauthority":
        advapi32.null_subauthority_pointer = True
    elif failure == "token-close":
        kernel32.close_failures.add(advapi32.token_handle)

    with pytest.raises(windows_process.WindowsAppContainerProcessError):
        windows_process._verify_appcontainer_token(
            0x500,
            cast(WindowsAppContainerProfile, profile),
            kernel32,
            advapi32,
        )


def test_token_verification_rejects_null_subauthority_rid(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(windows_process.ctypes, "get_last_error", lambda: 122, raising=False)
    kernel32, advapi32, profile = _token_probe()
    monkeypatch.setattr(
        advapi32,
        "GetSidSubAuthority",
        lambda _sid, _index: ctypes.POINTER(ctypes.c_uint32)(),
    )
    with pytest.raises(windows_process.WindowsAppContainerProcessError, match="Low Integrity"):
        windows_process._verify_appcontainer_token(
            0x500,
            cast(WindowsAppContainerProfile, profile),
            kernel32,
            advapi32,
        )


def test_pipe_creation_failure_closes_any_partial_handles(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(windows_process.ctypes, "get_last_error", lambda: 6, raising=False)
    kernel32 = _FakeKernel32([])
    kernel32.create_pipe_result = 0
    worker = windows_process.WindowsAppContainerProcess.__new__(
        windows_process.WindowsAppContainerProcess
    )
    worker._kernel32 = kernel32
    with pytest.raises(windows_process.WindowsAppContainerProcessError, match="CreatePipe"):
        worker._create_pipe(windows_process._SecurityAttributes())
    assert {11, 12}.issubset(set(kernel32.closed))


def test_pipe_creation_rejects_and_closes_a_null_handle() -> None:
    kernel32 = _FakeKernel32([])
    kernel32.null_pipe_write = True
    worker = windows_process.WindowsAppContainerProcess.__new__(
        windows_process.WindowsAppContainerProcess
    )
    worker._kernel32 = kernel32
    with pytest.raises(windows_process.WindowsAppContainerProcessError, match="null pipe"):
        worker._create_pipe(windows_process._SecurityAttributes())
    assert 11 in kernel32.closed


def test_raw_pipe_close_errors_are_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(windows_process.ctypes, "get_last_error", lambda: 6, raising=False)
    kernel32 = _FakeKernel32([])
    kernel32.close_failures.add(77)
    worker = windows_process.WindowsAppContainerProcess.__new__(
        windows_process.WindowsAppContainerProcess
    )
    worker._kernel32 = kernel32
    with pytest.raises(windows_process.WindowsAppContainerProcessError, match="CloseHandle"):
        worker._close_raw_handle(77)


@pytest.mark.parametrize("write", [True, False])
def test_stream_from_windows_handle_wraps_binary_descriptors(
    monkeypatch: pytest.MonkeyPatch,
    write: bool,
) -> None:
    read_fd, write_fd = os.pipe()
    fake_msvcrt = cast(Any, types.ModuleType("msvcrt"))
    if write:
        fake_msvcrt.open_osfhandle = lambda _handle, _flags: write_fd
    else:
        os.write(write_fd, b"worker-output")
        os.close(write_fd)
        fake_msvcrt.open_osfhandle = lambda _handle, _flags: read_fd
    monkeypatch.setitem(sys.modules, "msvcrt", fake_msvcrt)
    stream = windows_process.WindowsAppContainerProcess._stream_from_handle(
        1234,
        write=write,
    )
    if write:
        stream.write(b"host-input")
        assert os.read(read_fd, 10) == b"host-input"
    else:
        assert stream.read() == b"worker-output"
    stream.close()
    if write:
        os.close(read_fd)


@pytest.mark.parametrize(
    "timeout",
    [0, True, -1, float("nan"), float("inf")],
)
def test_wait_rejects_invalid_timeout_values(timeout: object) -> None:
    kernel32 = _FakeKernel32([])
    process, _job = _bare_process(kernel32)
    with pytest.raises(ValueError, match="finite positive"):
        process.wait(cast(float, timeout))


def test_wait_rejects_closed_process_and_job_limits_after_close() -> None:
    process, _job = _bare_process(_FakeKernel32([]))
    process._process_handle = None
    with pytest.raises(windows_process.WindowsAppContainerProcessError, match="closed"):
        process.wait()
    process._job = None
    with pytest.raises(windows_process.WindowsAppContainerProcessError, match="Job Object"):
        _ = process.job_limits


@pytest.mark.parametrize(
    "status",
    [
        windows_process._WAIT_FAILED,
        0xDEADBEEF,
    ],
)
def test_wait_reports_failed_or_unexpected_wait_status(
    status: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(windows_process.ctypes, "get_last_error", lambda: 6, raising=False)
    kernel32 = _FakeKernel32([])
    kernel32.wait_result = status
    process, _job = _bare_process(kernel32)
    with pytest.raises(windows_process.WindowsAppContainerProcessError):
        process.wait(timeout_seconds=1)


def test_wait_reports_exit_code_api_failure_and_still_active(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(windows_process.ctypes, "get_last_error", lambda: 6, raising=False)
    kernel32 = _FakeKernel32([])
    kernel32.fail_get_exit_code = True
    process, _job = _bare_process(kernel32)
    with pytest.raises(windows_process.WindowsAppContainerProcessError, match="GetExitCodeProcess"):
        process.wait(timeout_seconds=1)

    kernel32 = _FakeKernel32([])
    kernel32.exit_code = windows_process._STILL_ACTIVE
    process, _job = _bare_process(kernel32)
    with pytest.raises(windows_process.WindowsAppContainerProcessError, match="remained active"):
        process.wait(timeout_seconds=1)


def test_wait_timeout_closes_job_and_respects_wall_time_policy() -> None:
    policy = IsolationPolicy(wall_time_seconds=1)
    kernel32 = _FakeKernel32([])
    kernel32.wait_results = [
        windows_process._WAIT_TIMEOUT,
        windows_process._WAIT_OBJECT_0,
    ]
    process, job = _bare_process(kernel32, policy)
    with pytest.raises(TimeoutError, match="wall-clock deadline"):
        process.wait(timeout_seconds=30)
    assert job.closed
    assert kernel32.wait_timeouts[0] == 1000


def test_terminate_reports_if_job_close_does_not_stop_worker() -> None:
    kernel32 = _FakeKernel32([])
    kernel32.wait_result = windows_process._WAIT_TIMEOUT
    process, job = _bare_process(kernel32)
    with pytest.raises(windows_process.WindowsAppContainerProcessError, match="did not stop"):
        process.terminate()
    assert job.closed


def test_close_aggregates_pipe_and_termination_errors() -> None:
    class BrokenStream:
        def close(self) -> None:
            raise OSError("simulated pipe close failure")

    process, job = _bare_process(_FakeKernel32([]))
    process.stdin = BrokenStream()  # type: ignore[assignment]
    process.stdout = BrokenStream()  # type: ignore[assignment]
    process.stderr = BrokenStream()  # type: ignore[assignment]

    def fail_termination() -> None:
        raise RuntimeError("simulated job termination failure")

    process.terminate = fail_termination  # type: ignore[method-assign]
    with pytest.raises(windows_process.WindowsAppContainerProcessError, match="cleanup"):
        process.close()
    assert not process._closed
    assert process.stdin is not None
    assert process.stdout is not None
    assert process.stderr is not None
    assert not job.closed


def test_context_manager_exit_closes_worker() -> None:
    process, job = _bare_process(_FakeKernel32([]))
    process._process_handle = None
    process._job = None
    process._closed = False
    with process:
        assert process.process_id == 1200
    assert process._closed
    assert job.closed is False


@pytest.mark.skipif(os.name != "nt", reason="Native AppContainer process test requires Windows")
def test_native_appcontainer_process_runs_with_restricted_token_and_pipe_io() -> None:
    system_root = os.environ["SYSTEMROOT"]
    system32 = os.path.join(system_root, "System32")
    whoami = os.path.join(system32, "whoami.exe")
    profile = WindowsAppContainerProfile(f"VoxRigor-Launch-{uuid.uuid4().hex[:12]}")
    process: windows_process.WindowsAppContainerProcess | None = None
    try:
        appcontainer_temp = os.path.join(profile.local_data_folder(), "Temp")
        os.makedirs(appcontainer_temp, exist_ok=True)
        process = windows_process.WindowsAppContainerProcess(
            profile,
            (whoami,),
            cwd=system32,
            environment={
                "SystemRoot": system_root,
                "WINDIR": system_root,
                "PATH": system32,
            },
            policy=IsolationPolicy(
                wall_time_seconds=30,
                cpu_time_seconds=20,
                memory_bytes=268_435_456,
                process_count=2,
            ),
        )
        assert process.process_id > 0
        assert process.wait(timeout_seconds=15) == 0
        assert process.stdout is not None
        assert process.stdout.read()
        assert process.stderr is not None
        assert process.stderr.read() == b""
        assert process.job_limits.kill_on_close is True
    finally:
        if process is not None:
            process.close()
        profile.close()
        profile.delete_profile()
