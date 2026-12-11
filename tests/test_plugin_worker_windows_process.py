from __future__ import annotations

import ctypes
import io
import json
import os
import socket
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

from voxrigor.plugin_worker import windows_appcontainer, windows_process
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
    monkeypatch.setattr(
        windows_process,
        "os",
        SimpleNamespace(
            name="nt",
            environ={
                "SYSTEMROOT": r"C:\Windows",
                "WINDIR": r"C:\Windows",
                "LOCALAPPDATA": r"C:\Users\runner\AppData\Local",
            },
        ),
    )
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


class _FakeApi:
    def __init__(self, callback):
        self.callback = callback
        self.argtypes = None
        self.restype = None

    def __call__(self, *args):
        return self.callback(*args)


def test_staging_copies_minimal_runtime_and_applies_read_execute_acl(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    base = tmp_path / "python"
    (base / "DLLs").mkdir(parents=True)
    (base / "Lib" / "encodings").mkdir(parents=True)
    (base / "Lib" / "site-packages").mkdir(parents=True)
    (base / "python.exe").write_bytes(b"python")
    (base / "python313.dll").write_bytes(b"dll")
    (base / "python313.zip").write_bytes(b"stdlib")
    (base / "DLLs" / "_ctypes.pyd").write_bytes(b"extension")
    (base / "Lib" / "encodings" / "__init__.py").write_text("", encoding="utf-8")
    (base / "Lib" / "site-packages" / "untrusted.pth").write_text(
        "must-not-be-copied",
        encoding="utf-8",
    )

    root = tmp_path / "private-stage"
    system_root = tmp_path / "Windows"
    icacls = system_root / "System32" / "icacls.exe"
    icacls.parent.mkdir(parents=True)
    icacls.write_bytes(b"stub")
    monkeypatch.setattr(
        windows_process,
        "os",
        SimpleNamespace(name="nt", environ={"SYSTEMROOT": str(system_root)}),
    )
    monkeypatch.setattr(windows_process.tempfile, "mkdtemp", lambda **_kwargs: str(root))
    monkeypatch.setattr(
        windows_process,
        "sys",
        SimpleNamespace(base_prefix=str(base), executable=str(base / "python.exe")),
    )

    sid_buffer = ctypes.create_unicode_buffer("S-1-15-2-123456789")

    def convert_sid(_sid, output):
        holder = ctypes.cast(output, ctypes.POINTER(ctypes.c_wchar_p))
        holder.contents.value = ctypes.addressof(sid_buffer)
        return 1

    advapi32 = SimpleNamespace(ConvertSidToStringSidW=_FakeApi(convert_sid))
    local_frees: list[int] = []
    profile = SimpleNamespace(
        sid=0x1234,
        _advapi32=advapi32,
        _kernel32=SimpleNamespace(
            LocalFree=_FakeApi(lambda pointer: local_frees.append(int(pointer.value or 0)) or None)
        ),
    )
    calls: list[tuple[list[str], dict[str, object]]] = []

    def run(command, **kwargs):
        calls.append((command, kwargs))
        return SimpleNamespace(returncode=0, stderr="")

    monkeypatch.setattr(windows_process.subprocess, "run", run)
    staging = WindowsWorkerStagingArea()
    try:
        executable = staging.stage_python_runtime()
        assert executable == root / "runtime" / "python.exe"
        assert executable.read_bytes() == b"python"
        assert (root / "runtime" / "python313.dll").read_bytes() == b"dll"
        assert (root / "runtime" / "DLLs" / "_ctypes.pyd").read_bytes() == b"extension"
        assert (root / "runtime" / "Lib" / "encodings" / "__init__.py").is_file()
        assert not (root / "runtime" / "Lib" / "site-packages").exists()
        assert staging.stage_python_runtime() == executable

        staged_input = staging.write_file("plugin/probe.py", b"print('ok')")
        assert staged_input.read_bytes() == b"print('ok')"
        with pytest.raises(ValueError, match="overwrite"):
            staging.write_file("plugin/probe.py", b"overwrite")

        staging.grant_read_execute(profile)
        assert len(calls) == 1
        command, kwargs = calls[0]
        assert command[0] == str(icacls)
        assert command[2:] == ["/grant", "*S-1-15-2-123456789:(OI)(CI)(RX)", "/T"]
        assert kwargs["timeout"] == 60
        assert local_frees
    finally:
        staging.close()
    assert not root.exists()


def test_worker_token_verification_checks_identity_integrity_and_releases_token() -> None:
    count = ctypes.c_ubyte(1)
    integrity_rid = ctypes.c_uint32(0x1000)
    token_closes: list[int] = []
    profile_sid = 0x5555

    def open_token(_process, _access, output):
        ctypes.cast(output, ctypes.POINTER(ctypes.c_void_p)).contents.value = 0x3333
        return 1

    def get_information(_token, information_class, buffer, _size, returned):
        if information_class == windows_process._TOKEN_IS_APPCONTAINER:
            ctypes.cast(buffer, ctypes.POINTER(ctypes.c_uint32)).contents.value = 1
        elif information_class == windows_process._TOKEN_APPCONTAINER_SID:
            info = ctypes.cast(
                buffer,
                ctypes.POINTER(windows_process._TokenAppContainerInformation),
            ).contents
            info.TokenAppContainer = ctypes.c_void_p(profile_sid)
        elif information_class == windows_process._TOKEN_INTEGRITY_LEVEL:
            info = ctypes.cast(
                buffer,
                ctypes.POINTER(windows_process._TokenMandatoryLabel),
            ).contents
            info.Label.Sid = ctypes.c_void_p(0x7777)
        ctypes.cast(returned, ctypes.POINTER(ctypes.c_uint32)).contents.value = 4
        return 1

    advapi32 = SimpleNamespace(
        OpenProcessToken=_FakeApi(open_token),
        GetTokenInformation=_FakeApi(get_information),
        EqualSid=_FakeApi(lambda _actual, _expected: 1),
        GetSidSubAuthorityCount=_FakeApi(lambda _sid: ctypes.pointer(count)),
        GetSidSubAuthority=_FakeApi(lambda _sid, _index: ctypes.pointer(integrity_rid)),
    )
    worker = object.__new__(WindowsAppContainerProcess)
    worker._advapi32 = advapi32
    worker._profile = SimpleNamespace(sid=profile_sid)
    worker._close_handle = token_closes.append

    worker._verify_worker_token(0x2222)
    assert token_closes == [0x3333]


def test_environment_block_is_allowlisted_and_uses_staged_pythonhome(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setattr(
        windows_process,
        "os",
        SimpleNamespace(
            environ={
                "SYSTEMROOT": r"C:\Windows",
                "WINDIR": r"C:\Windows",
                "LOCALAPPDATA": r"C:\Users\runner\AppData\Local",
                "PATH": r"C:\host\dangerous",
                "SECRET_TOKEN": "do-not-forward",
            }
        ),
    )
    worker = object.__new__(WindowsAppContainerProcess)
    block = worker._environment_block(tmp_path)
    entries = [entry for entry in block[:].split("\0") if entry]
    environment = dict(entry.split("=", 1) for entry in entries)
    assert environment["PYTHONHOME"] == str(tmp_path / "runtime")
    assert environment["PATH"] == str(Path(r"C:\Windows") / "System32")
    assert environment["PYTHONNOUSERSITE"] == "1"
    assert "SECRET_TOKEN" not in environment
    assert "C:\\host\\dangerous" not in block[:]


def test_wait_accepts_exit_code_259_and_classifies_timeout() -> None:
    exit_code = ctypes.c_uint32(259)
    worker = object.__new__(WindowsAppContainerProcess)
    worker._closed = False
    worker._process_handle = 0x1010
    worker._kernel32 = SimpleNamespace(
        WaitForSingleObject=_FakeApi(lambda _handle, _timeout: windows_process._WAIT_OBJECT_0),
        GetExitCodeProcess=_FakeApi(
            lambda _handle, output: (
                setattr(
                    ctypes.cast(output, ctypes.POINTER(ctypes.c_uint32)).contents,
                    "value",
                    exit_code.value,
                )
                or 1
            )
        ),
    )
    assert worker.wait(1) == 259
    with pytest.raises(ValueError, match="positive"):
        worker.wait(0)

    worker._kernel32.WaitForSingleObject = _FakeApi(
        lambda _handle, _timeout: windows_process._WAIT_TIMEOUT
    )
    with pytest.raises(TimeoutError, match="wall-clock"):
        worker.wait(1)


def test_close_terminates_an_unassigned_suspended_process_and_is_idempotent() -> None:
    closed_handles: list[int] = []
    job = SimpleNamespace(close=lambda: None)
    worker = object.__new__(WindowsAppContainerProcess)
    worker._closed = False
    worker._job = job
    worker._job_assigned = False
    worker._process_handle = 0x1111
    worker.stdin = io.BytesIO()
    worker.stdout = io.BytesIO()
    worker.stderr = io.BytesIO()
    streams = (worker.stdin, worker.stdout, worker.stderr)
    wait_results = iter(
        [
            windows_process._WAIT_TIMEOUT,
            windows_process._WAIT_OBJECT_0,
        ]
    )
    terminated: list[int] = []
    worker._kernel32 = SimpleNamespace(
        WaitForSingleObject=_FakeApi(lambda _handle, _timeout: next(wait_results)),
        TerminateProcess=_FakeApi(lambda handle, _code: terminated.append(int(handle.value)) or 1),
    )
    worker._close_handle = closed_handles.append

    worker.close()
    assert terminated == [0x1111]
    assert closed_handles == [0x1111]
    assert worker._job is None
    assert worker._process_handle is None
    assert worker._closed is True
    assert all(stream.closed for stream in streams)
    worker.close()
    assert closed_handles == [0x1111]


def test_close_keeps_job_and_process_handles_when_job_close_fails() -> None:
    calls = 0

    def fail_close():
        nonlocal calls
        calls += 1
        raise windows_process.WindowsJobObjectError("still open")

    job = SimpleNamespace(close=fail_close)
    worker = object.__new__(WindowsAppContainerProcess)
    worker._closed = False
    worker._job = job
    worker._job_assigned = True
    worker._process_handle = 0x2222
    worker.stdin = io.BytesIO()
    worker.stdout = io.BytesIO()
    worker.stderr = io.BytesIO()

    with pytest.raises(WindowsWorkerProcessError, match="Job Object"):
        worker.close()
    assert worker._job is job
    assert worker._process_handle == 0x2222
    assert not worker.stdin.closed
    assert calls == 1


def test_launch_uses_suspended_appcontainer_and_only_pipe_handles(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    created_pipes: list[tuple[int, int]] = []
    inherited_flags: list[int] = []
    closed_handles: list[int] = []
    assigned_processes: list[int] = []
    create_process_calls: list[tuple[object, ...]] = []
    opened_crt_handles: list[tuple[int, int]] = []
    next_handle = iter(range(101, 107))

    def create_pipe(read_output, write_output, _security, _size):
        read_handle = next(next_handle)
        write_handle = next(next_handle)
        ctypes.cast(read_output, ctypes.POINTER(ctypes.c_void_p)).contents.value = read_handle
        ctypes.cast(write_output, ctypes.POINTER(ctypes.c_void_p)).contents.value = write_handle
        created_pipes.append((read_handle, write_handle))
        return 1

    def create_process(*args):
        create_process_calls.append(args)
        info = ctypes.cast(args[9], ctypes.POINTER(windows_process._ProcessInformation)).contents
        info.hProcess = ctypes.c_void_p(0x900)
        info.hThread = ctypes.c_void_p(0x901)
        info.dwProcessId = 42
        info.dwThreadId = 43
        return 1

    def open_osfhandle(handle, flags):
        opened_crt_handles.append((handle, flags))
        return handle

    kernel32 = SimpleNamespace(
        SetHandleInformation=_FakeApi(
            lambda handle, _mask, _flags: inherited_flags.append(int(handle.value)) or 1
        ),
        CreateProcessW=_FakeApi(create_process),
        ResumeThread=_FakeApi(lambda _thread: 1),
        CreatePipe=_FakeApi(create_pipe),
        TerminateProcess=_FakeApi(lambda _process, _exit: 1),
        WaitForSingleObject=_FakeApi(lambda _process, _timeout: windows_process._WAIT_OBJECT_0),
        GetExitCodeProcess=_FakeApi(lambda _process, output: 1),
        CloseHandle=_FakeApi(lambda handle: closed_handles.append(int(handle.value)) or 1),
        LocalFree=_FakeApi(lambda _pointer: None),
    )
    advapi32 = SimpleNamespace(
        OpenProcessToken=_FakeApi(lambda _process, _access, _output: 1),
        GetTokenInformation=_FakeApi(lambda *_args: 1),
        GetSidSubAuthorityCount=_FakeApi(lambda _sid: None),
        GetSidSubAuthority=_FakeApi(lambda _sid, _index: None),
        ConvertSidToStringSidW=_FakeApi(lambda _sid, _output: 1),
    )

    class FakeAttributes:
        def __init__(self, profile, handles):
            assert profile is worker._profile
            self.handles = tuple(handles)
            self.startup_info = windows_appcontainer._StartupInfoEx()
            self.startup_info.StartupInfo.cb = ctypes.sizeof(windows_appcontainer._StartupInfoEx)
            self.closed = False

        def close(self):
            self.closed = True

    attribute_instances: list[FakeAttributes] = []

    def make_attributes(profile, handles):
        attributes = FakeAttributes(profile, handles)
        attribute_instances.append(attributes)
        return attributes

    monkeypatch.setattr(windows_process, "WindowsAppContainerLaunchAttributes", make_attributes)
    monkeypatch.setattr(windows_process, "_load_process_apis", lambda *_args: None)
    monkeypatch.setattr(
        windows_process,
        "os",
        SimpleNamespace(
            name="nt",
            environ={
                "SYSTEMROOT": r"C:\Windows",
                "WINDIR": r"C:\Windows",
                "LOCALAPPDATA": r"C:\Users\runner\AppData\Local",
            },
            O_WRONLY=1,
            O_RDONLY=0,
            O_BINARY=0,
            fdopen=lambda _fd, _mode, buffering=0: io.BytesIO(),
        ),
    )
    import sys

    monkeypatch.setitem(
        sys.modules,
        "msvcrt",
        SimpleNamespace(open_osfhandle=open_osfhandle),
    )

    worker = object.__new__(WindowsAppContainerProcess)
    worker._profile = SimpleNamespace(_kernel32=kernel32, _advapi32=advapi32)
    worker._kernel32 = kernel32
    worker._advapi32 = advapi32
    worker._job = SimpleNamespace(
        assign_process_handle=lambda handle: assigned_processes.append(handle)
    )
    worker._job_assigned = False
    worker._process_handle = None
    worker._process_id = None
    worker._closed = False
    worker.stdin = None
    worker.stdout = None
    worker.stderr = None
    worker._verify_worker_token = lambda _handle: None

    worker._launch(Path("C:/private/runtime/python.exe"), ("worker.py",), tmp_path)

    assert created_pipes == [(101, 102), (103, 104), (105, 106)]
    assert inherited_flags == [102, 103, 105]
    assert attribute_instances[0].handles == (101, 104, 106)
    assert attribute_instances[0].closed is True
    assert assigned_processes == [0x900]
    assert worker._job_assigned is True
    assert worker.process_id == 42
    assert worker.stdin is not None and worker.stdout is not None and worker.stderr is not None
    assert len(create_process_calls) == 1
    args = create_process_calls[0]
    assert args[4] == 1
    assert args[5] & windows_process._CREATE_SUSPENDED
    assert args[5] & windows_process._EXTENDED_STARTUPINFO_PRESENT
    assert opened_crt_handles == [(102, 1), (104, 0), (106, 0)]
    assert set(closed_handles) == {101, 103, 105, 0x901}


def test_launch_rejects_create_process_failure_and_closes_all_pipe_handles(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    handles = iter(range(201, 207))
    closed_handles: list[int] = []
    attribute_closed: list[bool] = []

    def create_pipe(read_output, write_output, _security, _size):
        ctypes.cast(read_output, ctypes.POINTER(ctypes.c_void_p)).contents.value = next(handles)
        ctypes.cast(write_output, ctypes.POINTER(ctypes.c_void_p)).contents.value = next(handles)
        return 1

    kernel32 = SimpleNamespace(
        SetHandleInformation=_FakeApi(lambda *_args: 1),
        CreateProcessW=_FakeApi(lambda *_args: 0),
        ResumeThread=_FakeApi(lambda _thread: 1),
        CreatePipe=_FakeApi(create_pipe),
        TerminateProcess=_FakeApi(lambda _process, _exit: 1),
        WaitForSingleObject=_FakeApi(lambda _process, _timeout: windows_process._WAIT_OBJECT_0),
        GetExitCodeProcess=_FakeApi(lambda _process, _output: 1),
        CloseHandle=_FakeApi(lambda handle: closed_handles.append(int(handle.value)) or 1),
        LocalFree=_FakeApi(lambda _pointer: None),
    )
    advapi32 = SimpleNamespace(
        OpenProcessToken=_FakeApi(lambda *_args: 1),
        GetTokenInformation=_FakeApi(lambda *_args: 1),
        GetSidSubAuthorityCount=_FakeApi(lambda _sid: None),
        GetSidSubAuthority=_FakeApi(lambda _sid, _index: None),
        ConvertSidToStringSidW=_FakeApi(lambda _sid, _output: 1),
    )

    class FakeAttributes:
        def __init__(self, _profile, _handles):
            self.startup_info = windows_appcontainer._StartupInfoEx()

        def close(self):
            attribute_closed.append(True)

    monkeypatch.setattr(windows_process, "WindowsAppContainerLaunchAttributes", FakeAttributes)
    monkeypatch.setattr(windows_process, "_load_process_apis", lambda *_args: None)
    monkeypatch.setattr(
        windows_process,
        "os",
        SimpleNamespace(
            name="nt",
            environ={
                "SYSTEMROOT": r"C:\Windows",
                "WINDIR": r"C:\Windows",
                "LOCALAPPDATA": r"C:\Users\runner\AppData\Local",
            },
        ),
    )
    worker = object.__new__(WindowsAppContainerProcess)
    worker._profile = SimpleNamespace(_kernel32=kernel32, _advapi32=advapi32)
    worker._kernel32 = kernel32
    worker._advapi32 = advapi32
    worker._job = None
    worker._job_assigned = False
    worker._process_handle = None
    worker._process_id = None
    worker._closed = False
    worker.stdin = None
    worker.stdout = None
    worker.stderr = None

    with pytest.raises(WindowsWorkerProcessError, match="CreateProcessW"):
        worker._launch(Path("C:/private/python.exe"), (), tmp_path)

    assert attribute_closed == [True]
    assert set(closed_handles) == set(range(201, 207))



def test_process_api_loader_declares_native_signatures(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    libraries: dict[str, object] = {}

    class FakeLibrary:
        def __getattr__(self, name: str):
            api = _FakeApi(lambda *_args: 1)
            setattr(self, name, api)
            return api

    def load_library(name: str, *, use_last_error: bool):
        assert use_last_error is True
        libraries.setdefault(name, FakeLibrary())
        return libraries[name]

    monkeypatch.setattr(windows_process, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr(windows_process.ctypes, "WinDLL", load_library, raising=False)

    kernel32, advapi32 = FakeLibrary(), FakeLibrary()
    windows_process._load_process_apis(kernel32, advapi32)

    assert kernel32.CreateProcessW.restype is ctypes.c_int
    assert len(kernel32.CreateProcessW.argtypes) == 10
    assert kernel32.CreatePipe.argtypes[2] is ctypes.POINTER(windows_process._SecurityAttributes)
    assert kernel32.LocalFree.restype is ctypes.c_void_p
    assert advapi32.GetTokenInformation.restype is ctypes.c_int
    assert advapi32.GetSidSubAuthority.restype is ctypes.POINTER(ctypes.c_uint32)


def test_process_api_loader_fails_closed_off_windows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(windows_process, "os", SimpleNamespace(name="posix"))
    with pytest.raises(WindowsWorkerProcessError, match="only on Windows"):
        windows_process._load_process_apis(SimpleNamespace(), SimpleNamespace())


def test_wait_rejects_unexpected_win32_results_and_exit_code_api_failure() -> None:
    worker = object.__new__(WindowsAppContainerProcess)
    worker._closed = False
    worker._process_handle = 0x1212
    worker._kernel32 = SimpleNamespace(
        WaitForSingleObject=_FakeApi(lambda _handle, _timeout: 0xFFFFFFFF),
        GetExitCodeProcess=_FakeApi(lambda _handle, _output: 1),
    )
    with pytest.raises(WindowsWorkerProcessError, match="WaitForSingleObject"):
        worker.wait(1)

    worker._kernel32.WaitForSingleObject = _FakeApi(
        lambda _handle, _timeout: windows_process._WAIT_OBJECT_0
    )
    worker._kernel32.GetExitCodeProcess = _FakeApi(lambda _handle, _output: 0)
    with pytest.raises(WindowsWorkerProcessError, match="GetExitCodeProcess"):
        worker.wait(1)
