from __future__ import annotations

import ctypes
import os
import subprocess
import sys
from types import SimpleNamespace

import pytest

from voxrigor.plugin_worker import windows_job
from voxrigor.plugin_worker.isolation import IsolationPolicy
from voxrigor.plugin_worker.windows_job import WindowsJobObject, WindowsJobObjectError


class _FakeKernel32:
    """Small in-memory Win32 API model for platform-independent contract tests."""

    def __init__(
        self,
        *,
        memory_delta: int = 0,
        process_count_delta: int = 0,
        cpu_ticks_delta: int = 0,
        missing_flags: int = 0,
        create_handle: int = 0x1234,
        set_success: bool = True,
        query_success: bool = True,
        query_fail_on_call: int | None = None,
        assign_success: bool = True,
        is_process_query_success: bool = True,
        close_success: bool = True,
    ) -> None:
        self.memory_delta = memory_delta
        self.process_count_delta = process_count_delta
        self.cpu_ticks_delta = cpu_ticks_delta
        self.missing_flags = missing_flags
        self.create_handle = create_handle
        self.set_success = set_success
        self.query_success = query_success
        self.query_fail_on_call = query_fail_on_call
        self.assign_success = assign_success
        self.is_process_query_success = is_process_query_success
        self.close_success = close_success
        self.closed_handles: list[int] = []
        self.assigned_processes: set[int] = set()
        self.query_calls = 0
        self.memory_bytes = 0
        self.process_count = 0
        self.cpu_ticks = 0
        self.limit_flags = 0

    @staticmethod
    def _handle_value(handle: object) -> int:
        return int(ctypes.cast(handle, ctypes.c_void_p).value or 0)

    def CreateJobObjectW(self, _attributes: object, _name: object) -> int:
        return self.create_handle

    def SetInformationJobObject(
        self,
        _handle: object,
        _information_class: int,
        information_pointer: object,
        _information_length: int,
    ) -> int:
        if not self.set_success:
            return 0
        information = ctypes.cast(
            information_pointer,
            ctypes.POINTER(windows_job._ExtendedLimitInformation),
        ).contents
        self.memory_bytes = int(information.JobMemoryLimit)
        self.process_count = int(information.BasicLimitInformation.ActiveProcessLimit)
        self.cpu_ticks = int(information.BasicLimitInformation.PerJobUserTimeLimit)
        self.limit_flags = int(information.BasicLimitInformation.LimitFlags)
        return 1

    def QueryInformationJobObject(
        self,
        _handle: object,
        _information_class: int,
        information_pointer: object,
        _information_length: int,
        returned_pointer: object,
    ) -> int:
        self.query_calls += 1
        if not self.query_success or self.query_calls == self.query_fail_on_call:
            return 0
        information = ctypes.cast(
            information_pointer,
            ctypes.POINTER(windows_job._ExtendedLimitInformation),
        ).contents
        information.JobMemoryLimit = self.memory_bytes + self.memory_delta
        information.BasicLimitInformation.ActiveProcessLimit = (
            self.process_count + self.process_count_delta
        )
        information.BasicLimitInformation.PerJobUserTimeLimit = (
            self.cpu_ticks + self.cpu_ticks_delta
        )
        information.BasicLimitInformation.LimitFlags = self.limit_flags & ~self.missing_flags
        ctypes.cast(
            returned_pointer, ctypes.POINTER(ctypes.c_uint32)
        ).contents.value = ctypes.sizeof(windows_job._ExtendedLimitInformation)
        return 1

    def AssignProcessToJobObject(self, _job_handle: object, process_handle: object) -> int:
        if not self.assign_success:
            return 0
        self.assigned_processes.add(self._handle_value(process_handle))
        return 1

    def IsProcessInJob(
        self,
        process_handle: object,
        _job_handle: object,
        assigned_pointer: object,
    ) -> int:
        if not self.is_process_query_success:
            return 0
        process_id = self._handle_value(process_handle)
        ctypes.cast(assigned_pointer, ctypes.POINTER(ctypes.c_int)).contents.value = int(
            process_id in self.assigned_processes
        )
        return 1

    def CloseHandle(self, handle: object) -> int:
        if not self.close_success:
            return 0
        self.closed_handles.append(self._handle_value(handle))
        return 1


