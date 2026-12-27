from __future__ import annotations

import hashlib
import io
import json
import os
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest

from voxrigor.models import ResultStatus
from voxrigor.models import TestDescriptor as Descriptor
from voxrigor.plugin_worker import podman as podman_module
from voxrigor.plugin_worker.isolation import (
    REQUIRED_ISOLATION_CONTROLS,
    IsolationPolicy,
    IsolationReadiness,
)
from voxrigor.plugin_worker.podman import (
    HostStagedInput,
    PodmanBackendError,
    RootlessPodmanBackend,
    WorkerCleanupError,
    WorkerExecutionCancelled,
    WorkerExecutionCrashedError,
    WorkerExecutionError,
    WorkerExecutionOOMError,
    WorkerExecutionSpec,
    WorkerRuntimeLostError,
    _WorkerSession,
    execute_isolated_plugin_test,
)
from voxrigor.plugin_worker.protocol import (
    WORKER_PROTOCOL_VERSION,
    StagedInputReference,
    WorkerArtifactReference,
    WorkerCancelled,
    WorkerCancelRequest,
    WorkerDescribeRequest,
    WorkerDescribeResponse,
    WorkerExecuteRequest,
    WorkerExecuteResponse,
    WorkerFailure,
    WorkerHello,
    WorkerResourceLimits,
    WorkerSampleAccounting,
    WorkerShutdownRequest,
    WorkerShutdownResponse,
    encode_worker_frame,
)
from voxrigor.plugin_worker.provenance import load_worker_execution_provenance
from voxrigor.plugins import PLUGIN_API_VERSION, PluginMetadata, PluginPermission

IMAGE = "registry.example.invalid/voxrigor-worker@sha256:" + "a" * 64
REQUEST_ID = "123e4567-e89b-42d3-a456-426614174000"


def _backend() -> RootlessPodmanBackend:
    return RootlessPodmanBackend(worker_image=IMAGE)


def _metadata() -> PluginMetadata:
    return PluginMetadata(
        plugin_id="demo.voice",
        name="Demo voice plugin",
        version="0.1.0",
        api_version=PLUGIN_API_VERSION,
        publisher="VoxRigor worker tests",
        description="Metadata used by host supervisor tests.",
        required_permissions=[],
    )


def _descriptor() -> Descriptor:
    return Descriptor(
        test_id="demo.voice.diagnostic",
        version="0.1.0",
        name="Worker diagnostic",
        category="worker_test",
        description="A fake worker test descriptor.",
    )


def _limits(policy: IsolationPolicy | None = None) -> WorkerResourceLimits:
    selected = policy or IsolationPolicy()
    return WorkerResourceLimits(
        wall_time_seconds=selected.wall_time_seconds,
        cpu_time_seconds=selected.cpu_time_seconds,
        memory_bytes=selected.memory_bytes,
        process_count=selected.process_count,
        open_file_count=selected.open_file_count,
        output_bytes=selected.output_bytes,
    )


