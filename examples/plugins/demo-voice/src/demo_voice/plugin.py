"""Minimal, non-biometric example plugin for the VoxRigor SDK."""

from __future__ import annotations

import os
import socket
import time
from pathlib import Path

from voxrigor.models import ResultStatus, TestDescriptor
from voxrigor.plugins import PluginMetadata, PluginPermission, PluginRegistrationContext
from voxrigor.testing import TestArtifact, TestContext, TestOutcome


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


def create_artifact_plugin() -> DemoArtifactPlugin:
    """Entry-point factory for the separately permissioned artifact example."""

    return DemoArtifactPlugin()