def _fake_job(
    monkeypatch: pytest.MonkeyPatch,
    kernel32: _FakeKernel32 | None = None,
    policy: IsolationPolicy | None = None,
) -> tuple[WindowsJobObject, _FakeKernel32]:
    selected_kernel = kernel32 or _FakeKernel32()
    monkeypatch.setattr(windows_job, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr(windows_job, "_load_kernel32", lambda: selected_kernel)
    return WindowsJobObject(policy), selected_kernel


def test_windows_job_objects_fail_closed_on_non_windows_hosts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(windows_job, "os", SimpleNamespace(name="posix"))
    with pytest.raises(WindowsJobObjectError, match="only on Windows"):
        WindowsJobObject(IsolationPolicy())


def test_kernel32_loader_fails_closed_on_non_windows_hosts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(windows_job, "os", SimpleNamespace(name="posix"))
    with pytest.raises(WindowsJobObjectError, match="only on Windows"):
        windows_job._load_kernel32()


def test_kernel32_loader_rejects_an_unavailable_windows_loader(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(windows_job, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr(windows_job.ctypes, "WinDLL", None, raising=False)
    with pytest.raises(WindowsJobObjectError, match="loader is unavailable"):
        windows_job._load_kernel32()


def test_fake_job_object_applies_reads_assigns_and_closes_limits(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    policy = IsolationPolicy(
        memory_bytes=536_870_912,
        process_count=3,
        cpu_time_seconds=47,
    )
    job, kernel32 = _fake_job(monkeypatch, policy=policy)
    with job:
        assert job.handle == 0x1234
        limits = job.read_limits()
        assert limits.memory_bytes == policy.memory_bytes
        assert limits.process_count == policy.process_count
        assert limits.cpu_time_seconds == policy.cpu_time_seconds
        assert limits.kill_on_close
        assert (
            job.verify_limits(
                memory_bytes=policy.memory_bytes,
                process_count=policy.process_count,
                cpu_time_seconds=policy.cpu_time_seconds,
            )
            == limits
        )
        job.assign_process_handle(0x5678)
        assert job.is_process_assigned(0x5678)
        assert not job.is_process_assigned(0x9999)
    assert kernel32.closed_handles == [0x1234]
    job.close()
    with pytest.raises(WindowsJobObjectError, match="already been closed"):
        _ = job.handle


def test_job_object_closes_handle_when_kernel_readback_does_not_match(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    kernel32 = _FakeKernel32(memory_delta=4096)
    with pytest.raises(WindowsJobObjectError, match="did not match"):
        _fake_job(monkeypatch, kernel32=kernel32)
    assert kernel32.closed_handles == [0x1234]

    kernel32 = _FakeKernel32(query_fail_on_call=2)
    with pytest.raises(WindowsJobObjectError, match="QueryInformationJobObject"):
        _fake_job(monkeypatch, kernel32=kernel32)
    assert kernel32.closed_handles == [0x1234]


def test_job_object_rejects_each_resource_limit_mismatch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mismatch_cases = (
        _FakeKernel32(process_count_delta=1),
        _FakeKernel32(cpu_ticks_delta=10_000_000),
        _FakeKernel32(missing_flags=windows_job._JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE),
    )
    for kernel32 in mismatch_cases:
        with pytest.raises(WindowsJobObjectError, match="did not match"):
            _fake_job(monkeypatch, kernel32=kernel32)
        assert kernel32.closed_handles == [0x1234]


def test_job_object_rejects_missing_required_limit_flags(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    kernel32 = _FakeKernel32(missing_flags=windows_job._JOB_OBJECT_LIMIT_JOB_MEMORY)
    with pytest.raises(WindowsJobObjectError, match="missing one or more required"):
        _fake_job(monkeypatch, kernel32=kernel32)
    assert kernel32.closed_handles == [0x1234]


@pytest.mark.parametrize("process_handle", [0, -1])
def test_job_object_rejects_invalid_process_handles(
    monkeypatch: pytest.MonkeyPatch,
    process_handle: int,
) -> None:
    job, kernel32 = _fake_job(monkeypatch)
    with pytest.raises(ValueError, match="valid non-zero"):
        job.assign_process_handle(process_handle)
    with pytest.raises(ValueError, match="valid non-zero"):
        job.is_process_assigned(process_handle)
    job.close()
    assert kernel32.closed_handles == [0x1234]


def test_job_object_verifies_process_membership_after_assignment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    kernel32 = _FakeKernel32()
    job, _ = _fake_job(monkeypatch, kernel32=kernel32)
    kernel32.IsProcessInJob = lambda *_args: 1  # type: ignore[method-assign]
    with pytest.raises(WindowsJobObjectError, match="not retained"):
        job.assign_process_handle(0x5678)
    job.close()


def test_job_object_surfaces_native_api_failures_and_closes_created_handle(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    kernel32 = _FakeKernel32(set_success=False)
    with pytest.raises(WindowsJobObjectError, match="SetInformationJobObject"):
        _fake_job(monkeypatch, kernel32=kernel32)
    assert kernel32.closed_handles == [0x1234]

    kernel32 = _FakeKernel32(query_success=False)
    with pytest.raises(WindowsJobObjectError, match="QueryInformationJobObject"):
        _fake_job(monkeypatch, kernel32=kernel32)
    assert kernel32.closed_handles == [0x1234]


def test_job_object_surfaces_assignment_and_membership_api_failures(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    kernel32 = _FakeKernel32(assign_success=False)
    job, _ = _fake_job(monkeypatch, kernel32=kernel32)
    with pytest.raises(WindowsJobObjectError, match="AssignProcessToJobObject"):
        job.assign_process_handle(0x5678)
    job.close()

    kernel32 = _FakeKernel32(is_process_query_success=False)
    job, _ = _fake_job(monkeypatch, kernel32=kernel32)
    with pytest.raises(WindowsJobObjectError, match="IsProcessInJob"):
        job.is_process_assigned(0x5678)
    job.close()


def test_job_object_creation_and_close_failures_are_visible(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with pytest.raises(WindowsJobObjectError, match="CreateJobObjectW"):
        _fake_job(monkeypatch, kernel32=_FakeKernel32(create_handle=0))

    kernel32 = _FakeKernel32(close_success=False)
    job, _ = _fake_job(monkeypatch, kernel32=kernel32)
    with pytest.raises(WindowsJobObjectError, match="CloseHandle"):
        job.close()
    assert job.handle == 0x1234


@pytest.mark.skipif(os.name != "nt", reason="Native Job Object test requires Windows")
def test_job_object_limits_are_read_back_from_kernel() -> None:
    policy = IsolationPolicy(
        memory_bytes=536_870_912,
        process_count=3,
        cpu_time_seconds=47,
    )
    with WindowsJobObject(policy) as job:
        assert job.read_limits().memory_bytes == policy.memory_bytes
        assert job.read_limits().process_count == policy.process_count
        assert job.read_limits().cpu_time_seconds == policy.cpu_time_seconds
        assert job.read_limits().kill_on_close


@pytest.mark.skipif(os.name != "nt", reason="Native Job Object test requires Windows")
def test_job_object_assignment_and_kill_on_close() -> None:
    job = WindowsJobObject(
        IsolationPolicy(memory_bytes=536_870_912, process_count=3, cpu_time_seconds=60)
    )
    child = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(60)"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    try:
        process_handle = int(child._handle)
        job.assign_process_handle(process_handle)
        assert job.is_process_assigned(process_handle)
        job.close()
        child.wait(timeout=10)
        assert child.poll() is not None
    finally:
        job.close()
        if child.poll() is None:
            child.kill()
            child.wait(timeout=10)
