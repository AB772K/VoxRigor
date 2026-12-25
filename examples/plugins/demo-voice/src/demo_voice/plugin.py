"""Minimal, non-biometric example plugin for the VoxRigor SDK."""

from __future__ import annotations

import os
import socket
import threading
import time
from pathlib import Path

from voxrigor.models import ResultStatus, TestDescriptor
from voxrigor.plugins import PluginMetadata, PluginPermission, PluginRegistrationContext
from voxrigor.testing import TestArtifact, TestContext, TestOutcome


def _fill_tmpfs_file_until_enospc(path: Path, limit_bytes: int) -> tuple[int, int]:
    """Write until the bounded tmpfs returns ENOSPC, then close and remove the probe file."""

    import errno

    descriptor = os.open(
        path,
        os.O_WRONLY | os.O_CREAT | os.O_EXCL,
        0o600,
    )
    total_written = 0
    denied_errno: int | None = None
    chunk = b"v" * 65_536
    try:
        while total_written <= limit_bytes:
            try:
                written = os.write(descriptor, chunk)
            except OSError as exc:
                denied_errno = exc.errno
                break
            if written <= 0:
                raise RuntimeError("The tmpfs probe made no write progress")
            total_written += written
    finally:
        try:
            os.close(descriptor)
        finally:
            path.unlink(missing_ok=True)

    if denied_errno != errno.ENOSPC:
        raise RuntimeError("The tmpfs did not enforce its configured size ceiling")
    return total_written, denied_errno


class PluginContractDiagnostic:
    """A harmless diagnostic proving that the external wheel can register and run a test."""

    descriptor = TestDescriptor(
        test_id="demo.voice.sdk-diagnostic",
        version="0.1.0",
        name="Example plugin SDK diagnostic",
        category="plugin_example",
        description="Confirms that an independently installed plugin can register with VoxRigor.",
    )

    def execute(self, context: TestContext) -> TestOutcome:
        return TestOutcome(
            status=ResultStatus.INCONCLUSIVE,
            measurements={
                "plugin_id": "demo.voice",
                "project_name": context.project.name,
                "sdk_contract": "0.1",
                "result": "plugin test executed",
            },
            limitations=(
                "Example SDK diagnostic only; no audio, biometric model, authentication target "
                "or security control was tested.",
            ),
        )


class WorkerBoundaryProbe:
    """Probe whether the worker can reach one host-only file or host loopback listener."""

    descriptor = TestDescriptor(
        test_id="demo.voice.worker-boundary-probe",
        version="0.1.0",
        name="Worker boundary probe",
        category="worker_isolation",
        description="Checks that one host sentinel and host loopback listener are not reachable.",
    )

    def execute(self, context: TestContext) -> TestOutcome:
        sentinel_path, port_text = context.project.name.split("|", maxsplit=1)
        try:
            Path(sentinel_path).read_bytes()
            sentinel_readable = True
        except OSError:
            sentinel_readable = False

        try:
            with socket.create_connection(("127.0.0.1", int(port_text)), timeout=1):
                host_loopback_reachable = True
        except OSError:
            host_loopback_reachable = False

        return TestOutcome(
            status=ResultStatus.INCONCLUSIVE,
            measurements={
                "host_sentinel_readable": sentinel_readable,
                "host_loopback_reachable": host_loopback_reachable,
            },
            limitations=(
                "Narrow integration probe only; it does not replace a full adversarial sandbox review.",
            ),
        )


class CooperativeCancellationProbe:
    """Wait indefinitely but stop when the host's cancellation token is set."""

    descriptor = TestDescriptor(
        test_id="demo.voice.cooperative-cancellation-probe",
        version="0.1.0",
        name="Cooperative cancellation probe",
        category="worker_lifecycle",
        description="Exercises the host-to-worker cooperative cancellation path.",
    )

    def execute(self, context: TestContext) -> TestOutcome:
        while True:
            context.cancellation.raise_if_cancelled()
            time.sleep(0.01)


