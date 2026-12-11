from __future__ import annotations

import ctypes
import json
import os
import socket
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

from voxrigor.plugin_worker import windows_process
from voxrigor.plugin_worker.isolation import IsolationPolicy
from voxrigor.plugin_worker.windows_appcontainer import WindowsAppContainerProfile
from voxrigor.plugin_worker.windows_process import (
    WindowsAppContainerProcess,
    WindowsWorkerProcessError,
    WindowsWorkerStagingArea,
)


def test_windows_worker_helpers_fail_closed_on_non_windows_hosts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(windows_process, "os", SimpleNamespace(name="posix"))
    with pytest.raises(WindowsWorkerProcessError, match="only on Windows"):
        WindowsWorkerStagingArea()
    with pytest.raises(WindowsWorkerProcessError, match="only on Windows"):
        WindowsAppContainerProcess(
            object(),  # type: ignore[arg-type]
            Path("python.exe"),
            (),
            working_directory=Path("."),
        )


def test_staging_area_rejects_path_traversal_and_cleans_up(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    root = tmp_path / "worker-stage"
    root.mkdir()
    monkeypatch.setattr(windows_process, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr(windows_process.tempfile, "mkdtemp", lambda **_kwargs: str(root))

    staging = WindowsWorkerStagingArea()
    with pytest.raises(ValueError, match="traversal"):
        staging.write_file("../outside.txt", b"blocked")
    with pytest.raises(ValueError, match="POSIX relative path"):
        staging.write_file("nested\\outside.txt", b"blocked")

    staged = staging.write_file("inputs/probe.txt", b"staged")
    assert staged.read_bytes() == b"staged"
    assert staged.is_relative_to(root)
    staging.close()
    assert not root.exists()


@pytest.mark.skipif(os.name != "nt", reason="Native AppContainer process probe requires Windows")
def test_native_appcontainer_process_denies_host_file_and_network_and_kills_descendants(
    tmp_path: Path,
) -> None:
    profile_name = f"VoxRigor-Worker-{uuid4().hex[:18]}"
    profile = WindowsAppContainerProfile(profile_name)
    host_secret = tmp_path / "host-only-secret.txt"
    host_secret.write_text("host-secret-must-not-be-readable", encoding="utf-8")
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    port = int(listener.getsockname()[1])
    process: WindowsAppContainerProcess | None = None
    child_handle: int | None = None

    try:
        with WindowsWorkerStagingArea() as staging:
            executable = staging.stage_python_runtime()
            script = (
                "import json, socket, subprocess, sys\n"
                f"secret = {str(host_secret)!r}\n"
                "try:\n"
                "    open(secret, encoding='utf-8').read()\n"
                "    file_denied = False\n"
                "except OSError:\n"
                "    file_denied = True\n"
                "try:\n"
                f"    socket.create_connection(('127.0.0.1', {port}), timeout=1).close()\n"
                "    network_denied = False\n"
                "except OSError:\n"
                "    network_denied = True\n"
                "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'], "
                "stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)\n"
                "print(json.dumps({'file_denied': file_denied, "
                "'network_denied': network_denied, 'child_pid': child.pid}), flush=True)\n"
            )
            staging.write_file("appcontainer_probe.py", script.encode("utf-8"))
            staging.grant_read_execute(profile)

            process = WindowsAppContainerProcess(
                profile,
                executable,
                ("appcontainer_probe.py",),
                working_directory=staging.root,
                policy=IsolationPolicy(
                    memory_bytes=536_870_912,
                    process_count=4,
                    cpu_time_seconds=30,
                    wall_time_seconds=30,
                ),
            )
            assert process.stdin is not None
            process.stdin.close()
            exit_code = process.wait(15)
            assert exit_code == 0
            assert process.stdout is not None
            output = process.stdout.readline()
            result = json.loads(output.decode("utf-8"))
            assert result["file_denied"] is True
            assert result["network_denied"] is True
            child_pid = int(result["child_pid"])

            kernel32 = profile._kernel32
            kernel32.OpenProcess.argtypes = [
                ctypes.c_uint32,
                ctypes.c_int,
                ctypes.c_uint32,
            ]
            kernel32.OpenProcess.restype = ctypes.c_void_p
            raw_child = kernel32.OpenProcess(0x00100000, 0, child_pid)
            assert raw_child, "The worker child process should still be alive before job close"
            child_handle = int(raw_child)

            process.close()
            process = None
            assert kernel32.WaitForSingleObject(ctypes.c_void_p(child_handle), 5000) == 0
            kernel32.CloseHandle(ctypes.c_void_p(child_handle))
            child_handle = None
    finally:
        listener.close()
        if process is not None:
            process.close()
        if child_handle is not None:
            profile._kernel32.CloseHandle(ctypes.c_void_p(child_handle))
        host_secret.unlink(missing_ok=True)
        profile.close()
        profile.delete_profile()
