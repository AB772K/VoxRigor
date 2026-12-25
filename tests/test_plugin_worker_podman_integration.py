from __future__ import annotations

import errno
import hashlib
import os
import socket
import subprocess
import tempfile
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from voxrigor.models import ProjectManifest
from voxrigor.plugin_worker import podman as podman_module
from voxrigor.plugin_worker.isolation import IsolationPolicy
from voxrigor.plugin_worker.podman import (
    PodmanBackendError,
    RootlessPodmanBackend,
    WorkerCleanupError,
    WorkerExecutionCancelled,
    WorkerExecutionCrashedError,
    WorkerExecutionError,
    WorkerExecutionOOMError,
    WorkerExecutionSpec,
    WorkerRuntimeLostError,
    execute_isolated_plugin_test,
)
from voxrigor.plugin_worker.provenance import load_worker_execution_provenance
from voxrigor.plugins import EnabledPluginConfig, PluginConfig, PluginPermission
from voxrigor.plugins_cli import plugins_app
from voxrigor.reporting import load_report

pytestmark = pytest.mark.skipif(
    not os.environ.get("VOXRIGOR_PODMAN_WORKER_IMAGE"),
    reason="Requires the opt-in real rootless Podman integration environment",
)


def test_real_rootless_worker_denies_host_file_and_host_loopback_access(
    tmp_path: Path,
) -> None:
    image = os.environ["VOXRIGOR_PODMAN_WORKER_IMAGE"]
    backend = RootlessPodmanBackend(worker_image=image)

    with tempfile.NamedTemporaryFile(prefix="voxrigor-host-sentinel-", mode="w") as sentinel:
        sentinel.write("host-only-secret-sentinel")
        sentinel.flush()

        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen(1)
            host_port = listener.getsockname()[1]

            spec = WorkerExecutionSpec(
                plugin_id="demo.voice",
                test_id="demo.voice.worker-boundary-probe",
                project_name=f"{sentinel.name}|{host_port}",
            )
            provenance_path = tmp_path / "boundary-probe.json"
            description, result, artifacts = execute_isolated_plugin_test(
                backend, spec, provenance_path=provenance_path
            )

    assert description.metadata.plugin_id == "demo.voice"
    assert result.plugin_id == "demo.voice"
    assert result.test_id == "demo.voice.worker-boundary-probe"
    assert result.measurements["host_sentinel_readable"] is False
    assert result.measurements["host_loopback_reachable"] is False
    assert result.status.value == "inconclusive"
    assert artifacts == ()
    provenance = load_worker_execution_provenance(provenance_path)
    assert provenance.status == "succeeded"
    assert provenance.backend_verified is True
    assert provenance.result_sha256 is not None


def _request_cancellation_when_worker_is_running(
    cancellation_event: threading.Event,
    worker_future: Future[object],
) -> None:
    """Wait for the one-shot worker container, then request cancellation."""

    deadline = time.monotonic() + 45
    while time.monotonic() < deadline:
        if worker_future.done():
            # Surface an early worker failure rather than masking it as a
            # cancellation-test timeout.
            worker_future.result()
            raise AssertionError("Worker completed before the cancellation request was sent")

        completed = subprocess.run(
            [
                "podman",
                "ps",
                "--filter",
                "name=voxrigor-plugin-",
                "--format",
                "{{.Names}}",
            ],
            capture_output=True,
            text=True,
            check=False,
            timeout=5,
        )
        assert completed.returncode == 0, completed.stderr
        if completed.stdout.strip():
            # Allow the describe handshake and test call to enter the plugin
            # before sending the control frame.
            time.sleep(1.5)
            cancellation_event.set()
            return
        time.sleep(0.2)

    cancellation_event.set()
    raise AssertionError("No running plugin worker container appeared for cancellation")


def _assert_no_worker_containers_remain() -> None:
    """Ensure cancellation cleanup removed the isolated worker container."""

    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        completed = subprocess.run(
            [
                "podman",
                "ps",
                "--all",
                "--filter",
                "name=voxrigor-plugin-",
                "--format",
                "{{.ID}}",
            ],
            capture_output=True,
            text=True,
            check=False,
            timeout=5,
        )
        assert completed.returncode == 0, completed.stderr
        if not completed.stdout.strip():
            return
        time.sleep(0.2)
    raise AssertionError("A plugin worker container remained after cancellation cleanup")