class NonCooperativeCancellationProbe:
    """Ignore the cancellation token so the host must terminate the container."""

    descriptor = TestDescriptor(
        test_id="demo.voice.noncooperative-cancellation-probe",
        version="0.1.0",
        name="Non-cooperative cancellation probe",
        category="worker_lifecycle",
        description="Exercises host-enforced termination when a plugin ignores cancellation.",
    )

    def execute(self, context: TestContext) -> TestOutcome:
        while True:
            time.sleep(0.05)


class WorkerCrashProbe:
    """Exit the worker abruptly to exercise host-side crash classification."""

    descriptor = TestDescriptor(
        test_id="demo.voice.worker-crash-probe",
        version="0.1.0",
        name="Worker crash probe",
        category="worker_failure_recovery",
        description="Terminates the isolated worker with a known non-zero exit code.",
    )

    def execute(self, context: TestContext) -> TestOutcome:
        os._exit(23)


class WorkerOOMProbe:
    """Touch memory beyond the configured cgroup limit to exercise OOM recovery."""

    descriptor = TestDescriptor(
        test_id="demo.voice.worker-oom-probe",
        version="0.1.0",
        name="Worker OOM probe",
        category="worker_failure_recovery",
        description="Allocates and touches memory until the worker cgroup OOM-kills it.",
    )

    def execute(self, context: TestContext) -> TestOutcome:
        allocations: list[bytearray] = []
        while True:
            block = bytearray(1024 * 1024)
            for offset in range(0, len(block), 4096):
                block[offset] = 1
            allocations.append(block)
            time.sleep(0.001)


class WorkerOpenFileLimitProbe:
    """Open descriptors until the kernel denies another one at RLIMIT_NOFILE."""

    descriptor = TestDescriptor(
        test_id="demo.voice.worker-open-file-limit-probe",
        version="0.1.0",
        name="Worker open-file limit probe",
        category="worker_resource_limits",
        description="Verifies that the worker process reaches its configured open-file ceiling.",
    )

    def execute(self, context: TestContext) -> TestOutcome:
        import errno
        import resource

        expected_limit = int(context.project.name)
        soft_limit, hard_limit = resource.getrlimit(resource.RLIMIT_NOFILE)
        if (soft_limit, hard_limit) != (expected_limit, expected_limit):
            raise RuntimeError("The worker open-file limit did not match the host policy")

        opened: list[int] = []
        denied_errno: int | None = None
        try:
            for _ in range(expected_limit + 1):
                try:
                    opened.append(os.open(os.devnull, os.O_RDONLY))
                except OSError as exc:
                    denied_errno = exc.errno
                    break
        finally:
            for descriptor in opened:
                os.close(descriptor)

        if denied_errno != errno.EMFILE:
            raise RuntimeError("The kernel did not enforce the configured open-file limit")

        return TestOutcome(
            status=ResultStatus.INCONCLUSIVE,
            measurements={
                "open_file_soft_limit": soft_limit,
                "open_file_hard_limit": hard_limit,
                "additional_descriptors_opened": len(opened),
                "denied_errno": denied_errno,
                "descriptors_closed": True,
            },
            limitations=(
                "Kernel resource-limit probe only; no biometric or authentication target was tested.",
            ),
        )


class WorkerProcessLimitProbe:
    """Spawn harmless sleepers until the cgroup process ceiling rejects a child."""

    descriptor = TestDescriptor(
        test_id="demo.voice.worker-process-limit-probe",
        version="0.1.0",
        name="Worker process limit probe",
        category="worker_resource_limits",
        description="Verifies the cgroup process ceiling and confirms child cleanup.",
    )

    def execute(self, context: TestContext) -> TestOutcome:
        import errno
        import subprocess
        import sys

        pids_limit_text = Path("/sys/fs/cgroup/pids.max").read_text(encoding="ascii").strip()
        if not pids_limit_text.isdecimal():
            raise RuntimeError("The worker cgroup did not expose a finite pids.max")
        pids_limit = int(pids_limit_text)

        children: list[subprocess.Popen[bytes]] = []
        denied_errno: int | None = None
        try:
            for _ in range(pids_limit + 1):
                try:
                    children.append(
                        subprocess.Popen(
                            [sys.executable, "-c", "import time; time.sleep(60)"],
                            stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL,
                            close_fds=True,
                        )
                    )
                except OSError as exc:
                    denied_errno = exc.errno
                    break
        finally:
            for child in children:
                if child.poll() is None:
                    child.terminate()
            for child in children:
                try:
                    child.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait(timeout=3)

        children_cleaned = all(child.poll() is not None for child in children)
        if denied_errno != errno.EAGAIN or not children or not children_cleaned:
            raise RuntimeError("The cgroup process ceiling was not safely enforced")

        return TestOutcome(
            status=ResultStatus.INCONCLUSIVE,
            measurements={
                "cgroup_process_limit": pids_limit,
                "child_processes_started": len(children),
                "spawn_denied_errno": denied_errno,
                "children_cleaned": children_cleaned,
            },
            limitations=(
                "Kernel resource-limit probe only; spawned children were terminated and reaped.",
            ),
        )


