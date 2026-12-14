from __future__ import annotations

import ctypes
import io
import os
import uuid
from pathlib import Path
from typing import cast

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
            ctypes.cast(write_pointer, ctypes.POINTER(ctypes.c_void_p)).contents.value = write_handle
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
        ctypes.cast(exit_code_pointer, ctypes.POINTER(ctypes.c_uint32)).contents.value = self.exit_code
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
        ctypes.cast(token_pointer, ctypes.POINTER(ctypes.c_void_p)).contents.value = self.token_handle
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

    @property
    def sid(self) -> int:
        return self._sid

    def _acquire_sid(self) -> int:
        self._active_attribute_lists += 1
        return self.sid

    def _release_sid(self) -> None:
        self._active_attribute_lists -= 1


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
        assert process.wait(timeout_seconds=10) == 0
    finally:
        process.close()

    assert jobs[0].closed
    assert profile._active_attribute_lists == 0
    assert {11, 14, 16}.issubset(set(kernel32.closed))
    assert all(handle not in kernel32.inheritable for handle in (12, 13, 15))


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


@pytest.mark.skipif(os.name != "nt", reason="Native AppContainer process test requires Windows")
def test_native_appcontainer_process_runs_with_restricted_token_and_pipe_io() -> None:
    system_root = os.environ["SYSTEMROOT"]
    system32 = os.path.join(system_root, "System32")
    whoami = os.path.join(system32, "whoami.exe")
    profile = WindowsAppContainerProfile(f"VoxRigor-Launch-{uuid.uuid4().hex[:12]}")
    process: windows_process.WindowsAppContainerProcess | None = None
    try:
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