def _run_real_worker_cancellation_probe(test_id: str, expected_error: str) -> None:
    image = os.environ["VOXRIGOR_PODMAN_WORKER_IMAGE"]
    backend = RootlessPodmanBackend(worker_image=image)
    cancellation_event = threading.Event()
    spec = WorkerExecutionSpec(
        plugin_id="demo.voice",
        test_id=test_id,
        project_name=f"Real Podman cancellation probe: {test_id}",
        policy=IsolationPolicy(wall_time_seconds=30, cpu_time_seconds=30),
    )

    with tempfile.TemporaryDirectory(prefix="voxrigor-provenance-") as provenance_directory:
        provenance_path = Path(provenance_directory) / "cancellation.json"
        with ThreadPoolExecutor(max_workers=1) as executor:
            worker_future = executor.submit(
                execute_isolated_plugin_test,
                backend,
                spec,
                provenance_path=provenance_path,
                cancellation_event=cancellation_event,
            )
            _request_cancellation_when_worker_is_running(cancellation_event, worker_future)
            with pytest.raises(WorkerExecutionCancelled, match=expected_error):
                worker_future.result(timeout=20)

        provenance = load_worker_execution_provenance(provenance_path)
        assert provenance.status == "cancelled"
        assert provenance.failure_stage == "plugin_execution"

    _assert_no_worker_containers_remain()


def test_real_rootless_worker_honours_cooperative_cancellation() -> None:
    _run_real_worker_cancellation_probe(
        "demo.voice.cooperative-cancellation-probe",
        "acknowledged the operator",
    )


def test_real_rootless_worker_terminates_non_cooperative_plugin() -> None:
    _run_real_worker_cancellation_probe(
        "demo.voice.noncooperative-cancellation-probe",
        "did not acknowledge cancellation within the grace period",
    )


def test_real_rootless_worker_exports_host_validated_artifact(tmp_path) -> None:
    image = os.environ["VOXRIGOR_PODMAN_WORKER_IMAGE"]
    backend = RootlessPodmanBackend(worker_image=image)
    destination = tmp_path / "artifact-output"
    expected = b'{"artifact":"voxrigor","validated":true}\n'

    spec = WorkerExecutionSpec(
        plugin_id="demo.artifacts",
        test_id="demo.artifacts.write-export",
        project_name="Real rootless Podman artifact-export probe",
        granted_permissions=(PluginPermission.FILESYSTEM_WRITE,),
        policy=IsolationPolicy(output_bytes=1_048_576),
        artifact_directory=destination,
    )
    provenance_path = tmp_path / "artifact-probe.json"
    description, result, artifacts = execute_isolated_plugin_test(
        backend, spec, provenance_path=provenance_path
    )
    provenance = load_worker_execution_provenance(provenance_path)
    assert provenance.status == "succeeded"
    assert len(provenance.declared_artifacts) == 1
    assert len(provenance.published_artifacts) == 1

    assert description.metadata.plugin_id == "demo.artifacts"
    assert result.plugin_id == "demo.artifacts"
    assert result.artifacts[0].relative_path == "evidence/probe.json"
    assert len(artifacts) == 1
    assert artifacts[0].reference == result.artifacts[0]
    exported = artifacts[0]
    assert exported.path.is_file()
    assert not exported.path.is_symlink()
    assert exported.path.read_bytes() == expected
    assert exported.reference.sha256 == hashlib.sha256(expected).hexdigest()
    assert exported.reference.size_bytes == len(expected)
    assert exported.reference.media_type == "application/json"
    assert exported.path.parent.name == "evidence"
    assert exported.path.is_relative_to(destination)
    assert exported.path.stat().st_mode & 0o777 == 0o600
    run_directory = exported.path.parent.parent
    assert run_directory.is_dir()
    assert run_directory.stat().st_mode & 0o777 == 0o700
    assert exported.path.stat().st_nlink == 1


def test_real_rootless_worker_classifies_unexpected_process_crash(tmp_path: Path) -> None:
    backend = RootlessPodmanBackend(worker_image=os.environ["VOXRIGOR_PODMAN_WORKER_IMAGE"])
    spec = WorkerExecutionSpec(
        plugin_id="demo.voice",
        test_id="demo.voice.worker-crash-probe",
        project_name="Real rootless worker crash classification probe",
        policy=IsolationPolicy(wall_time_seconds=30, cpu_time_seconds=30),
    )

    provenance_path = tmp_path / "crash-probe.json"
    with pytest.raises(WorkerExecutionCrashedError) as captured:
        execute_isolated_plugin_test(backend, spec, provenance_path=provenance_path)

    provenance = load_worker_execution_provenance(provenance_path)
    assert provenance.status == "failed"
    assert provenance.failure_type == "WorkerExecutionCrashedError"
    assert provenance.failure_stage == "plugin_execution"
    assert provenance.exit_code == 23
    assert captured.value.exit_code == 23
    _assert_no_worker_containers_remain()


