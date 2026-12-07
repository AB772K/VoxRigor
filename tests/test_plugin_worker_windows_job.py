from __future__ import annotations

import os
import subprocess
import sys

import pytest

from voxrigor.plugin_worker.isolation import IsolationPolicy
from voxrigor.plugin_worker.windows_job import WindowsJobObject, WindowsJobObjectError


def test_windows_job_objects_fail_closed_on_non_windows_hosts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(os, "name", "posix")
    with pytest.raises(WindowsJobObjectError, match="only on Windows"):
        WindowsJobObject(IsolationPolicy())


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