def _container_document(policy: IsolationPolicy | None = None) -> dict[str, object]:
    selected = policy or IsolationPolicy()
    temporary_size = max(
        16 * 1024 * 1024,
        min(selected.memory_bytes // 4, 64 * 1024 * 1024),
    )
    return {
        "HostConfig": {
            "ReadonlyRootfs": True,
            "NetworkMode": "none",
            "PidMode": "private",
            "IpcMode": "private",
            "Memory": selected.memory_bytes,
            "MemorySwap": selected.memory_bytes + 1,
            "PidsLimit": selected.process_count,
            "NanoCpus": 1_000_000_000,
            "UsernsMode": "private",
            "IDMappings": {
                "UidMap": ["0:1:65536"],
                "GidMap": ["0:1:65536"],
            },
            "CapDrop": ["ALL"],
            "CapAdd": [],
            "SecurityOpt": ["no-new-privileges"],
            "LogConfig": {"Type": "none"},
            "Devices": [],
            "Ulimits": [
                {
                    "Name": "cpu",
                    "Soft": selected.cpu_time_seconds,
                    "Hard": selected.cpu_time_seconds,
                },
                {
                    "Name": "nofile",
                    "Soft": selected.open_file_count,
                    "Hard": selected.open_file_count,
                },
            ],
            "Tmpfs": {
                "/tmp": f"rw,noexec,nosuid,nodev,size={temporary_size},mode=1777",
                "/output": f"ro,noexec,nosuid,nodev,size={selected.output_bytes},mode=0555",
            },
            "Binds": [],
            "VolumesFrom": [],
        },
        "Config": {
            "User": "10001:10001",
            "Env": [
                "HOME=/tmp/worker-home",
                "PATH=/usr/local/bin:/usr/bin:/bin",
                "PYTHONPATH=/opt/voxrigor-site-packages",
                "PYTHONNOUSERSITE=1",
                "PYTHONDONTWRITEBYTECODE=1",
            ],
        },
    }


def _spec(policy: IsolationPolicy | None = None) -> WorkerExecutionSpec:
    return WorkerExecutionSpec(
        plugin_id="demo.voice",
        test_id="demo.voice.diagnostic",
        project_name="Worker supervisor tests",
        policy=policy or IsolationPolicy(),
    )


class _FakeSession:
    def __init__(
        self,
        *,
        hello: object | None = None,
        description: object | None = None,
        result: object | None = None,
        shutdown: object | None = None,
    ) -> None:
        self.responses = [
            hello
            or WorkerHello(
                protocol_version=WORKER_PROTOCOL_VERSION,
                worker_version="0.2.0",
                plugin_api_version=PLUGIN_API_VERSION,
            )
        ]
        self.description = description
        self.result = result
        self.shutdown = shutdown or WorkerShutdownResponse()
        self.sent: list[object] = []
        self.closed = False

    def __enter__(self) -> _FakeSession:
        return self

    def __exit__(self, *_args: object) -> None:
        self.closed = True

    def send(self, message: object) -> None:
        self.sent.append(message)
        if isinstance(message, WorkerDescribeRequest):
            response = self.description
            if response is None:
                response = WorkerDescribeResponse(
                    request_id=message.request_id,
                    metadata=_metadata(),
                    tests=[_descriptor()],
                )
            self.responses.append(response)
        elif isinstance(message, WorkerExecuteRequest):
            response = self.result
            if response is None:
                response = WorkerExecuteResponse(
                    request_id=message.request_id,
                    plugin_id=message.plugin_id,
                    test_id=message.test_id,
                    status=ResultStatus.NO_ISSUE_OBSERVED,
                    measurements={"passed": True},
                    sample_accounting=WorkerSampleAccounting(),
                )
            self.responses.append(response)
        elif isinstance(message, WorkerCancelRequest):
            self.responses.append(WorkerCancelled(request_id=message.request_id))
        elif isinstance(message, WorkerShutdownRequest):
            self.responses.append(self.shutdown)

    def receive(self, _timeout: float) -> object:
        if not self.responses:
            raise AssertionError("The host requested more worker messages than the fake supplied")
        return self.responses.pop(0)

    def wait(self, _timeout: float) -> int:
        return 0


def test_run_checked_returns_stdout_and_rejects_nonzero_exit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    backend = _backend()
    monkeypatch.setattr(
        podman_module.subprocess,
        "run",
        lambda *_args, **_kwargs: SimpleNamespace(returncode=0, stdout="ok\n", stderr=""),
    )
    assert (
        backend._run_checked(["podman", "version"], timeout=3, operation="read version") == "ok\n"
    )

    monkeypatch.setattr(
        podman_module.subprocess,
        "run",
        lambda *_args, **_kwargs: SimpleNamespace(
            returncode=125, stdout="", stderr="runtime denied"
        ),
    )
    with pytest.raises(PodmanBackendError, match="runtime denied"):
        backend._run_checked(["podman", "info"], timeout=3, operation="inspect runtime")


@pytest.mark.parametrize(
    "error", [OSError("missing podman"), subprocess.TimeoutExpired("podman", 1)]
)
def test_run_checked_wraps_host_process_errors(
    monkeypatch: pytest.MonkeyPatch,
    error: Exception,
) -> None:
    backend = _backend()

    def fail(*_args: object, **_kwargs: object) -> object:
        raise error

    monkeypatch.setattr(podman_module.subprocess, "run", fail)
    with pytest.raises(PodmanBackendError, match="could not inspect runtime"):
        backend._run_checked(["podman", "info"], timeout=1, operation="inspect runtime")


def test_json_document_accepts_object_or_singleton_list_and_rejects_bad_shapes() -> None:
    assert _backend()._json_document('{"ok": true}', operation="test") == {"ok": True}
    assert _backend()._json_document('[{"id": "abc"}]', operation="test") == {"id": "abc"}
    with pytest.raises(PodmanBackendError, match="invalid JSON"):
        _backend()._json_document("{bad", operation="test")
    with pytest.raises(PodmanBackendError, match="unexpected JSON shape"):
        _backend()._json_document("[]", operation="test")


def test_nested_json_helper_stops_at_non_mapping_values() -> None:
    assert (
        _backend()._nested(
            {"host": {"security": {"rootless": True}}}, "host", "security", "rootless"
        )
        is True
    )
    assert _backend()._nested({"host": None}, "host", "security") is None


def test_runtime_preflight_checks_rootless_seccomp_cgroups_and_image(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    backend = _backend()
    monkeypatch.setattr(podman_module.sys, "platform", "linux")
    monkeypatch.setattr(podman_module.os, "name", "posix")
    monkeypatch.setattr(podman_module.os, "geteuid", lambda: 1000, raising=False)
    monkeypatch.setattr(podman_module.shutil, "which", lambda _binary: "/usr/bin/podman")
    calls: list[list[str]] = []

    def checked(command: list[str], **_kwargs: object) -> str:
        calls.append(command)
        if "info" in command:
            return json.dumps(
                {
                    "host": {
                        "security": {"rootless": True, "seccompEnabled": True},
                        "cgroupVersion": "v2",
                    }
                }
            )
        return ""

    monkeypatch.setattr(backend, "_run_checked", checked)
    info = backend._runtime_preflight()
    assert backend._nested(info, "host", "security", "rootless") is True
    assert len(calls) == 2
    assert calls[1][:3] == ["podman", "image", "exists"]


@pytest.mark.parametrize(
    ("runtime", "expected"),
    [
        (
            {
                "host": {
                    "security": {"rootless": False, "seccompEnabled": True},
                    "cgroupVersion": "v2",
                }
            },
            "not rootless",
        ),
        (
            {
                "host": {
                    "security": {"rootless": True, "seccompEnabled": False},
                    "cgroupVersion": "v2",
                }
            },
            "seccomp",
        ),
        (
            {
                "host": {
                    "security": {"rootless": True, "seccompEnabled": True},
                    "cgroupVersion": "v1",
                }
            },
            "cgroups v2",
        ),
    ],
)
def test_runtime_preflight_fails_closed_for_weak_runtime(
    monkeypatch: pytest.MonkeyPatch,
    runtime: dict[str, object],
    expected: str,
) -> None:
    backend = _backend()
    monkeypatch.setattr(podman_module.sys, "platform", "linux")
    monkeypatch.setattr(podman_module.os, "name", "posix")
    monkeypatch.setattr(podman_module.os, "geteuid", lambda: 1000, raising=False)
    monkeypatch.setattr(podman_module.shutil, "which", lambda _binary: "/usr/bin/podman")
    monkeypatch.setattr(backend, "_run_checked", lambda *_args, **_kwargs: json.dumps(runtime))
    with pytest.raises(PodmanBackendError, match=expected):
        backend._runtime_preflight()


def test_verify_container_accepts_inspected_policy_and_rejects_missing_host_config(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    backend = _backend()
    document = _container_document()
    monkeypatch.setattr(backend, "_run_checked", lambda *_args, **_kwargs: json.dumps(document))
    backend._verify_container("container-id", IsolationPolicy(), expected_binds=())

    monkeypatch.setattr(
        backend, "_run_checked", lambda *_args, **_kwargs: json.dumps({"Config": {}})
    )
    with pytest.raises(PodmanBackendError, match="HostConfig"):
        backend._verify_container("container-id", IsolationPolicy(), expected_binds=())


def test_verify_container_document_rejects_unapproved_mount_type_and_rw_staged_input() -> None:
    document = _container_document()
    document["Mounts"] = [{"Type": "volume", "Destination": "/unexpected"}]
    with pytest.raises(PodmanBackendError, match="volumes"):
        RootlessPodmanBackend._verify_container_document(
            document,
            IsolationPolicy(),
            expected_binds=(),
        )

    document = _container_document()
    document["HostConfig"]["Binds"] = ["/tmp/staged:/inputs/input-audio-1:rw"]
    document["Mounts"] = [{"Type": "bind", "Destination": "/inputs/input-audio-1", "RW": True}]
    with pytest.raises(PodmanBackendError, match="read-only"):
        RootlessPodmanBackend._verify_container_document(
            document,
            IsolationPolicy(),
            expected_binds=(("/tmp/staged", "/inputs/input-audio-1"),),
        )


def test_create_and_inspect_removes_container_when_verification_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    backend = _backend()
    removed: list[str] = []
    monkeypatch.setattr(backend, "_run_checked", lambda *_args, **_kwargs: "container-id\n")
    monkeypatch.setattr(
        backend,
        "_verify_container",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(PodmanBackendError("bad config")),
    )
    monkeypatch.setattr(
        backend, "_remove_container", lambda container_id: removed.append(container_id)
    )

    with pytest.raises(PodmanBackendError, match="bad config"):
        backend._create_and_inspect(IsolationPolicy(), command=["podman", "create"])
    assert removed == ["container-id"]


def test_remove_container_reports_cleanup_process_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail(*_args: object, **_kwargs: object) -> object:
        raise OSError("podman runtime unavailable")

    monkeypatch.setattr(podman_module.subprocess, "run", fail)
    with pytest.raises(PodmanBackendError, match="Could not remove isolated worker container"):
        _backend()._remove_container("container-id")


def test_remove_container_accepts_an_already_missing_container(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        podman_module.subprocess,
        "run",
        lambda *_args, **_kwargs: SimpleNamespace(
            returncode=1, stdout="", stderr="no such container: container-id"
        ),
    )
    _backend()._remove_container("container-id")


def test_run_probe_accepts_verified_json_and_rejects_nonzero_exit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    backend = _backend()
    monkeypatch.setattr(
        podman_module.subprocess,
        "run",
        lambda *_args, **_kwargs: SimpleNamespace(
            returncode=0,
            stdout='{"ok": true, "uid": 10001}\n',
            stderr="",
        ),
    )
    backend._run_probe("container-id")

    monkeypatch.setattr(
        podman_module.subprocess,
        "run",
        lambda *_args, **_kwargs: SimpleNamespace(returncode=1, stdout="", stderr="probe failed"),
    )
    with pytest.raises(PodmanBackendError, match="probe failed"):
        backend._run_probe("container-id")


def test_preflight_runs_the_container_probe_and_always_removes_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    backend = _backend()
    monkeypatch.setattr(podman_module.os, "getuid", lambda: 501, raising=False)
    removed: list[str] = []
    monkeypatch.setattr(backend, "_runtime_preflight", lambda: {})
    monkeypatch.setattr(backend, "_create_and_inspect", lambda *_args, **_kwargs: "probe-id")
    monkeypatch.setattr(backend, "_run_probe", lambda _container: None)
    monkeypatch.setattr(
        backend, "_remove_container", lambda container_id: removed.append(container_id)
    )

    readiness = backend.preflight(IsolationPolicy())

    assert readiness.verified is True
    assert readiness.backend_id == backend.backend_id
    assert set(readiness.enforced_controls) == REQUIRED_ISOLATION_CONTROLS
    assert removed == ["probe-id"]


def test_preflight_removes_probe_container_even_when_probe_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    backend = _backend()
    monkeypatch.setattr(podman_module.os, "getuid", lambda: 501, raising=False)
    removed: list[str] = []
    monkeypatch.setattr(backend, "_runtime_preflight", lambda: {})
    monkeypatch.setattr(backend, "_create_and_inspect", lambda *_args, **_kwargs: "probe-id")
    monkeypatch.setattr(
        backend,
        "_run_probe",
        lambda _container: (_ for _ in ()).throw(PodmanBackendError("probe refused")),
    )
    monkeypatch.setattr(
        backend, "_remove_container", lambda container_id: removed.append(container_id)
    )

    with pytest.raises(PodmanBackendError, match="probe refused"):
        backend.preflight(IsolationPolicy())
    assert removed == ["probe-id"]


def test_copy_staged_inputs_publishes_verified_read_only_files(tmp_path: Path) -> None:
    source = tmp_path / "sample.wav"
    source.write_bytes(b"verified staged input")
    payload = source.read_bytes()
    reference = StagedInputReference(
        input_id="input-audio-verified",
        sha256=hashlib.sha256(payload).hexdigest(),
        size_bytes=len(payload),
        media_kind="audio",
        display_name="sample.wav",
    )

    directory, mounts = RootlessPodmanBackend._copy_staged_inputs(
        (HostStagedInput(reference=reference, source_path=source),)
    )
    try:
        assert len(mounts) == 1
        mounted_reference, staged_path = mounts[0]
        assert mounted_reference == reference
        assert staged_path.read_bytes() == payload
        assert staged_path.stat().st_mode & 0o777 == 0o444
        assert Path(directory.name).stat().st_mode & 0o777 == 0o555
    finally:
        directory.cleanup()


@pytest.mark.skipif(
    os.name != "posix" or not hasattr(os, "O_NOFOLLOW") or not hasattr(os, "O_DIRECTORY"),
    reason="Descriptor-relative no-follow open is available only on supported POSIX hosts",
)
def test_open_staged_input_rejects_symlinked_path_components(tmp_path: Path) -> None:
    real_directory = tmp_path / "real"
    real_directory.mkdir()
    source = real_directory / "sample.wav"
    source.write_bytes(b"input")
    linked_directory = tmp_path / "linked"
    linked_directory.symlink_to(real_directory, target_is_directory=True)

    with pytest.raises(OSError):
        RootlessPodmanBackend._open_staged_input(linked_directory / "sample.wav")

    linked_file = tmp_path / "linked-file.wav"
    linked_file.symlink_to(source)
    with pytest.raises(OSError):
        RootlessPodmanBackend._open_staged_input(linked_file)


def test_copy_staged_inputs_fails_closed_if_final_open_detects_symlink_swap(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    source = tmp_path / "sample.wav"
    source.write_bytes(b"abc")
    reference = StagedInputReference(
        input_id="input-audio-race",
        sha256=hashlib.sha256(b"abc").hexdigest(),
        size_bytes=3,
        media_kind="audio",
        display_name="sample.wav",
    )

    def reject_open(_path: Path) -> object:
        raise OSError("Too many levels of symbolic links")

    monkeypatch.setattr(RootlessPodmanBackend, "_open_staged_input", staticmethod(reject_open))
    with pytest.raises(WorkerExecutionError, match="without following links"):
        RootlessPodmanBackend._copy_staged_inputs(
            (HostStagedInput(reference=reference, source_path=source),)
        )


def test_copy_staged_inputs_rejects_source_mutation_during_copy(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    source = tmp_path / "sample.wav"
    source.write_bytes(b"abc")
    reference = StagedInputReference(
        input_id="input-audio-mutated",
        sha256=hashlib.sha256(b"abc").hexdigest(),
        size_bytes=3,
        media_kind="audio",
        display_name="sample.wav",
    )
    original_fstat = os.fstat
    calls = 0

    def changed_fstat(descriptor: int) -> object:
        nonlocal calls
        metadata = original_fstat(descriptor)
        calls += 1
        if calls == 2:
            return SimpleNamespace(
                st_mode=metadata.st_mode,
                st_dev=metadata.st_dev,
                st_ino=metadata.st_ino,
                st_size=metadata.st_size,
                st_mtime_ns=metadata.st_mtime_ns + 1,
                st_ctime_ns=metadata.st_ctime_ns,
            )
        return metadata

    monkeypatch.setattr(podman_module.os, "fstat", changed_fstat)
    with pytest.raises(WorkerExecutionError, match="changed while it was being copied"):
        RootlessPodmanBackend._copy_staged_inputs(
            (HostStagedInput(reference=reference, source_path=source),)
        )
    assert calls >= 2


@pytest.mark.skipif(
    not hasattr(os, "mkfifo"), reason="Named pipes are unavailable on this platform"
)
def test_copy_staged_inputs_rejects_special_files_without_blocking(
    tmp_path: Path,
) -> None:
    source = tmp_path / "not-a-regular-file"
    os.mkfifo(source)
    reference = StagedInputReference(
        input_id="input-special-file",
        sha256=hashlib.sha256(b"").hexdigest(),
        size_bytes=0,
        media_kind="audio",
        display_name="not-a-regular-file",
    )

    with pytest.raises(WorkerExecutionError, match="regular file"):
        RootlessPodmanBackend._copy_staged_inputs(
            (HostStagedInput(reference=reference, source_path=source),)
        )


def test_open_staged_input_uses_fallback_when_dir_fd_support_is_unavailable(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    source = tmp_path / "sample.wav"
    source.write_bytes(b"fallback input")
    monkeypatch.setattr(podman_module.os, "supports_dir_fd", set(), raising=False)

    with RootlessPodmanBackend._open_staged_input(source) as stream:
        assert stream.read() == b"fallback input"


def test_open_staged_input_closes_descriptor_when_stream_wrapping_fails(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    source = tmp_path / "sample.wav"
    source.write_bytes(b"descriptor cleanup")
    monkeypatch.setattr(podman_module.os, "supports_dir_fd", set(), raising=False)
    original_open = os.open
    original_close = os.close
    opened: list[int] = []
    closed: list[int] = []

    def tracked_open(
        path: str | bytes | os.PathLike[str] | os.PathLike[bytes],
        flags: int,
    ) -> int:
        descriptor = original_open(path, flags)
        opened.append(descriptor)
        return descriptor

    def tracked_close(descriptor: int) -> None:
        closed.append(descriptor)
        original_close(descriptor)

    def reject_fdopen(_descriptor: int, _mode: str) -> object:
        raise ValueError("simulated stream wrapper failure")

    monkeypatch.setattr(podman_module.os, "open", tracked_open)
    monkeypatch.setattr(podman_module.os, "close", tracked_close)
    monkeypatch.setattr(podman_module.os, "fdopen", reject_fdopen)

    with pytest.raises(ValueError, match="stream wrapper failure"):
        RootlessPodmanBackend._open_staged_input(source)

    assert len(opened) == 1
    assert closed == opened


def test_copy_staged_inputs_rejects_symlinks_and_size_mismatches(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "sample.wav"
    source.write_bytes(b"abc")
    reference = StagedInputReference(
        input_id="input-audio-1",
        sha256=hashlib.sha256(b"abc").hexdigest(),
        size_bytes=3,
        media_kind="audio",
        display_name="sample.wav",
    )
    original_is_symlink = Path.is_symlink

    def fake_symlink_check(path: Path) -> bool:
        return path == source.absolute() or original_is_symlink(path)

    monkeypatch.setattr(Path, "is_symlink", fake_symlink_check)
    with pytest.raises(WorkerExecutionError, match="Symlinked"):
        RootlessPodmanBackend._copy_staged_inputs(
            (HostStagedInput(reference=reference, source_path=source),)
        )
    monkeypatch.setattr(Path, "is_symlink", original_is_symlink)

    wrong_size = reference.model_copy(update={"size_bytes": 4})
    with pytest.raises(WorkerExecutionError, match="size"):
        RootlessPodmanBackend._copy_staged_inputs(
            (HostStagedInput(reference=wrong_size, source_path=source),)
        )


def test_launch_returns_a_not_yet_started_session_and_cleans_on_policy_failure() -> None:
    backend = _backend()
    session = backend.launch(_spec())
    assert isinstance(session, _WorkerSession)
    assert session.process is None
    session.close()

    with pytest.raises(PodmanBackendError, match="Initial worker policy denies"):
        backend.launch(_spec(IsolationPolicy(network_enabled=True)))


class _FakeProcess:
    def __init__(self, *, return_code: int | None = None) -> None:
        self.stdin = io.BytesIO()
        self.stdout = io.BytesIO()
        self.stderr = io.BytesIO()
        self.return_code = return_code
        self.wait_calls = 0
        self.killed = False

    def poll(self) -> int | None:
        return self.return_code

    def wait(self, timeout: float | None = None) -> int:
        self.wait_calls += 1
        if self.return_code is not None:
            return self.return_code
        self.return_code = 0
        return 0

    def kill(self) -> None:
        self.killed = True
        self.return_code = -9


def test_worker_session_protocol_reader_stderr_and_send_receive(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    directory = tempfile.TemporaryDirectory()
    session = _WorkerSession(_backend(), "worker-name", _spec(), directory, ())
    process = _FakeProcess()
    session.process = cast(subprocess.Popen[bytes], process)
    hello = WorkerHello(
        protocol_version=WORKER_PROTOCOL_VERSION,
        worker_version="0.2.0",
        plugin_api_version=PLUGIN_API_VERSION,
    )
    reader = threading.Thread(
        target=session._read_protocol,
        args=(io.BytesIO(encode_worker_frame(hello)),),
        daemon=True,
    )
    reader.start()
    assert session.receive(0.2) == hello
    with pytest.raises(WorkerExecutionError, match="closed"):
        session.receive(0.2)
    reader.join(timeout=1)
    assert not reader.is_alive()

    session._read_stderr(io.BytesIO(b"diagnostic output"))
    assert "diagnostic output" in session.stderr_excerpt
    session.send(WorkerShutdownRequest())
    process.stdin.seek(0)
    from voxrigor.plugin_worker.protocol import read_worker_message

    assert isinstance(read_worker_message(process.stdin), WorkerShutdownRequest)
    session._kill_container = lambda: None
    session.close()
    session.close()
    assert not Path(directory.name).exists()


def test_worker_session_protocol_queue_is_bounded_and_backpressures() -> None:
    directory = tempfile.TemporaryDirectory()
    session = _WorkerSession(_backend(), "worker-name", _spec(), directory, ())
    first = WorkerHello(
        protocol_version=WORKER_PROTOCOL_VERSION,
        worker_version="0.2.0",
        plugin_api_version=PLUGIN_API_VERSION,
    )
    second = WorkerShutdownResponse()

    assert session._messages.maxsize == 1
    assert session._enqueue_message(first) is True

    started = threading.Event()
    finished = threading.Event()

    def enqueue_second() -> None:
        started.set()
        session._enqueue_message(second)
        finished.set()

    thread = threading.Thread(target=enqueue_second)
    thread.start()
    assert started.wait(1)
    assert finished.wait(0.05) is False
    assert session.receive(1) == first
    assert finished.wait(1) is True
    assert session.receive(1) == second
    session._closed = True
    thread.join(timeout=1)
    directory.cleanup()


def test_worker_session_reader_surfaces_invalid_frames_and_send_requires_live_process() -> None:
    directory = tempfile.TemporaryDirectory()
    session = _WorkerSession(_backend(), "worker-name", _spec(), directory, ())
    with pytest.raises(WorkerExecutionError, match="not running"):
        session.send(WorkerShutdownRequest())

    session._read_protocol(io.BytesIO(b"bad frame\n"))
    with pytest.raises(WorkerExecutionError, match="invalid protocol"):
        session.receive(0.2)

    session._kill_container = lambda: None
    session.close()


def test_worker_session_close_kills_process_after_wait_timeout() -> None:
    directory = tempfile.TemporaryDirectory()
    session = _WorkerSession(_backend(), "worker-name", _spec(), directory, ())
    process = _FakeProcess()

    def timeout_then_finish(timeout: float | None = None) -> int:
        process.wait_calls += 1
        if process.wait_calls == 1:
            raise subprocess.TimeoutExpired("podman", timeout)
        process.return_code = -9
        return -9

    process.wait = timeout_then_finish  # type: ignore[method-assign]
    session.process = cast(subprocess.Popen[bytes], process)
    session._kill_container = lambda: None
    session.close()
    assert process.killed is True
    assert process.wait_calls == 2


def test_worker_session_start_cleans_container_if_creation_returns_no_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    backend = _backend()
    directory = tempfile.TemporaryDirectory()
    session = _WorkerSession(backend, "worker-name", _spec(), directory, ())
    removed: list[str] = []
    monkeypatch.setattr(backend, "_run_checked", lambda *_args, **_kwargs: "")
    monkeypatch.setattr(backend, "_remove_container", lambda name: removed.append(name))

    with pytest.raises(WorkerExecutionError, match="no container ID"):
        session.start()
    assert removed == ["worker-name"]
    assert not Path(directory.name).exists()


def test_worker_session_start_inspects_before_attaching_and_close_cleans(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    backend = _backend()
    directory = tempfile.TemporaryDirectory()
    session = _WorkerSession(backend, "worker-name", _spec(), directory, ())
    inspected: list[tuple[str, tuple[tuple[str, str], ...]]] = []
    monkeypatch.setattr(backend, "_run_checked", lambda *_args, **_kwargs: "container-id")
    monkeypatch.setattr(
        backend,
        "_verify_container",
        lambda container, _policy, *, expected_binds, output_writable=False: inspected.append(
            (container, expected_binds)
        ),
    )
    process = _FakeProcess()
    monkeypatch.setattr(podman_module.subprocess, "Popen", lambda *_args, **_kwargs: process)
    session.start()
    assert inspected == [("container-id", ())]
    session._kill_container = lambda: None
    session.close()


def test_worker_session_wait_reports_timeout() -> None:
    directory = tempfile.TemporaryDirectory()
    session = _WorkerSession(_backend(), "worker-name", _spec(), directory, ())

    class TimeoutProcess(_FakeProcess):
        def wait(self, timeout: float | None = None) -> int:
            if self.wait_calls < 2:
                self.wait_calls += 1
                raise subprocess.TimeoutExpired("podman", timeout)
            return super().wait(timeout)

    session.process = cast(subprocess.Popen[bytes], TimeoutProcess())
    with pytest.raises(TimeoutError, match="shutdown acknowledgement"):
        session.wait(0.01)
    session._kill_container = lambda: None
    session.close()


def test_execute_isolated_plugin_test_completes_host_worker_exchange(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    backend = _backend()
    fake = _FakeSession()
    monkeypatch.setattr(
        podman_module,
        "verify_isolation_backend",
        lambda *_args: IsolationReadiness(
            backend_id=backend.backend_id,
            runtime_version="test",
            verified=True,
            enforced_controls=tuple(sorted(REQUIRED_ISOLATION_CONTROLS)),
        ),
    )
    monkeypatch.setattr(backend, "launch", lambda _spec: fake)

    provenance_path = tmp_path / "success.json"
    description, result, artifacts = execute_isolated_plugin_test(
        backend, _spec(), provenance_path=provenance_path
    )

    provenance = load_worker_execution_provenance(provenance_path)
    assert provenance.status == "succeeded"
    assert provenance.backend_verified is True
    assert provenance.backend_runtime_version == "test"
    assert provenance.worker_version == "0.2.0"
    assert provenance.plugin_name == "Demo voice plugin"
    assert provenance.result_status == result.status.value
    assert provenance.result_sha256 is not None
    assert provenance.exit_code == 0
    assert description.metadata.plugin_id == "demo.voice"
    assert result.status is ResultStatus.NO_ISSUE_OBSERVED
    assert result.measurements == {"passed": True}
    assert artifacts == ()
    assert [type(item) for item in fake.sent] == [
        WorkerDescribeRequest,
        WorkerExecuteRequest,
        WorkerShutdownRequest,
    ]
    assert fake.closed is True


def test_execute_isolated_plugin_test_rejects_worker_description_failure(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    backend = _backend()
    failure = WorkerFailure(request_id=REQUEST_ID, code="plugin_load_error", message="failed")
    fake = _FakeSession(description=failure)
    monkeypatch.setattr(
        podman_module,
        "verify_isolation_backend",
        lambda *_args: IsolationReadiness(
            backend_id=backend.backend_id,
            runtime_version="test",
            verified=True,
            enforced_controls=tuple(sorted(REQUIRED_ISOLATION_CONTROLS)),
        ),
    )
    monkeypatch.setattr(backend, "launch", lambda _spec: fake)

    provenance_path = tmp_path / "description-failure.json"
    with pytest.raises(WorkerExecutionError, match="plugin_load_error"):
        execute_isolated_plugin_test(backend, _spec(), provenance_path=provenance_path)
    provenance = load_worker_execution_provenance(provenance_path)
    assert provenance.status == "failed"
    assert provenance.failure_stage == "plugin_description"
    assert provenance.failure_type == "WorkerExecutionError"
    assert fake.closed is True


def test_execute_isolated_plugin_test_rejects_unverified_backend(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    backend = _backend()
    monkeypatch.setattr(
        podman_module,
        "verify_isolation_backend",
        lambda *_args: IsolationReadiness(
            backend_id=backend.backend_id,
            runtime_version="test",
            verified=False,
            enforced_controls=(),
        ),
    )
    provenance_path = tmp_path / "unverified-backend.json"
    with pytest.raises(PodmanBackendError, match="did not verify"):
        execute_isolated_plugin_test(backend, _spec(), provenance_path=provenance_path)
    provenance = load_worker_execution_provenance(provenance_path)
    assert provenance.status == "failed"
    assert provenance.failure_stage == "isolation_preflight"


def test_execute_isolated_plugin_test_rejects_bad_worker_response_ids(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    backend = _backend()

    class BadSession(_FakeSession):
        def send(self, message: object) -> None:
            super().send(message)
            if isinstance(message, WorkerDescribeRequest):
                self.responses[-1] = WorkerDescribeResponse(
                    request_id=REQUEST_ID,
                    metadata=_metadata(),
                    tests=[_descriptor()],
                )

    fake = BadSession()
    monkeypatch.setattr(
        podman_module,
        "verify_isolation_backend",
        lambda *_args: IsolationReadiness(
            backend_id=backend.backend_id,
            runtime_version="test",
            verified=True,
            enforced_controls=tuple(sorted(REQUIRED_ISOLATION_CONTROLS)),
        ),
    )
    monkeypatch.setattr(backend, "launch", lambda _spec: fake)
    provenance_path = tmp_path / "bad-response-id.json"
    with pytest.raises(WorkerExecutionError, match="description response"):
        execute_isolated_plugin_test(backend, _spec(), provenance_path=provenance_path)
    provenance = load_worker_execution_provenance(provenance_path)
    assert provenance.status == "failed"
    assert provenance.failure_stage == "plugin_description"


def test_execute_isolated_plugin_test_sends_cooperative_cancel_and_discards_result(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    backend = _backend()

    class CooperativeCancelSession(_FakeSession):
        def send(self, message: object) -> None:
            if isinstance(message, WorkerExecuteRequest):
                self.sent.append(message)
            elif isinstance(message, WorkerCancelRequest):
                self.sent.append(message)
                self.responses.append(WorkerCancelled(request_id=message.request_id))
            else:
                super().send(message)

    fake = CooperativeCancelSession()
    cancellation_event = threading.Event()
    cancellation_event.set()
    monkeypatch.setattr(
        podman_module,
        "verify_isolation_backend",
        lambda *_args: IsolationReadiness(
            backend_id=backend.backend_id,
            runtime_version="test",
            verified=True,
            enforced_controls=tuple(sorted(REQUIRED_ISOLATION_CONTROLS)),
        ),
    )
    monkeypatch.setattr(backend, "launch", lambda _spec: fake)

    with pytest.raises(WorkerExecutionCancelled, match="acknowledged"):
        execute_isolated_plugin_test(
            backend,
            _spec(),
            provenance_path=tmp_path / "cooperative-cancel.json",
            cancellation_event=cancellation_event,
        )

    provenance = load_worker_execution_provenance(tmp_path / "cooperative-cancel.json")
    assert provenance.status == "cancelled"
    assert provenance.failure_stage == "plugin_execution"
    assert any(isinstance(item, WorkerCancelRequest) for item in fake.sent)
    assert not any(isinstance(item, WorkerShutdownRequest) for item in fake.sent)
    assert fake.closed is True


def test_execute_isolated_plugin_test_terminates_non_cooperative_worker_after_grace(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    backend = _backend()

    class NonCooperativeSession(_FakeSession):
        def send(self, message: object) -> None:
            self.sent.append(message)
            if isinstance(message, WorkerDescribeRequest):
                self.responses.append(
                    WorkerDescribeResponse(
                        request_id=message.request_id,
                        metadata=_metadata(),
                        tests=[_descriptor()],
                    )
                )

        def receive(self, timeout: float) -> object:
            if not self.responses:
                time.sleep(timeout)
                raise TimeoutError("fake worker did not respond")
            return super().receive(timeout)

    fake = NonCooperativeSession()
    cancellation_event = threading.Event()
    cancellation_event.set()
    monkeypatch.setattr(podman_module, "_CANCEL_GRACE_SECONDS", 0.02)
    monkeypatch.setattr(
        podman_module,
        "verify_isolation_backend",
        lambda *_args: IsolationReadiness(
            backend_id=backend.backend_id,
            runtime_version="test",
            verified=True,
            enforced_controls=tuple(sorted(REQUIRED_ISOLATION_CONTROLS)),
        ),
    )
    monkeypatch.setattr(backend, "launch", lambda _spec: fake)

    with pytest.raises(WorkerExecutionCancelled, match="will be terminated"):
        execute_isolated_plugin_test(
            backend,
            _spec(),
            provenance_path=tmp_path / "non-cooperative-cancel.json",
            cancellation_event=cancellation_event,
        )

    provenance = load_worker_execution_provenance(tmp_path / "non-cooperative-cancel.json")
    assert provenance.status == "cancelled"
    assert provenance.failure_stage == "plugin_execution"
    assert any(isinstance(item, WorkerCancelRequest) for item in fake.sent)
    assert fake.closed is True


def test_execute_isolated_plugin_test_discards_result_when_cancel_is_requested_during_receive(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    backend = _backend()
    cancellation_event = threading.Event()

    class CancelDuringReceiveSession(_FakeSession):
        def receive(self, timeout: float) -> object:
            response = super().receive(timeout)
            if any(isinstance(item, WorkerExecuteRequest) for item in self.sent):
                cancellation_event.set()
            return response

    fake = CancelDuringReceiveSession()
    monkeypatch.setattr(
        podman_module,
        "verify_isolation_backend",
        lambda *_args: IsolationReadiness(
            backend_id=backend.backend_id,
            runtime_version="test",
            verified=True,
            enforced_controls=tuple(sorted(REQUIRED_ISOLATION_CONTROLS)),
        ),
    )
    monkeypatch.setattr(backend, "launch", lambda _spec: fake)

    with pytest.raises(WorkerExecutionCancelled, match="as cancellation was requested"):
        execute_isolated_plugin_test(
            backend,
            _spec(),
            provenance_path=tmp_path / "cancel-race.json",
            cancellation_event=cancellation_event,
        )

    provenance = load_worker_execution_provenance(tmp_path / "cancel-race.json")
    assert provenance.status == "cancelled"
    assert fake.closed is True


def _artifact_reference(
    payload: bytes, relative_path: str = "evidence/report.json"
) -> WorkerArtifactReference:
    return WorkerArtifactReference(
        relative_path=relative_path,
        display_name="report.json",
        media_type="application/json",
        size_bytes=len(payload),
        sha256=hashlib.sha256(payload).hexdigest(),
    )


def _artifact_spec(destination: Path, policy: IsolationPolicy | None = None) -> WorkerExecutionSpec:
    return WorkerExecutionSpec(
        plugin_id="demo.artifacts",
        test_id="demo.artifacts.write-export",
        project_name="Artifact broker unit test",
        granted_permissions=(PluginPermission.FILESYSTEM_WRITE,),
        policy=policy or IsolationPolicy(),
        artifact_directory=destination,
    )


def test_host_artifact_broker_copies_and_revalidates_declared_files(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    payload = b'{"artifact":"voxrigor","validated":true}\n'
    destination = tmp_path / "exports"
    spec = _artifact_spec(destination)
    reference = _artifact_reference(payload)

    def fake_podman_cp(command: list[str], **_kwargs: object) -> object:
        assert command[0:2] == ["podman", "cp"]
        assert command[2] == f"container-id:/output/{reference.relative_path}"
        Path(command[-1]).write_bytes(payload)
        return SimpleNamespace(returncode=0, stderr="")

    monkeypatch.setattr(podman_module.subprocess, "run", fake_podman_cp)
    exported = _backend()._export_artifacts("container-id", spec, (reference,))

    assert len(exported) == 1
    artifact = exported[0]
    assert artifact.reference == reference
    assert artifact.path.read_bytes() == payload
    assert artifact.path.is_file()
    assert not artifact.path.is_symlink()
    if os.name == "posix":
        assert artifact.path.stat().st_mode & 0o777 == 0o600
    assert artifact.path.is_relative_to(destination)
    assert len(list(destination.glob("run-*"))) == 1


def test_host_artifact_broker_discards_staging_when_hash_does_not_match(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    payload = b"expected"
    spec = _artifact_spec(tmp_path / "exports")
    reference = _artifact_reference(payload)

    def fake_podman_cp(command: list[str], **_kwargs: object) -> object:
        Path(command[-1]).write_bytes(b"tampered")
        return SimpleNamespace(returncode=0, stderr="")

    monkeypatch.setattr(podman_module.subprocess, "run", fake_podman_cp)
    with pytest.raises(WorkerExecutionError, match="hash did not match"):
        _backend()._export_artifacts("container-id", spec, (reference,))

    assert list((tmp_path / "exports").glob("run-*")) == []
    assert list((tmp_path / "exports").glob(".voxrigor-artifacts-*")) == []


def test_host_artifact_broker_enforces_aggregate_output_quota_before_copy(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    spec = _artifact_spec(tmp_path / "exports", IsolationPolicy(output_bytes=4096))
    first = WorkerArtifactReference(
        relative_path="a.bin",
        display_name="a.bin",
        media_type="application/octet-stream",
        size_bytes=3000,
        sha256="a" * 64,
    )
    second = WorkerArtifactReference(
        relative_path="b.bin",
        display_name="b.bin",
        media_type="application/octet-stream",
        size_bytes=1500,
        sha256="b" * 64,
    )
    monkeypatch.setattr(
        podman_module.subprocess,
        "run",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("copy should not run")),
    )

    with pytest.raises(WorkerExecutionError, match="output byte quota"):
        _backend()._export_artifacts("container-id", spec, (first, second))


def test_host_artifact_broker_rejects_artifacts_without_write_permission(
    tmp_path: Path,
) -> None:
    spec = WorkerExecutionSpec(
        plugin_id="demo.voice",
        test_id="demo.voice.diagnostic",
        project_name="No write permission",
        artifact_directory=tmp_path / "exports",
    )
    with pytest.raises(WorkerExecutionError, match="filesystem.write"):
        _backend()._export_artifacts("container-id", spec, (_artifact_reference(b"x"),))


def test_host_artifact_path_components_reject_unsafe_paths() -> None:
    assert RootlessPodmanBackend._safe_artifact_parts("evidence/report.json") == (
        "evidence",
        "report.json",
    )
    for path in ("", "../secret", "/absolute", "a//b", "a/./b", r"a\\b", "C:/temp", "a\x01b"):
        with pytest.raises(WorkerExecutionError, match="unsafe artifact path"):
            RootlessPodmanBackend._safe_artifact_parts(path)


def test_host_artifact_root_creates_nested_directories_and_rejects_relative_paths(
    tmp_path: Path,
) -> None:
    destination = tmp_path / "new" / "nested" / "exports"
    result = RootlessPodmanBackend._ensure_artifact_root(destination)
    assert result == destination
    assert destination.is_dir()
    assert RootlessPodmanBackend._ensure_artifact_root(destination) == destination

    with pytest.raises(WorkerExecutionError, match="absolute host path"):
        RootlessPodmanBackend._ensure_artifact_root(Path("relative/exports"))


def test_host_artifact_root_rejects_symlinks_and_regular_files(tmp_path: Path) -> None:
    real_directory = tmp_path / "real"
    real_directory.mkdir()
    symlink = tmp_path / "linked"
    try:
        symlink.symlink_to(real_directory, target_is_directory=True)
    except OSError:
        pytest.skip("Symlink creation is unavailable on this platform")
    with pytest.raises(WorkerExecutionError, match="symlinks"):
        RootlessPodmanBackend._ensure_artifact_root(symlink / "exports")

    file_path = tmp_path / "not-a-directory"
    file_path.write_text("file", encoding="utf-8")
    with pytest.raises(WorkerExecutionError, match="symlinks or non-directory"):
        RootlessPodmanBackend._ensure_artifact_root(file_path / "exports")


def test_host_artifact_export_handles_empty_missing_and_excess_manifests(
    tmp_path: Path,
) -> None:
    backend = _backend()
    assert backend._export_artifacts("container-id", _artifact_spec(tmp_path / "empty"), ()) == ()

    missing_destination = WorkerExecutionSpec(
        plugin_id="demo.artifacts",
        test_id="demo.artifacts.write-export",
        project_name="Missing destination",
        granted_permissions=(PluginPermission.FILESYSTEM_WRITE,),
    )
    with pytest.raises(WorkerExecutionError, match="No host artifact destination"):
        backend._export_artifacts("container-id", missing_destination, (_artifact_reference(b"x"),))

    payload = b""
    references = tuple(
        WorkerArtifactReference(
            relative_path=f"artifact-{index}.bin",
            display_name=f"artifact-{index}.bin",
            media_type="application/octet-stream",
            size_bytes=0,
            sha256=hashlib.sha256(payload).hexdigest(),
        )
        for index in range(33)
    )
    with pytest.raises(WorkerExecutionError, match="too many artifacts"):
        backend._export_artifacts("container-id", _artifact_spec(tmp_path / "many"), references)


def test_host_artifact_export_rejects_duplicate_and_invalid_manifest_entries(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    backend = _backend()
    destination = tmp_path / "exports"
    spec = _artifact_spec(destination)
    reference = _artifact_reference(b"x")
    with pytest.raises(WorkerExecutionError, match="duplicate artifact paths"):
        backend._export_artifacts("container-id", spec, (reference, reference))

    invalid_reference = WorkerArtifactReference.model_construct(
        relative_path="report.json",
        display_name="report.json",
        media_type="invalid media type",
        size_bytes=1,
        sha256="a" * 64,
    )
    with pytest.raises(WorkerExecutionError, match="invalid artifact metadata"):
        backend._export_artifacts("container-id", spec, (invalid_reference,))


@pytest.mark.parametrize(
    ("copy_result", "message"),
    [
        (SimpleNamespace(returncode=1, stderr="copy failed"), "could not copy"),
        (SimpleNamespace(returncode=0, stderr=""), "missing"),
    ],
)
def test_host_artifact_export_rejects_failed_or_missing_podman_copy(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    copy_result: object,
    message: str,
) -> None:
    backend = _backend()
    destination = tmp_path / "exports"
    reference = _artifact_reference(b"x")

    def fake_copy(command: list[str], **_kwargs: object) -> object:
        if message == "missing":
            return copy_result
        return copy_result

    monkeypatch.setattr(podman_module.subprocess, "run", fake_copy)
    monkeypatch.setattr(
        backend,
        "_inspect_worker_state",
        lambda _container_id: podman_module._WorkerContainerState(
            status="running",
            running=True,
            oom_killed=False,
            exit_code=None,
            error="",
        ),
    )
    with pytest.raises(WorkerExecutionError, match=message):
        backend._export_artifacts("container-id", _artifact_spec(destination), (reference,))
    assert list(destination.glob(".voxrigor-artifacts-*")) == []


def test_host_artifact_export_rejects_symlinked_and_non_regular_copies(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    outside = tmp_path / "outside.txt"
    outside.write_text("secret", encoding="utf-8")

    def fake_symlink_copy(command: list[str], **_kwargs: object) -> object:
        Path(command[-1]).symlink_to(outside)
        return SimpleNamespace(returncode=0, stderr="")

    monkeypatch.setattr(podman_module.subprocess, "run", fake_symlink_copy)
    with pytest.raises(WorkerExecutionError, match="not a regular file"):
        _backend()._export_artifacts(
            "container-id",
            _artifact_spec(tmp_path / "symlink-exports"),
            (_artifact_reference(b"secret"),),
        )

    def fake_directory_copy(command: list[str], **_kwargs: object) -> object:
        Path(command[-1]).mkdir()
        return SimpleNamespace(returncode=0, stderr="")

    monkeypatch.setattr(podman_module.subprocess, "run", fake_directory_copy)
    with pytest.raises(WorkerExecutionError, match="not a regular file"):
        _backend()._export_artifacts(
            "container-id",
            _artifact_spec(tmp_path / "directory-exports"),
            (_artifact_reference(b"secret"),),
        )


def test_host_artifact_export_rejects_size_mismatch_and_copy_timeout(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    reference = _artifact_reference(b"expected")

    def short_copy(command: list[str], **_kwargs: object) -> object:
        Path(command[-1]).write_bytes(b"short")
        return SimpleNamespace(returncode=0, stderr="")

    monkeypatch.setattr(podman_module.subprocess, "run", short_copy)
    with pytest.raises(WorkerExecutionError, match="size did not match"):
        _backend()._export_artifacts(
            "container-id",
            _artifact_spec(tmp_path / "short-exports"),
            (reference,),
        )

    def timeout_copy(*_args: object, **_kwargs: object) -> object:
        raise subprocess.TimeoutExpired("podman cp", timeout=30)

    monkeypatch.setattr(podman_module.subprocess, "run", timeout_copy)
    with pytest.raises(WorkerExecutionError, match="Could not copy declared worker artifact"):
        _backend()._export_artifacts(
            "container-id",
            _artifact_spec(tmp_path / "timeout-exports"),
            (reference,),
        )


def test_host_artifact_export_cleans_staging_if_publish_rename_fails(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    payload = b"complete"

    def fake_copy(command: list[str], **_kwargs: object) -> object:
        Path(command[-1]).write_bytes(payload)
        return SimpleNamespace(returncode=0, stderr="")

    monkeypatch.setattr(podman_module.subprocess, "run", fake_copy)
    monkeypatch.setattr(
        podman_module.os,
        "rename",
        lambda *_args: (_ for _ in ()).throw(OSError("rename failed")),
    )
    destination = tmp_path / "exports"
    with pytest.raises(OSError, match="rename failed"):
        _backend()._export_artifacts(
            "container-id",
            _artifact_spec(destination),
            (_artifact_reference(payload),),
        )
    assert list(destination.glob(".voxrigor-artifacts-*")) == []
    assert list(destination.glob("run-*")) == []


def test_host_artifact_root_surfaces_permission_errors(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    original_lstat = Path.lstat
    denied = tmp_path / "denied"

    def fake_lstat(path: Path) -> object:
        if path == denied:
            raise PermissionError("permission denied")
        return original_lstat(path)

    monkeypatch.setattr(Path, "lstat", fake_lstat)
    with pytest.raises(WorkerExecutionError, match="Could not inspect artifact destination"):
        RootlessPodmanBackend._ensure_artifact_root(denied / "exports")


def test_host_artifact_export_cleans_staging_on_podman_os_error(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    payload = b"artifact"

    def fake_copy(*_args: object, **_kwargs: object) -> object:
        raise OSError("podman unavailable")

    monkeypatch.setattr(podman_module.subprocess, "run", fake_copy)
    destination = tmp_path / "exports"
    with pytest.raises(WorkerExecutionError, match="Could not copy declared worker artifact"):
        _backend()._export_artifacts(
            "container-id",
            _artifact_spec(destination),
            (_artifact_reference(payload),),
        )
    assert list(destination.glob(".voxrigor-artifacts-*")) == []


@pytest.mark.parametrize(
    ("state", "expected"),
    [
        (
            {
                "Status": "exited",
                "Running": False,
                "OOMKilled": True,
                "ExitCode": 137,
                "Error": "",
            },
            WorkerExecutionOOMError,
        ),
        (
            {
                "Status": "exited",
                "Running": False,
                "OOMKilled": False,
                "ExitCode": 23,
                "Error": "plugin process exited unexpectedly",
            },
            WorkerExecutionCrashedError,
        ),
    ],
)
def test_worker_session_classifies_container_oom_and_crash(
    monkeypatch: pytest.MonkeyPatch,
    state: dict[str, object],
    expected: type[WorkerExecutionError],
) -> None:
    directory = tempfile.TemporaryDirectory()
    backend = _backend()
    session = _WorkerSession(backend, "worker-name", _spec(), directory, ())
    session.container_id = "container-id"
    monkeypatch.setattr(
        backend,
        "_inspect_worker_state",
        lambda _container_id: podman_module._WorkerContainerState(
            status=str(state["Status"]),
            running=bool(state["Running"]),
            oom_killed=bool(state["OOMKilled"]),
            exit_code=int(state["ExitCode"]),
            error=str(state["Error"]),
        ),
    )

    with pytest.raises(expected):
        raise session._failure_after_unexpected_exit(
            "worker protocol stream closed",
            process_exit_code=int(state["ExitCode"]),
        )
    session.container_id = None
    session._kill_container = lambda: None
    session.close()


def test_worker_session_classifies_missing_container_as_runtime_loss(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    directory = tempfile.TemporaryDirectory()
    backend = _backend()
    session = _WorkerSession(backend, "worker-name", _spec(), directory, ())
    session.container_id = "container-disappeared"

    def missing(_container_id: str) -> object:
        raise WorkerRuntimeLostError("worker container disappeared")

    monkeypatch.setattr(backend, "_inspect_worker_state", missing)
    with pytest.raises(WorkerRuntimeLostError, match="disappeared"):
        raise session._failure_after_unexpected_exit("worker stream closed")
    session.container_id = None
    session._kill_container = lambda: None
    session.close()


def test_worker_session_receive_classifies_oom_from_container_state(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    directory = tempfile.TemporaryDirectory()
    backend = _backend()
    session = _WorkerSession(backend, "worker-name", _spec(), directory, ())
    session.container_id = "oom-container"
    session._messages.put(None)
    monkeypatch.setattr(
        backend,
        "_inspect_worker_state",
        lambda _container_id: podman_module._WorkerContainerState(
            status="exited",
            running=False,
            oom_killed=True,
            exit_code=137,
            error="",
        ),
    )

    with pytest.raises(WorkerExecutionOOMError):
        session.receive(0.2)
    session.container_id = None
    session._kill_container = lambda: None
    session.close()


def test_backend_inspects_container_termination_state(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    backend = _backend()
    inspect = {
        "State": {
            "Status": "exited",
            "Running": False,
            "OOMKilled": True,
            "ExitCode": 137,
            "Error": "oom-killed",
        }
    }
    monkeypatch.setattr(
        podman_module.subprocess,
        "run",
        lambda *_args, **_kwargs: SimpleNamespace(
            returncode=0,
            stdout=json.dumps([inspect]),
            stderr="",
        ),
    )

    state = backend._inspect_worker_state("container-id")
    assert state.status == "exited"
    assert state.running is False
    assert state.oom_killed is True
    assert state.exit_code == 137
    assert state.error == "oom-killed"


@pytest.mark.parametrize(
    "error_text",
    ["no such container: worker", "cannot connect to Podman service"],
)
def test_backend_classifies_missing_container_or_runtime_unavailable(
    monkeypatch: pytest.MonkeyPatch,
    error_text: str,
) -> None:
    monkeypatch.setattr(
        podman_module.subprocess,
        "run",
        lambda *_args, **_kwargs: SimpleNamespace(
            returncode=125,
            stdout="",
            stderr=error_text,
        ),
    )
    with pytest.raises(WorkerRuntimeLostError, match="disappeared or Podman could not inspect"):
        _backend()._inspect_worker_state("container-id")


def test_worker_session_reports_cleanup_failure_with_specific_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    directory = tempfile.TemporaryDirectory()
    session = _WorkerSession(_backend(), "worker-name", _spec(), directory, ())
    monkeypatch.setattr(
        session.backend,
        "_remove_container",
        lambda _container: (_ for _ in ()).throw(PodmanBackendError("runtime unavailable")),
    )
    session.container_id = "worker-container"

    with pytest.raises(WorkerCleanupError, match="Could not confirm removal"):
        session.close()
    assert not Path(directory.name).exists()


def test_worker_session_can_retry_after_transient_cleanup_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    directory = tempfile.TemporaryDirectory()
    backend = _backend()
    session = _WorkerSession(backend, "worker-name", _spec(), directory, ())
    session.container_id = "worker-container"
    removal_attempts: list[str] = []

    monkeypatch.setattr(
        podman_module.subprocess,
        "run",
        lambda *_args, **_kwargs: SimpleNamespace(returncode=0, stdout="", stderr=""),
    )

    def fail_once(container_id: str) -> None:
        removal_attempts.append(container_id)
        if len(removal_attempts) == 1:
            raise PodmanBackendError("transient runtime error")

    monkeypatch.setattr(backend, "_remove_container", fail_once)

    with pytest.raises(WorkerCleanupError, match="Could not confirm removal"):
        session.close()

    assert session._closed is False
    assert session.container_id == "worker-container"
    assert not Path(directory.name).exists()

    session.close()
    assert session._closed is True
    assert session.container_id is None
    assert removal_attempts == ["worker-container", "worker-container"]

    # A fully cleaned session remains idempotently closed.
    session.close()
    assert removal_attempts == ["worker-container", "worker-container"]


def test_execute_isolated_plugin_test_does_not_publish_artifacts_when_session_cleanup_fails(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    backend = _backend()
    reference = _artifact_reference(b"validated artifact")

    class ArtifactSessionWithCleanupFailure(_FakeSession):
        def __init__(self) -> None:
            super().__init__()
            self.container_id = "test-container"

        def send(self, message: object) -> None:
            if isinstance(message, WorkerDescribeRequest):
                self.sent.append(message)
                self.responses.append(
                    WorkerDescribeResponse(
                        request_id=message.request_id,
                        metadata=PluginMetadata(
                            plugin_id=message.plugin_id,
                            name="Demo artifact plugin",
                            version="0.1.0",
                            api_version=PLUGIN_API_VERSION,
                            publisher="VoxRigor worker tests",
                            description="Metadata used by the artifact cleanup regression.",
                            required_permissions=[PluginPermission.FILESYSTEM_WRITE],
                        ),
                        tests=[
                            Descriptor(
                                test_id=f"{message.plugin_id}.write-export",
                                version="0.1.0",
                                name="Write artifact",
                                category="worker_test",
                                description="Produces a declared artifact for cleanup testing.",
                            )
                        ],
                    )
                )
                return
            if isinstance(message, WorkerExecuteRequest):
                self.sent.append(message)
                self.responses.append(
                    WorkerExecuteResponse(
                        request_id=message.request_id,
                        plugin_id=message.plugin_id,
                        test_id=message.test_id,
                        status=ResultStatus.NO_ISSUE_OBSERVED,
                        measurements={"passed": True},
                        sample_accounting=WorkerSampleAccounting(),
                        artifacts=(reference,),
                    )
                )
                return
            super().send(message)

        def __exit__(self, *_args: object) -> None:
            self.closed = True
            raise WorkerCleanupError("Could not confirm removal of the worker container")

    fake = ArtifactSessionWithCleanupFailure()
    staged_export = object()
    discarded: list[object] = []

    monkeypatch.setattr(
        podman_module,
        "verify_isolation_backend",
        lambda *_args: IsolationReadiness(
            backend_id=backend.backend_id,
            runtime_version="test",
            verified=True,
            enforced_controls=tuple(sorted(REQUIRED_ISOLATION_CONTROLS)),
        ),
    )
    monkeypatch.setattr(backend, "launch", lambda _spec: fake)
    monkeypatch.setattr(backend, "_stage_artifacts", lambda *_args: staged_export)
    monkeypatch.setattr(
        backend,
        "_publish_staged_artifacts",
        lambda *_args: pytest.fail("artifacts must not publish before confirmed worker cleanup"),
    )
    monkeypatch.setattr(
        backend,
        "_discard_staged_artifacts",
        lambda staged: discarded.append(staged),
    )

    destination = tmp_path / "exports"
    provenance_path = tmp_path / "cleanup-before-artifact-publication.json"
    with pytest.raises(WorkerCleanupError, match="Could not confirm removal"):
        execute_isolated_plugin_test(
            backend,
            _artifact_spec(destination),
            provenance_path=provenance_path,
        )

    provenance = load_worker_execution_provenance(provenance_path)
    assert provenance.status == "failed"
    assert provenance.failure_stage == "worker_shutdown"
    assert provenance.failure_type == "WorkerCleanupError"
    assert len(provenance.declared_artifacts) == 1
    assert provenance.published_artifacts == ()
    assert discarded == [staged_export]
    assert fake.closed is True


@pytest.mark.parametrize(
    ("failure_point", "fail_rollback"),
    [
        ("publication_record", False),
        ("success_record", False),
        ("publication_record", True),
    ],
)
def test_execute_isolated_plugin_test_rolls_back_artifacts_when_provenance_commit_fails(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    failure_point: str,
    fail_rollback: bool,
) -> None:
    backend = _backend()
    destination = tmp_path / "exports"
    reference = _artifact_reference(b"validated artifact")
    stage_root = destination / ".voxrigor-artifacts-private"
    final_root = destination / "run-provenance-failure"
    artifact_path = stage_root / "evidence" / "report.json"
    artifact_path.parent.mkdir(parents=True)
    artifact_path.write_bytes(b"validated artifact")
    staged_export = podman_module._StagedArtifactExport(
        stage_root=stage_root,
        final_root=final_root,
        artifacts=(podman_module.ValidatedWorkerArtifact(reference, artifact_path),),
    )

    class ArtifactSession(_FakeSession):
        def __init__(self) -> None:
            super().__init__()
            self.container_id = "test-container"

        def send(self, message: object) -> None:
            if isinstance(message, WorkerDescribeRequest):
                self.sent.append(message)
                self.responses.append(
                    WorkerDescribeResponse(
                        request_id=message.request_id,
                        metadata=PluginMetadata(
                            plugin_id=message.plugin_id,
                            name="Demo artifact plugin",
                            version="0.1.0",
                            api_version=PLUGIN_API_VERSION,
                            publisher="VoxRigor worker tests",
                            description="Metadata used by provenance rollback regression.",
                            required_permissions=[PluginPermission.FILESYSTEM_WRITE],
                        ),
                        tests=[
                            Descriptor(
                                test_id=f"{message.plugin_id}.write-export",
                                version="0.1.0",
                                name="Write artifact",
                                category="worker_test",
                                description="Produces an artifact for provenance rollback testing.",
                            )
                        ],
                    )
                )
                return
            if isinstance(message, WorkerExecuteRequest):
                self.sent.append(message)
                self.responses.append(
                    WorkerExecuteResponse(
                        request_id=message.request_id,
                        plugin_id=message.plugin_id,
                        test_id=message.test_id,
                        status=ResultStatus.NO_ISSUE_OBSERVED,
                        measurements={"passed": True},
                        sample_accounting=WorkerSampleAccounting(),
                        artifacts=(reference,),
                    )
                )
                return
            super().send(message)

    fake = ArtifactSession()
    monkeypatch.setattr(
        podman_module,
        "verify_isolation_backend",
        lambda *_args: IsolationReadiness(
            backend_id=backend.backend_id,
            runtime_version="test",
            verified=True,
            enforced_controls=tuple(sorted(REQUIRED_ISOLATION_CONTROLS)),
        ),
    )
    monkeypatch.setattr(backend, "launch", lambda _spec: fake)
    monkeypatch.setattr(backend, "_stage_artifacts", lambda *_args: staged_export)
    if fail_rollback:

        def reject_rollback(_staged: object) -> None:
            raise WorkerCleanupError("simulated artifact rollback failure")

        monkeypatch.setattr(backend, "_discard_staged_artifacts", reject_rollback)

    original_persist = podman_module._persist_worker_provenance
    injected = False

    def fail_once(
        path: Path,
        provenance: podman_module.WorkerExecutionProvenance,
        **updates: object,
    ) -> podman_module.WorkerExecutionProvenance:
        nonlocal injected
        should_fail = (
            failure_point == "publication_record" and bool(updates.get("published_artifacts"))
        ) or (failure_point == "success_record" and updates.get("status") == "succeeded")
        if should_fail and not injected:
            injected = True
            raise RuntimeError(f"simulated {failure_point} persistence failure")
        return original_persist(path, provenance, **updates)

    monkeypatch.setattr(podman_module, "_persist_worker_provenance", fail_once)
    provenance_path = tmp_path / f"{failure_point}-rollback.json"

    with pytest.raises(RuntimeError, match=f"simulated {failure_point}") as captured:
        execute_isolated_plugin_test(
            backend,
            _artifact_spec(destination),
            provenance_path=provenance_path,
        )

    assert injected is True
    assert fake.closed is True
    assert not stage_root.exists()
    provenance = load_worker_execution_provenance(provenance_path)
    assert provenance.status == "failed"
    assert provenance.failure_stage == "worker_shutdown"
    assert provenance.failure_type == "RuntimeError"
    assert len(provenance.declared_artifacts) == 1
    if fail_rollback:
        assert final_root.is_dir()
        assert len(provenance.published_artifacts) == 1
        assert any(
            "artifact rollback could not be confirmed" in note.lower()
            for note in captured.value.__notes__
        )
    else:
        assert not final_root.exists()
        assert list(destination.iterdir()) == []
        assert provenance.published_artifacts == ()


@pytest.mark.parametrize(
    (
        "failure_mode",
        "expected_exception",
        "expected_status",
        "expected_failure_type",
        "expected_exit_code",
    ),
    [
        ("shutdown_ack_timeout", TimeoutError, "timed_out", "TimeoutError", None),
        (
            "shutdown_exit_nonzero",
            WorkerExecutionCrashedError,
            "failed",
            "WorkerExecutionCrashedError",
            23,
        ),
    ],
)
def test_execute_isolated_plugin_test_discards_staged_artifacts_on_shutdown_failure(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    failure_mode: str,
    expected_exception: type[BaseException],
    expected_status: str,
    expected_failure_type: str,
    expected_exit_code: int | None,
) -> None:
    backend = _backend()
    destination = tmp_path / "shutdown-failure-exports"
    reference = _artifact_reference(b"validated artifact")
    stage_root = destination / ".voxrigor-artifacts-private"
    final_root = destination / "run-shutdown-failure"
    artifact_path = stage_root / "evidence" / "report.json"
    artifact_path.parent.mkdir(parents=True)
    artifact_path.write_bytes(b"validated artifact")
    staged_export = podman_module._StagedArtifactExport(
        stage_root=stage_root,
        final_root=final_root,
        artifacts=(podman_module.ValidatedWorkerArtifact(reference, artifact_path),),
    )

    class FailingShutdownSession(_FakeSession):
        def __init__(self) -> None:
            super().__init__()
            self.container_id = "test-container"

        def send(self, message: object) -> None:
            if isinstance(message, WorkerDescribeRequest):
                self.sent.append(message)
                self.responses.append(
                    WorkerDescribeResponse(
                        request_id=message.request_id,
                        metadata=PluginMetadata(
                            plugin_id=message.plugin_id,
                            name="Demo artifact plugin",
                            version="0.1.0",
                            api_version=PLUGIN_API_VERSION,
                            publisher="VoxRigor worker tests",
                            description="Metadata used by shutdown recovery regression.",
                            required_permissions=[PluginPermission.FILESYSTEM_WRITE],
                        ),
                        tests=[
                            Descriptor(
                                test_id=f"{message.plugin_id}.write-export",
                                version="0.1.0",
                                name="Write artifact",
                                category="worker_test",
                                description="Produces a staged artifact before shutdown.",
                            )
                        ],
                    )
                )
                return
            if isinstance(message, WorkerExecuteRequest):
                self.sent.append(message)
                self.responses.append(
                    WorkerExecuteResponse(
                        request_id=message.request_id,
                        plugin_id=message.plugin_id,
                        test_id=message.test_id,
                        status=ResultStatus.NO_ISSUE_OBSERVED,
                        measurements={"passed": True},
                        sample_accounting=WorkerSampleAccounting(),
                        artifacts=(reference,),
                    )
                )
                return
            super().send(message)

        def receive(self, timeout: float) -> object:
            if failure_mode == "shutdown_ack_timeout" and any(
                isinstance(item, WorkerShutdownRequest) for item in self.sent
            ):
                raise TimeoutError("simulated worker shutdown acknowledgement timeout")
            return super().receive(timeout)

        def wait(self, timeout: float) -> int:
            if failure_mode == "shutdown_exit_nonzero":
                return 23
            return super().wait(timeout)

        def _failure_after_unexpected_exit(
            self,
            message: str,
            *,
            process_exit_code: int | None = None,
        ) -> WorkerExecutionCrashedError:
            return WorkerExecutionCrashedError(
                message,
                exit_code=process_exit_code if process_exit_code is not None else 23,
            )

    fake = FailingShutdownSession()
    monkeypatch.setattr(
        podman_module,
        "verify_isolation_backend",
        lambda *_args: IsolationReadiness(
            backend_id=backend.backend_id,
            runtime_version="test",
            verified=True,
            enforced_controls=tuple(sorted(REQUIRED_ISOLATION_CONTROLS)),
        ),
    )
    monkeypatch.setattr(backend, "launch", lambda _spec: fake)
    monkeypatch.setattr(backend, "_stage_artifacts", lambda *_args: staged_export)

    provenance_path = tmp_path / f"{failure_mode}.json"
    with pytest.raises(expected_exception):
        execute_isolated_plugin_test(
            backend,
            _artifact_spec(destination),
            provenance_path=provenance_path,
        )

    assert fake.closed is True
    assert any(isinstance(item, WorkerShutdownRequest) for item in fake.sent)
    assert not stage_root.exists()
    assert not final_root.exists()
    assert list(destination.iterdir()) == []

    provenance = load_worker_execution_provenance(provenance_path)
    assert provenance.status == expected_status
    assert provenance.failure_stage == "worker_shutdown"
    assert provenance.failure_type == expected_failure_type
    assert provenance.exit_code == expected_exit_code
    assert len(provenance.declared_artifacts) == 1
    assert provenance.published_artifacts == ()


def test_execute_isolated_plugin_test_discards_artifacts_on_host_interrupt_during_shutdown(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    backend = _backend()
    destination = tmp_path / "interrupt-exports"
    reference = _artifact_reference(b"validated artifact")
    stage_root = destination / ".voxrigor-artifacts-private"
    final_root = destination / "run-host-interrupt"
    artifact_path = stage_root / "evidence" / "report.json"
    artifact_path.parent.mkdir(parents=True)
    artifact_path.write_bytes(b"validated artifact")
    staged_export = podman_module._StagedArtifactExport(
        stage_root=stage_root,
        final_root=final_root,
        artifacts=(podman_module.ValidatedWorkerArtifact(reference, artifact_path),),
    )

    class InterruptedShutdownSession(_FakeSession):
        def __init__(self) -> None:
            super().__init__()
            self.container_id = "test-container"

        def send(self, message: object) -> None:
            if isinstance(message, WorkerDescribeRequest):
                self.sent.append(message)
                self.responses.append(
                    WorkerDescribeResponse(
                        request_id=message.request_id,
                        metadata=PluginMetadata(
                            plugin_id=message.plugin_id,
                            name="Demo artifact plugin",
                            version="0.1.0",
                            api_version=PLUGIN_API_VERSION,
                            publisher="VoxRigor worker tests",
                            description="Metadata used by host-interruption recovery regression.",
                            required_permissions=[PluginPermission.FILESYSTEM_WRITE],
                        ),
                        tests=[
                            Descriptor(
                                test_id=f"{message.plugin_id}.write-export",
                                version="0.1.0",
                                name="Write artifact",
                                category="worker_test",
                                description="Produces an artifact before host interruption.",
                            )
                        ],
                    )
                )
                return
            if isinstance(message, WorkerExecuteRequest):
                self.sent.append(message)
                self.responses.append(
                    WorkerExecuteResponse(
                        request_id=message.request_id,
                        plugin_id=message.plugin_id,
                        test_id=message.test_id,
                        status=ResultStatus.NO_ISSUE_OBSERVED,
                        measurements={"passed": True},
                        sample_accounting=WorkerSampleAccounting(),
                        artifacts=(reference,),
                    )
                )
                return
            if isinstance(message, WorkerShutdownRequest):
                self.sent.append(message)
                raise KeyboardInterrupt()
            super().send(message)

    fake = InterruptedShutdownSession()
    monkeypatch.setattr(
        podman_module,
        "verify_isolation_backend",
        lambda *_args: IsolationReadiness(
            backend_id=backend.backend_id,
            runtime_version="test",
            verified=True,
            enforced_controls=tuple(sorted(REQUIRED_ISOLATION_CONTROLS)),
        ),
    )
    monkeypatch.setattr(backend, "launch", lambda _spec: fake)
    monkeypatch.setattr(backend, "_stage_artifacts", lambda *_args: staged_export)

    provenance_path = tmp_path / "host-interrupt.json"
    with pytest.raises(KeyboardInterrupt):
        execute_isolated_plugin_test(
            backend,
            _artifact_spec(destination),
            provenance_path=provenance_path,
        )

    assert fake.closed is True
    assert any(isinstance(item, WorkerShutdownRequest) for item in fake.sent)
    assert not stage_root.exists()
    assert not final_root.exists()
    assert list(destination.iterdir()) == []

    provenance = load_worker_execution_provenance(provenance_path)
    assert provenance.status == "failed"
    assert provenance.failure_stage == "worker_shutdown"
    assert provenance.failure_type == "KeyboardInterrupt"
    assert len(provenance.declared_artifacts) == 1
    assert provenance.published_artifacts == ()


@pytest.mark.skipif(
    os.name != "posix"
    or not hasattr(os, "O_NOFOLLOW")
    or not hasattr(os, "O_DIRECTORY")
    or os.open not in getattr(os, "supports_dir_fd", set()),
    reason="Descriptor-relative no-follow open is available only on supported POSIX hosts",
)
def test_copy_staged_inputs_rejects_final_component_symlink_swap_at_open(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    source = tmp_path / "sample.wav"
    source.write_bytes(b"expected")
    outside = tmp_path / "outside-secret.wav"
    outside.write_bytes(b"must never be staged")
    reference = StagedInputReference(
        input_id="input-audio-final-symlink-swap",
        sha256=hashlib.sha256(b"expected").hexdigest(),
        size_bytes=len(b"expected"),
        media_kind="audio",
        display_name="sample.wav",
    )
    original_open = os.open
    original_supports_dir_fd = os.supports_dir_fd
    swapped = False

    def replace_with_symlink_then_open(
        path: str | bytes | os.PathLike[str] | os.PathLike[bytes],
        flags: int,
        *,
        dir_fd: int | None = None,
    ) -> int:
        nonlocal swapped
        if dir_fd is not None and path == source.name and not swapped:
            # This occurs after path-component checks and immediately before
            # the final descriptor-relative open.
            source.unlink()
            source.symlink_to(outside)
            swapped = True
        if dir_fd is None:
            return original_open(path, flags)
        return original_open(path, flags, dir_fd=dir_fd)

    monkeypatch.setattr(podman_module.os, "open", replace_with_symlink_then_open)
    monkeypatch.setattr(
        podman_module.os,
        "supports_dir_fd",
        set(original_supports_dir_fd) | {replace_with_symlink_then_open},
    )

    with pytest.raises(WorkerExecutionError, match="without following links"):
        RootlessPodmanBackend._copy_staged_inputs(
            (HostStagedInput(reference=reference, source_path=source),)
        )

    assert swapped is True


def test_host_artifact_export_classifies_missing_container_after_copy_failure(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    backend = _backend()
    reference = _artifact_reference(b"artifact")
    destination = tmp_path / "runtime-lost-exports"

    monkeypatch.setattr(
        podman_module.subprocess,
        "run",
        lambda *_args, **_kwargs: SimpleNamespace(
            returncode=125,
            stdout="",
            stderr="Error: no such container: worker",
        ),
    )

    def missing_container(_container_id: str) -> object:
        raise WorkerRuntimeLostError("The isolated worker container disappeared")

    monkeypatch.setattr(backend, "_inspect_worker_state", missing_container)

    with pytest.raises(WorkerRuntimeLostError, match="container disappeared"):
        backend._export_artifacts(
            "worker-container",
            _artifact_spec(destination),
            (reference,),
        )

    assert list(destination.glob(".voxrigor-artifacts-*")) == []
    assert list(destination.glob("run-*")) == []


@pytest.mark.parametrize(
    ("container_state", "expected_error"),
    [
        (
            podman_module._WorkerContainerState(
                status="exited",
                running=False,
                oom_killed=True,
                exit_code=137,
                error="oom-killed",
            ),
            WorkerExecutionOOMError,
        ),
        (
            podman_module._WorkerContainerState(
                status="exited",
                running=False,
                oom_killed=False,
                exit_code=23,
                error="worker exited unexpectedly",
            ),
            WorkerExecutionCrashedError,
        ),
    ],
)
def test_host_artifact_export_preserves_oom_and_crash_classification(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    container_state: podman_module._WorkerContainerState,
    expected_error: type[WorkerExecutionError],
) -> None:
    backend = _backend()
    destination = tmp_path / "failed-worker-exports"
    reference = _artifact_reference(b"artifact")

    monkeypatch.setattr(
        podman_module.subprocess,
        "run",
        lambda *_args, **_kwargs: SimpleNamespace(
            returncode=125,
            stdout="",
            stderr="container is not running",
        ),
    )
    monkeypatch.setattr(
        backend,
        "_inspect_worker_state",
        lambda _container_id: container_state,
    )

    with pytest.raises(expected_error):
        backend._export_artifacts(
            "worker-container",
            _artifact_spec(destination),
            (reference,),
        )

    assert list(destination.glob(".voxrigor-artifacts-*")) == []
    assert list(destination.glob("run-*")) == []