def test_real_rootless_worker_classifies_cgroup_oom_and_cleans_container(
    tmp_path: Path,
) -> None:
    backend = RootlessPodmanBackend(worker_image=os.environ["VOXRIGOR_PODMAN_WORKER_IMAGE"])
    spec = WorkerExecutionSpec(
        plugin_id="demo.voice",
        test_id="demo.voice.worker-oom-probe",
        project_name="Real rootless worker OOM classification probe",
        policy=IsolationPolicy(
            wall_time_seconds=30,
            cpu_time_seconds=30,
            memory_bytes=134_217_728,
        ),
    )

    provenance_path = tmp_path / "oom-probe.json"
    with pytest.raises(WorkerExecutionOOMError):
        execute_isolated_plugin_test(backend, spec, provenance_path=provenance_path)

    provenance = load_worker_execution_provenance(provenance_path)
    assert provenance.status == "failed"
    assert provenance.failure_type == "WorkerExecutionOOMError"
    assert provenance.failure_stage == "plugin_execution"
    assert provenance.exit_code == 137
    _assert_no_worker_containers_remain()


def _remove_worker_container_during_execution(
    worker_future: Future[object],
    provenance_path: Path,
) -> None:
    """Remove the worker only after its handshake and plugin description complete."""

    deadline = time.monotonic() + 45
    while time.monotonic() < deadline:
        if worker_future.done():
            worker_future.result()
            raise AssertionError("Worker completed before the runtime-loss probe")

        if not provenance_path.exists():
            time.sleep(0.05)
            continue
        provenance = load_worker_execution_provenance(provenance_path)
        completed = subprocess.run(
            [
                "podman",
                "ps",
                "--filter",
                "name=voxrigor-plugin-",
                "--format",
                "{{.ID}}",
            ],
            capture_output=True,
            text=True,
            check=False,
            timeout=5,
        )
        assert completed.returncode == 0, completed.stderr
        container_ids = completed.stdout.split()
        # plugin_name is written by the host only after a valid hello and
        # description response. The following execution request is then sent;
        # briefly allow the non-cooperative probe to enter its test body.
        if container_ids and provenance.plugin_name is not None:
            time.sleep(0.5)
            if worker_future.done():
                worker_future.result()
                raise AssertionError("Worker completed before the runtime-loss probe")
            removed = subprocess.run(
                ["podman", "rm", "--force", "--volumes", container_ids[0]],
                capture_output=True,
                text=True,
                check=False,
                timeout=10,
            )
            assert removed.returncode == 0, removed.stderr
            return
        time.sleep(0.2)

    raise AssertionError(
        "The worker did not complete its handshake and plugin description before the runtime-loss probe"
    )


def test_real_rootless_worker_classifies_external_container_removal(tmp_path: Path) -> None:
    backend = RootlessPodmanBackend(worker_image=os.environ["VOXRIGOR_PODMAN_WORKER_IMAGE"])
    spec = WorkerExecutionSpec(
        plugin_id="demo.voice",
        test_id="demo.voice.noncooperative-cancellation-probe",
        project_name="Real rootless worker runtime-loss classification probe",
        policy=IsolationPolicy(wall_time_seconds=60, cpu_time_seconds=60),
    )

    provenance_path = tmp_path / "runtime-loss-probe.json"
    with ThreadPoolExecutor(max_workers=1) as executor:
        worker_future = executor.submit(
            execute_isolated_plugin_test,
            backend,
            spec,
            provenance_path=provenance_path,
        )
        _remove_worker_container_during_execution(worker_future, provenance_path)
        with pytest.raises(WorkerRuntimeLostError):
            worker_future.result(timeout=20)

    provenance = load_worker_execution_provenance(provenance_path)
    assert provenance.status == "failed"
    assert provenance.failure_type == "WorkerRuntimeLostError"
    assert provenance.failure_stage == "plugin_execution"
    _assert_no_worker_containers_remain()


def test_real_rootless_worker_timeout_terminates_noncooperative_plugin(
    tmp_path: Path,
) -> None:
    """A host wall-clock deadline must kill the container and persist a timeout record."""

    backend = RootlessPodmanBackend(worker_image=os.environ["VOXRIGOR_PODMAN_WORKER_IMAGE"])
    spec = WorkerExecutionSpec(
        plugin_id="demo.voice",
        test_id="demo.voice.noncooperative-cancellation-probe",
        project_name="Real rootless worker wall-clock timeout recovery probe",
        policy=IsolationPolicy(wall_time_seconds=15, cpu_time_seconds=30),
    )
    provenance_path = tmp_path / "timeout-probe.json"

    with pytest.raises(TimeoutError, match="wall-clock budget"):
        execute_isolated_plugin_test(backend, spec, provenance_path=provenance_path)

    provenance = load_worker_execution_provenance(provenance_path)
    assert provenance.status == "timed_out"
    assert provenance.failure_type == "TimeoutError"
    assert provenance.failure_stage == "plugin_execution"
    _assert_no_worker_containers_remain()