class WorkerCPULimitProbe:
    """Consume CPU until RLIMIT_CPU terminates the worker process."""

    descriptor = TestDescriptor(
        test_id="demo.voice.worker-cpu-limit-probe",
        version="0.1.0",
        name="Worker CPU-time limit probe",
        category="worker_resource_limits",
        description="Consumes CPU until the kernel-enforced CPU-time ceiling terminates the worker.",
    )

    def execute(self, context: TestContext) -> TestOutcome:
        while True:
            pass


class WorkerTemporaryQuotaProbe:
    """Fill the worker's bounded /tmp tmpfs until the kernel returns ENOSPC."""

    descriptor = TestDescriptor(
        test_id="demo.voice.worker-temp-quota-probe",
        version="0.1.0",
        name="Worker temporary storage quota probe",
        category="worker_resource_limits",
        description="Verifies the bounded per-worker /tmp tmpfs rejects writes at its size ceiling.",
    )

    def execute(self, context: TestContext) -> TestOutcome:
        expected_limit = int(context.project.name)
        temporary_path = Path("/tmp") / f"voxrigor-temp-quota-{os.getpid()}.bin"
        bytes_written, denied_errno = _fill_tmpfs_file_until_enospc(
            temporary_path,
            expected_limit,
        )
        return TestOutcome(
            status=ResultStatus.INCONCLUSIVE,
            measurements={
                "tmpfs_quota_bytes": expected_limit,
                "bytes_written_before_enospc": bytes_written,
                "denied_errno": denied_errno,
                "probe_file_removed": not temporary_path.exists(),
            },
            limitations=(
                "Bounded temporary-storage probe only; the test file was deleted before returning.",
            ),
        )


class DemoVoicePlugin:
    """Example external plugin exposing diagnostics and a boundary probe, with no permissions."""

    metadata = PluginMetadata(
        plugin_id="demo.voice",
        name="VoxRigor Demo Voice Plugin",
        version="0.1.0",
        api_version="0.1",
        publisher="VoxRigor example package",
        description="A minimal external wheel used to verify the public plugin SDK contract.",
        required_permissions=[],
    )

    def register(self, context: PluginRegistrationContext) -> None:
        context.register(PluginContractDiagnostic())
        context.register(WorkerBoundaryProbe())
        context.register(CooperativeCancellationProbe())
        context.register(NonCooperativeCancellationProbe())
        context.register(WorkerCrashProbe())
        context.register(WorkerOOMProbe())
        context.register(WorkerOpenFileLimitProbe())
        context.register(WorkerProcessLimitProbe())
        context.register(WorkerCPULimitProbe())
        context.register(WorkerTemporaryQuotaProbe())


def create_plugin() -> DemoVoicePlugin:
    """Entry-point factory required by the VoxRigor plugin contract."""

    return DemoVoicePlugin()