def test_real_rootless_worker_enforces_open_file_descriptor_limit(tmp_path: Path) -> None:
    """The worker hits EMFILE at the host-selected soft and hard descriptor ceiling."""

    backend = RootlessPodmanBackend(worker_image=os.environ["VOXRIGOR_PODMAN_WORKER_IMAGE"])
    policy = IsolationPolicy(
        wall_time_seconds=30,
        cpu_time_seconds=30,
        memory_bytes=536_870_912,
        process_count=8,
        open_file_count=32,
    )
    spec = WorkerExecutionSpec(
        plugin_id="demo.voice",
        test_id="demo.voice.worker-open-file-limit-probe",
        project_name="32",
        policy=policy,
    )
    provenance_path = tmp_path / "open-file-limit-probe.json"

    _description, result, artifacts = execute_isolated_plugin_test(
        backend, spec, provenance_path=provenance_path
    )

    assert result.status.value == "inconclusive"
    assert result.measurements["open_file_soft_limit"] == 32
    assert result.measurements["open_file_hard_limit"] == 32
    assert result.measurements["denied_errno"] == errno.EMFILE
    assert result.measurements["descriptors_closed"] is True
    assert artifacts == ()
    provenance = load_worker_execution_provenance(provenance_path)
    assert provenance.status == "succeeded"
    assert provenance.result_sha256 is not None
    _assert_no_worker_containers_remain()


def test_real_rootless_worker_enforces_cgroup_process_limit_and_reaps_children(
    tmp_path: Path,
) -> None:
    """The worker reaches pids.max, receives EAGAIN and reaps every child."""

    backend = RootlessPodmanBackend(worker_image=os.environ["VOXRIGOR_PODMAN_WORKER_IMAGE"])
    policy = IsolationPolicy(
        wall_time_seconds=30,
        cpu_time_seconds=30,
        memory_bytes=536_870_912,
        process_count=8,
        open_file_count=64,
    )
    spec = WorkerExecutionSpec(
        plugin_id="demo.voice",
        test_id="demo.voice.worker-process-limit-probe",
        project_name="pids-max",
        policy=policy,
    )
    provenance_path = tmp_path / "process-limit-probe.json"

    _description, result, artifacts = execute_isolated_plugin_test(
        backend, spec, provenance_path=provenance_path
    )

    assert result.status.value == "inconclusive"
    assert result.measurements["cgroup_process_limit"] == 8
    assert 0 < result.measurements["child_processes_started"] < 8
    assert result.measurements["spawn_denied_errno"] == errno.EAGAIN
    assert result.measurements["children_cleaned"] is True
    assert artifacts == ()
    provenance = load_worker_execution_provenance(provenance_path)
    assert provenance.status == "succeeded"
    assert provenance.result_sha256 is not None
    _assert_no_worker_containers_remain()


def test_real_rootless_worker_enforces_temporary_tmpfs_quota_and_removes_probe_file(
    tmp_path: Path,
) -> None:
    """The worker's bounded /tmp mount returns ENOSPC near its configured ceiling."""

    backend = RootlessPodmanBackend(worker_image=os.environ["VOXRIGOR_PODMAN_WORKER_IMAGE"])
    expected_temporary_limit = 32 * 1024 * 1024
    policy = IsolationPolicy(
        wall_time_seconds=30,
        cpu_time_seconds=30,
        memory_bytes=134_217_728,
        process_count=8,
        open_file_count=64,
    )
    spec = WorkerExecutionSpec(
        plugin_id="demo.voice",
        test_id="demo.voice.worker-temp-quota-probe",
        project_name=str(expected_temporary_limit),
        policy=policy,
    )
    provenance_path = tmp_path / "temporary-tmpfs-quota.json"

    _description, result, artifacts = execute_isolated_plugin_test(
        backend, spec, provenance_path=provenance_path
    )

    assert result.status.value == "inconclusive"
    assert result.measurements["tmpfs_quota_bytes"] == expected_temporary_limit
    assert (
        expected_temporary_limit - 1_048_576
        <= result.measurements["bytes_written_before_enospc"]
        <= expected_temporary_limit + 65_536
    )
    assert result.measurements["denied_errno"] == errno.ENOSPC
    assert result.measurements["probe_file_removed"] is True
    assert artifacts == ()
    provenance = load_worker_execution_provenance(provenance_path)
    assert provenance.status == "succeeded"
    _assert_no_worker_containers_remain()


def test_real_rootless_worker_enforces_writable_output_tmpfs_quota(
    tmp_path: Path,
) -> None:
    """The explicitly granted /output mount returns ENOSPC and exports no probe file."""

    backend = RootlessPodmanBackend(worker_image=os.environ["VOXRIGOR_PODMAN_WORKER_IMAGE"])
    expected_output_limit = 65_536
    destination = tmp_path / "output-quota-artifacts"
    policy = IsolationPolicy(
        wall_time_seconds=30,
        cpu_time_seconds=30,
        memory_bytes=536_870_912,
        process_count=8,
        open_file_count=64,
        output_bytes=expected_output_limit,
    )
    spec = WorkerExecutionSpec(
        plugin_id="demo.artifacts",
        test_id="demo.artifacts.output-quota-probe",
        project_name=str(expected_output_limit),
        granted_permissions=(PluginPermission.FILESYSTEM_WRITE,),
        policy=policy,
        artifact_directory=destination,
    )
    provenance_path = tmp_path / "output-tmpfs-quota.json"

    _description, result, artifacts = execute_isolated_plugin_test(
        backend, spec, provenance_path=provenance_path
    )

    assert result.status.value == "inconclusive"
    assert result.measurements["output_quota_bytes"] == expected_output_limit
    assert (
        0 < result.measurements["bytes_written_before_enospc"] <= (expected_output_limit + 65_536)
    )
    assert result.measurements["denied_errno"] == errno.ENOSPC
    assert result.measurements["probe_file_removed"] is True
    assert artifacts == ()
    assert list(destination.iterdir()) == []
    provenance = load_worker_execution_provenance(provenance_path)
    assert provenance.status == "succeeded"
    assert provenance.published_artifacts == ()
    _assert_no_worker_containers_remain()


def test_real_rootless_worker_cpu_time_limit_terminates_and_cleans_worker(
    tmp_path: Path,
) -> None:
    """A CPU-bound plugin cannot outlive the worker's RLIMIT_CPU ceiling."""

    backend = RootlessPodmanBackend(worker_image=os.environ["VOXRIGOR_PODMAN_WORKER_IMAGE"])
    policy = IsolationPolicy(
        wall_time_seconds=30,
        cpu_time_seconds=3,
        memory_bytes=536_870_912,
        process_count=8,
        open_file_count=64,
    )
    spec = WorkerExecutionSpec(
        plugin_id="demo.voice",
        test_id="demo.voice.worker-cpu-limit-probe",
        project_name="CPU resource limit probe",
        policy=policy,
    )
    provenance_path = tmp_path / "cpu-limit-probe.json"

    with pytest.raises(WorkerExecutionCrashedError) as captured:
        execute_isolated_plugin_test(backend, spec, provenance_path=provenance_path)

    assert captured.value.exit_code != 0
    provenance = load_worker_execution_provenance(provenance_path)
    assert provenance.status == "failed"
    assert provenance.failure_type == "WorkerExecutionCrashedError"
    assert provenance.failure_stage == "plugin_execution"
    assert provenance.exit_code == captured.value.exit_code
    _assert_no_worker_containers_remain()