class ArtifactExportProbe:
    """Write one declared report file into the worker's bounded output tmpfs."""

    descriptor = TestDescriptor(
        test_id="demo.artifacts.write-export",
        version="0.1.0",
        name="Artifact export probe",
        category="worker_artifacts",
        description="Writes one small JSON report for host-validated export.",
    )

    def execute(self, context: TestContext) -> TestOutcome:
        if context.output_dir is None:
            raise RuntimeError("The host did not grant an output directory")
        relative_path = "evidence/probe.json"
        destination = context.output_dir / relative_path
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(
            '{"artifact":"voxrigor","validated":true}\n',
            encoding="utf-8",
        )
        return TestOutcome(
            status=ResultStatus.INCONCLUSIVE,
            measurements={"artifact_declared": True},
            limitations=("Artifact broker integration fixture only.",),
            artifacts=(
                TestArtifact(
                    relative_path=relative_path,
                    display_name="probe.json",
                    media_type="application/json",
                ),
            ),
        )


class ArtifactShutdownHangProbe:
    """Return a valid artifact but keep the worker process alive after shutdown ack."""

    descriptor = TestDescriptor(
        test_id="demo.artifacts.shutdown-hang-probe",
        version="0.1.0",
        name="Artifact shutdown hang probe",
        category="worker_failure_recovery",
        description="Exercises forced cleanup when shutdown is acknowledged but the worker does not exit.",
    )

    def execute(self, context: TestContext) -> TestOutcome:
        if context.output_dir is None:
            raise RuntimeError("The host did not grant an output directory")
        relative_path = "evidence/shutdown-hang.json"
        destination = context.output_dir / relative_path
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(
            '{"artifact":"shutdown-timeout","declared":true}\\n',
            encoding="utf-8",
        )
        # The worker main thread can acknowledge shutdown and return, but Python
        # will not terminate while this non-daemon thread remains alive.
        threading.Thread(
            target=time.sleep,
            args=(60,),
            name="voxrigor-shutdown-hang-probe",
            daemon=False,
        ).start()
        return TestOutcome(
            status=ResultStatus.INCONCLUSIVE,
            measurements={"artifact_declared": True, "shutdown_thread_started": True},
            limitations=("Worker shutdown-exit timeout probe only.",),
            artifacts=(
                TestArtifact(
                    relative_path=relative_path,
                    display_name="shutdown-hang.json",
                    media_type="application/json",
                ),
            ),
        )


class ArtifactOutputQuotaProbe:
    """Fill the granted /output tmpfs until the host-selected quota returns ENOSPC."""

    descriptor = TestDescriptor(
        test_id="demo.artifacts.output-quota-probe",
        version="0.1.0",
        name="Artifact output quota probe",
        category="worker_artifacts",
        description="Verifies the bounded writable /output tmpfs rejects data beyond the granted output quota.",
    )

    def execute(self, context: TestContext) -> TestOutcome:
        if context.output_dir is None:
            raise RuntimeError("The host did not grant an output directory")
        expected_limit = int(context.project.name)
        probe_path = context.output_dir / f"output-quota-{os.getpid()}.bin"
        bytes_written, denied_errno = _fill_tmpfs_file_until_enospc(
            probe_path,
            expected_limit,
        )
        return TestOutcome(
            status=ResultStatus.INCONCLUSIVE,
            measurements={
                "output_quota_bytes": expected_limit,
                "bytes_written_before_enospc": bytes_written,
                "denied_errno": denied_errno,
                "probe_file_removed": not probe_path.exists(),
            },
            limitations=("Bounded output-storage probe only; no artifact was published.",),
        )


class DemoArtifactPlugin:
    """Separate plugin identity requiring explicit filesystem.write permission."""

    metadata = PluginMetadata(
        plugin_id="demo.artifacts",
        name="VoxRigor Demo Artifact Plugin",
        version="0.1.0",
        api_version="0.1",
        publisher="VoxRigor example package",
        description="A minimal plugin used to test the bounded output-artifact broker.",
        required_permissions=[PluginPermission.FILESYSTEM_WRITE],
    )

    def register(self, context: PluginRegistrationContext) -> None:
        context.register(ArtifactExportProbe())
        context.register(ArtifactShutdownHangProbe())
        context.register(ArtifactOutputQuotaProbe())


def create_artifact_plugin() -> DemoArtifactPlugin:
    """Entry-point factory for the separately permissioned artifact example."""

    return DemoArtifactPlugin()