def test_real_rootless_worker_surfaces_cleanup_failure_and_preserves_failure_record(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """A failed Podman removal must fail the run, retain provenance and be recoverable."""

    backend = RootlessPodmanBackend(worker_image=os.environ["VOXRIGOR_PODMAN_WORKER_IMAGE"])
    destination = tmp_path / "cleanup-failure-artifacts"
    spec = WorkerExecutionSpec(
        plugin_id="demo.artifacts",
        test_id="demo.artifacts.write-export",
        project_name="Real rootless worker cleanup-failure artifact-publication probe",
        granted_permissions=(PluginPermission.FILESYSTEM_WRITE,),
        artifact_directory=destination,
    )
    provenance_path = tmp_path / "cleanup-failure-probe.json"
    # Run the real runtime preflight before injecting the worker-removal failure.
    readiness = backend.preflight(spec.policy)
    monkeypatch.setattr(backend, "preflight", lambda _policy: readiness)
    removal_attempts: list[str] = []

    def fail_removal(container_id: str) -> None:
        removal_attempts.append(container_id)
        raise PodmanBackendError("simulated Podman removal failure")

    monkeypatch.setattr(backend, "_remove_container", fail_removal)
    try:
        with pytest.raises(WorkerCleanupError, match="Could not confirm removal"):
            execute_isolated_plugin_test(
                backend,
                spec,
                provenance_path=provenance_path,
            )

        assert len(removal_attempts) == 1
        provenance = load_worker_execution_provenance(provenance_path)
        assert provenance.status == "failed"
        assert provenance.failure_type == "WorkerCleanupError"
        assert provenance.failure_stage == "worker_shutdown"
        assert provenance.exit_code == 0
        assert len(provenance.declared_artifacts) == 1
        assert provenance.published_artifacts == ()
        assert list(destination.glob("run-*")) == []
        assert list(destination.glob(".voxrigor-artifacts-*")) == []
    finally:
        # The injected failure intentionally blocks the backend cleanup call.
        # Remove the probe container directly so the CI runner is not polluted.
        if removal_attempts:
            cleaned = subprocess.run(
                [
                    "podman",
                    "rm",
                    "--force",
                    "--volumes",
                    removal_attempts[0],
                ],
                capture_output=True,
                text=True,
                check=False,
                timeout=10,
            )
            assert cleaned.returncode == 0, cleaned.stderr

    _assert_no_worker_containers_remain()


def test_real_rootless_worker_recovers_from_host_interrupt_during_shutdown(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """A host interrupt after artifact staging must discard it and stop the live worker."""

    backend = RootlessPodmanBackend(worker_image=os.environ["VOXRIGOR_PODMAN_WORKER_IMAGE"])
    destination = tmp_path / "host-interruption-artifacts"
    spec = WorkerExecutionSpec(
        plugin_id="demo.artifacts",
        test_id="demo.artifacts.write-export",
        project_name="Real rootless worker host-interruption recovery probe",
        granted_permissions=(PluginPermission.FILESYSTEM_WRITE,),
        policy=IsolationPolicy(output_bytes=65_536),
        artifact_directory=destination,
    )
    provenance_path = tmp_path / "host-interruption-probe.json"
    original_send = podman_module._WorkerSession.send
    original_stage = backend._stage_artifacts
    shutdown_container_ids: list[str] = []
    staged_exports: list[podman_module._StagedArtifactExport] = []

    def interrupt_before_shutdown_ack(
        session: podman_module._WorkerSession,
        message: object,
    ) -> None:
        if isinstance(message, podman_module.WorkerShutdownRequest):
            assert session.container_id is not None
            shutdown_container_ids.append(session.container_id)
            raise KeyboardInterrupt("simulated host interruption during worker shutdown")
        original_send(session, message)

    def capture_staged_artifacts(
        container_id: str,
        selected_spec: WorkerExecutionSpec,
        references: tuple[object, ...],
    ) -> podman_module._StagedArtifactExport | None:
        staged = original_stage(container_id, selected_spec, references)  # type: ignore[arg-type]
        assert staged is not None
        staged_exports.append(staged)
        return staged

    monkeypatch.setattr(
        podman_module._WorkerSession,
        "send",
        interrupt_before_shutdown_ack,
    )
    monkeypatch.setattr(backend, "_stage_artifacts", capture_staged_artifacts)

    try:
        with pytest.raises(KeyboardInterrupt, match="host interruption"):
            execute_isolated_plugin_test(
                backend,
                spec,
                provenance_path=provenance_path,
            )

        assert len(staged_exports) == 1
        assert len(shutdown_container_ids) == 1
        staged = staged_exports[0]
        assert not staged.stage_root.exists()
        assert not staged.final_root.exists()
        assert list(destination.glob("run-*")) == []
        assert list(destination.glob(".voxrigor-artifacts-*")) == []

        provenance = load_worker_execution_provenance(provenance_path)
        assert provenance.status == "failed"
        assert provenance.failure_type == "KeyboardInterrupt"
        assert provenance.failure_stage == "worker_shutdown"
        assert provenance.exit_code is None
        assert len(provenance.declared_artifacts) == 1
        assert provenance.published_artifacts == ()
        _assert_no_worker_containers_remain()
    finally:
        # Preserve the runner even if the recovery assertion itself fails.
        for container_id in shutdown_container_ids:
            subprocess.run(
                ["podman", "rm", "--force", "--volumes", container_id],
                capture_output=True,
                text=True,
                check=False,
                timeout=10,
            )


def test_real_rootless_worker_discards_artifacts_when_process_does_not_exit_after_shutdown_ack(
    tmp_path: Path,
) -> None:
    """A valid result cannot publish artifacts while its acknowledged worker remains alive."""

    backend = RootlessPodmanBackend(worker_image=os.environ["VOXRIGOR_PODMAN_WORKER_IMAGE"])
    destination = tmp_path / "shutdown-exit-timeout-artifacts"
    spec = WorkerExecutionSpec(
        plugin_id="demo.artifacts",
        test_id="demo.artifacts.shutdown-hang-probe",
        project_name="Real rootless worker shutdown-exit timeout recovery probe",
        granted_permissions=(PluginPermission.FILESYSTEM_WRITE,),
        policy=IsolationPolicy(
            wall_time_seconds=30,
            cpu_time_seconds=30,
            output_bytes=65_536,
        ),
        artifact_directory=destination,
    )
    provenance_path = tmp_path / "shutdown-exit-timeout-probe.json"

    with pytest.raises(TimeoutError, match="shutdown acknowledgement"):
        execute_isolated_plugin_test(
            backend,
            spec,
            provenance_path=provenance_path,
        )

    provenance = load_worker_execution_provenance(provenance_path)
    assert provenance.status == "timed_out"
    assert provenance.failure_type == "TimeoutError"
    assert provenance.failure_stage == "worker_shutdown"
    assert provenance.declared_artifacts
    assert provenance.published_artifacts == ()
    assert list(destination.iterdir()) == []
    assert list(destination.glob(".voxrigor-artifacts-*")) == []
    _assert_no_worker_containers_remain()


def test_real_rootless_worker_classifies_container_loss_during_artifact_export(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Container removal after a valid result must be classified and publish nothing."""

    backend = RootlessPodmanBackend(worker_image=os.environ["VOXRIGOR_PODMAN_WORKER_IMAGE"])
    destination = tmp_path / "artifact-export-runtime-loss"
    spec = WorkerExecutionSpec(
        plugin_id="demo.artifacts",
        test_id="demo.artifacts.write-export",
        project_name="Real rootless worker artifact-export runtime-loss probe",
        granted_permissions=(PluginPermission.FILESYSTEM_WRITE,),
        policy=IsolationPolicy(output_bytes=65_536),
        artifact_directory=destination,
    )
    provenance_path = tmp_path / "artifact-export-runtime-loss.json"
    original_stage = backend._stage_artifacts
    removed_containers: list[str] = []

    def remove_container_before_copy(
        container_id: str,
        selected_spec: WorkerExecutionSpec,
        references: tuple[object, ...],
    ) -> object:
        removed = subprocess.run(
            ["podman", "rm", "--force", "--volumes", container_id],
            capture_output=True,
            text=True,
            check=False,
            timeout=10,
        )
        assert removed.returncode == 0, removed.stderr
        removed_containers.append(container_id)
        return original_stage(container_id, selected_spec, references)  # type: ignore[arg-type]

    monkeypatch.setattr(backend, "_stage_artifacts", remove_container_before_copy)

    with pytest.raises(WorkerRuntimeLostError, match="container disappeared"):
        execute_isolated_plugin_test(
            backend,
            spec,
            provenance_path=provenance_path,
        )

    assert removed_containers
    provenance = load_worker_execution_provenance(provenance_path)
    assert provenance.status == "failed"
    assert provenance.failure_type == "WorkerRuntimeLostError"
    assert provenance.failure_stage == "artifact_export"
    assert provenance.declared_artifacts
    assert provenance.published_artifacts == ()
    assert list(destination.iterdir()) == []
    _assert_no_worker_containers_remain()


def test_real_rootless_worker_discards_partial_artifact_copy_on_podman_cp_failure(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """A partial host copy is not retained or published when the Podman copy fails."""

    backend = RootlessPodmanBackend(worker_image=os.environ["VOXRIGOR_PODMAN_WORKER_IMAGE"])
    destination = tmp_path / "partial-artifact-copy-failure"
    spec = WorkerExecutionSpec(
        plugin_id="demo.artifacts",
        test_id="demo.artifacts.write-export",
        project_name="Real rootless partial artifact-copy failure recovery probe",
        granted_permissions=(PluginPermission.FILESYSTEM_WRITE,),
        artifact_directory=destination,
    )
    provenance_path = tmp_path / "partial-artifact-copy-failure.json"

    # Verify the real runtime before intercepting only the artifact-copy command.
    readiness = backend.preflight(spec.policy)
    monkeypatch.setattr(backend, "preflight", lambda _policy: readiness)
    original_run = podman_module.subprocess.run
    partial_destinations: list[Path] = []
    copy_attempts: list[list[str]] = []

    def fail_after_partial_copy(
        command: list[str] | str,
        *args: Any,
        **kwargs: Any,
    ) -> subprocess.CompletedProcess[Any]:
        if (
            isinstance(command, list)
            and len(command) >= 2
            and command[0] == backend.binary
            and command[1] == "cp"
        ):
            copy_attempts.append([str(part) for part in command])
            completed = original_run(command, *args, **kwargs)
            assert completed.returncode == 0, completed.stderr
            partial_destination = Path(str(command[-1]))
            assert partial_destination.is_file()
            partial_destination.write_bytes(b"partial copy that must be removed")
            partial_destinations.append(partial_destination)
            return subprocess.CompletedProcess(
                args=command,
                returncode=1,
                stdout=completed.stdout,
                stderr="simulated failure after a partial host copy",
            )
        return original_run(command, *args, **kwargs)

    monkeypatch.setattr(podman_module.subprocess, "run", fail_after_partial_copy)

    with pytest.raises(WorkerExecutionError, match="could not copy a declared worker artifact"):
        execute_isolated_plugin_test(
            backend,
            spec,
            provenance_path=provenance_path,
        )

    assert len(copy_attempts) == 1
    assert len(partial_destinations) == 1
    assert not partial_destinations[0].exists()
    assert list(destination.glob(".voxrigor-artifacts-*")) == []
    assert list(destination.glob("run-*")) == []

    provenance = load_worker_execution_provenance(provenance_path)
    assert provenance.status == "failed"
    assert provenance.failure_stage == "artifact_export"
    assert provenance.failure_type == "WorkerExecutionError"
    assert len(provenance.declared_artifacts) == 1
    assert provenance.published_artifacts == ()
    _assert_no_worker_containers_remain()


def test_real_rootless_worker_batch_cli_runs_fresh_workers_and_links_child_provenance(
    tmp_path: Path,
) -> None:
    """Exercise the real allow-list, CLI loop, separate workers and aggregate report."""

    image = os.environ["VOXRIGOR_PODMAN_WORKER_IMAGE"]
    provenance_paths = (
        tmp_path / "worker-one-provenance.json",
        tmp_path / "worker-two-provenance.json",
    )
    report_output = tmp_path / "isolated-batch-reports"
    plugin_config_path = tmp_path / "plugins.json"
    manifest_path = tmp_path / "voxrigor.json"
    plugin_config_path.write_text(
        PluginConfig(
            enabled_plugins=[
                EnabledPluginConfig(
                    plugin_id="demo.voice",
                    granted_permissions=[],
                )
            ]
        ).model_dump_json(),
        encoding="utf-8",
    )

    with tempfile.NamedTemporaryFile(prefix="voxrigor-batch-", suffix=".txt") as sentinel:
        sentinel.write(b"must remain outside every batch worker")
        sentinel.flush()
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen(1)
            manifest_path.write_text(
                ProjectManifest(
                    name=f"{sentinel.name}|{listener.getsockname()[1]}"
                ).model_dump_json(),
                encoding="utf-8",
            )

            result = CliRunner().invoke(
                plugins_app,
                [
                    "run-isolated-batch",
                    "--plugin-config",
                    str(plugin_config_path),
                    "--plugin-id",
                    "demo.voice",
                    "--test-id",
                    "demo.voice.sdk-diagnostic",
                    "--test-id",
                    "demo.voice.worker-boundary-probe",
                    "--provenance",
                    str(provenance_paths[0]),
                    "--provenance",
                    str(provenance_paths[1]),
                    "--project",
                    str(manifest_path),
                    "--output",
                    str(report_output),
                    "--worker-image",
                    image,
                    "--wall-time-seconds",
                    "30",
                    "--cpu-time-seconds",
                    "30",
                ],
            )

    assert result.exit_code == 0, result.output
    assert "Tests attempted: 2" in result.output
    assert "Execution-error rows: 0" in result.output
    report_paths = list(report_output.glob("*/report.json"))
    assert len(report_paths) == 1
    report = load_report(report_paths[0])
    assert report.summary.total == 2
    assert report.summary.inconclusive == 2
    assert [item.test.test_id for item in report.results] == [
        "demo.voice.sdk-diagnostic",
        "demo.voice.worker-boundary-probe",
    ]
    assert all(item.run_id == report.run_id for item in report.results)

    child_provenance = [load_worker_execution_provenance(path) for path in provenance_paths]
    child_run_ids = [record.run_id for record in child_provenance]
    assert len(set(child_run_ids)) == 2
    assert report.run_id not in child_run_ids
    assert all(record.status == "succeeded" for record in child_provenance)
    assert all(
        report_row.evidence[0]["worker_run_id"] == str(record.run_id)
        for report_row, record in zip(report.results, child_provenance, strict=True)
    )
    assert all(
        report_row.evidence[0]["file_name"] == path.name
        for report_row, path in zip(report.results, provenance_paths, strict=True)
    )

    boundary_measurements = report.results[1].measurements
    assert boundary_measurements["host_sentinel_readable"] is False
    assert boundary_measurements["host_loopback_reachable"] is False
    assert (report_paths[0].parent / "report.html").is_file()
    _assert_no_worker_containers_remain()
