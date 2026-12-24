from __future__ import annotations

import io
import threading
from pathlib import Path
from typing import cast

import pytest

from voxrigor.models import ResultStatus, TestDescriptor
from voxrigor.plugin_worker.isolation import (
    REQUIRED_ISOLATION_CONTROLS,
    IsolationBackendUnavailable,
    IsolationPolicy,
    IsolationReadiness,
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
    WorkerMessage,
    WorkerSampleAccounting,
    WorkerShutdownRequest,
    WorkerShutdownResponse,
    encode_worker_frame,
)
from voxrigor.plugin_worker.provenance import load_worker_execution_provenance
from voxrigor.plugin_worker.windows_process import WindowsAppContainerProcess
from voxrigor.plugin_worker.windows_staging import WindowsAppContainerStaging
from voxrigor.plugin_worker.windows_supervisor import (
    WindowsAppContainerBackend,
    WindowsHostStagedInput,
    WindowsWorkerExecutionCancelled,
    WindowsWorkerExecutionError,
    WindowsWorkerExecutionSpec,
    WindowsWorkerProtocolError,
    WindowsWorkerProtocolSession,
    WindowsWorkerProtocolSupervisor,
)
from voxrigor.plugins import PLUGIN_API_VERSION, PluginMetadata, PluginPermission

REQUEST_ID = "123e4567-e89b-42d3-a456-426614174000"


def _metadata(required: list[PluginPermission] | None = None) -> PluginMetadata:
    return PluginMetadata(
        plugin_id="demo.voice",
        name="Demo voice plugin",
        version="0.1.0",
        api_version=PLUGIN_API_VERSION,
        publisher="VoxRigor supervisor tests",
        description="Protocol supervisor fixture.",
        required_permissions=required or [],
    )


def _descriptor() -> TestDescriptor:
    return TestDescriptor(
        test_id="demo.voice.diagnostic",
        version="0.1.0",
        name="Worker diagnostic",
        category="worker_test",
        description="A harmless protocol test descriptor.",
    )


def _hello() -> WorkerHello:
    return WorkerHello(
        protocol_version=WORKER_PROTOCOL_VERSION,
        worker_version="0.2.0",
        plugin_api_version=PLUGIN_API_VERSION,
    )


def _result(
    request_id: str,
    *,
    plugin_id: str = "demo.voice",
    test_id: str = "demo.voice.diagnostic",
    artifacts: tuple[WorkerArtifactReference, ...] = (),
) -> WorkerExecuteResponse:
    return WorkerExecuteResponse(
        request_id=request_id,
        plugin_id=plugin_id,
        test_id=test_id,
        status=ResultStatus.NO_ISSUE_OBSERVED,
        measurements={"passed": True},
        sample_accounting=WorkerSampleAccounting(input=1, evaluated=1, excluded=0),
        artifacts=artifacts,
    )


def _spec(
    *,
    permissions: tuple[PluginPermission, ...] = (),
    staged_inputs: tuple[WindowsHostStagedInput, ...] = (),
    policy: IsolationPolicy | None = None,
) -> WindowsWorkerExecutionSpec:
    return WindowsWorkerExecutionSpec(
        plugin_id="demo.voice",
        test_id="demo.voice.diagnostic",
        project_name="Windows worker supervisor tests",
        granted_permissions=permissions,
        staged_inputs=staged_inputs,
        policy=policy or IsolationPolicy(),
    )


class _CompleteBackend:
    backend_id = "windows-appcontainer-test"

    def preflight(self, _policy: IsolationPolicy) -> IsolationReadiness:
        return IsolationReadiness(
            backend_id=self.backend_id,
            runtime_version="native-test",
            verified=True,
            enforced_controls=tuple(sorted(REQUIRED_ISOLATION_CONTROLS)),
        )


class _FakeStaging:
    def __init__(self) -> None:
        self.closed = False
        self.close_calls = 0

    def close(self) -> None:
        self.close_calls += 1
        self.closed = True


class _FakeSession:
    def __init__(
        self,
        *,
        description: object | None = None,
        result: object | None = None,
        shutdown: object | None = None,
        malformed_result_id: bool = False,
        preserve_result_request_id: bool = False,
        description_failure: bool = False,
        cancel_acknowledges: bool = True,
        emit_execution_result: bool = True,
    ) -> None:
        self.responses: list[object] = [_hello()]
        self.description_override = description
        self.result_override = result
        self.shutdown_override = shutdown
        self.malformed_result_id = malformed_result_id
        self.preserve_result_request_id = preserve_result_request_id
        self.description_failure = description_failure
        self.cancel_acknowledges = cancel_acknowledges
        self.emit_execution_result = emit_execution_result
        self.sent: list[WorkerMessage] = []
        self.closed = False
        self.stderr_excerpt = ""

    def send(self, message: WorkerMessage) -> None:
        self.sent.append(message)
        if isinstance(message, WorkerDescribeRequest):
            if self.description_failure:
                self.responses.append(
                    WorkerFailure(
                        request_id=message.request_id,
                        code="plugin_load_error",
                        message="plugin load failed",
                    )
                )
            elif self.description_override is not None:
                self.responses.append(self.description_override)
            else:
                self.responses.append(
                    WorkerDescribeResponse(
                        request_id=message.request_id,
                        metadata=_metadata(),
                        tests=(_descriptor(),),
                    )
                )
        elif isinstance(message, WorkerExecuteRequest) and self.emit_execution_result:
            if isinstance(self.result_override, WorkerExecuteResponse):
                response = self.result_override
                if not self.preserve_result_request_id:
                    response = response.model_copy(update={"request_id": message.request_id})
                self.responses.append(response)
            elif self.result_override is not None:
                self.responses.append(self.result_override)
            elif self.malformed_result_id:
                self.responses.append(
                    _result(
                        message.request_id,
                        plugin_id="other.plugin",
                        test_id="other.plugin.diagnostic",
                    )
                )
            else:
                self.responses.append(_result(message.request_id))
        elif isinstance(message, WorkerCancelRequest) and self.cancel_acknowledges:
            self.responses.append(WorkerCancelled(request_id=message.request_id))
        elif isinstance(message, WorkerShutdownRequest):
            self.responses.append(self.shutdown_override or WorkerShutdownResponse())

    def receive(self, timeout: float) -> WorkerMessage:
        if not self.responses:
            raise TimeoutError("fake protocol response is not available")
        item = self.responses.pop(0)
        assert isinstance(
            item,
            (
                WorkerHello,
                WorkerDescribeResponse,
                WorkerExecuteResponse,
                WorkerFailure,
                WorkerCancelled,
                WorkerShutdownResponse,
            ),
        )
        return item

    def wait(self, timeout: float) -> int:
        assert timeout > 0
        return 0

    def close(self) -> None:
        self.closed = True


def _run(
    tmp_path: Path,
    *,
    session: _FakeSession | None = None,
    backend: object | None = None,
    spec: WindowsWorkerExecutionSpec | None = None,
    cancellation_event: threading.Event | None = None,
) -> tuple[object, _FakeStaging, _FakeSession | None, Path]:
    staging = _FakeStaging()
    selected_session = session or _FakeSession()
    calls = 0

    def session_factory(
        _staging: WindowsAppContainerStaging,
        _spec: WindowsWorkerExecutionSpec,
    ) -> _FakeSession:
        nonlocal calls
        calls += 1
        return selected_session

    supervisor = WindowsWorkerProtocolSupervisor(
        backend=backend or _CompleteBackend(),
        session_factory=session_factory,
    )
    provenance_path = tmp_path / "worker-provenance.json"
    result = supervisor.execute(
        cast(WindowsAppContainerStaging, staging),
        spec or _spec(),
        provenance_path=provenance_path,
        cancellation_event=cancellation_event,
    )
    assert calls == 1
    return result, staging, selected_session, provenance_path


def test_default_windows_backend_reports_missing_controls_and_fails_closed(
    tmp_path: Path,
) -> None:
    readiness = WindowsAppContainerBackend().preflight(IsolationPolicy())
    assert readiness.verified is False
    assert "open_file_limit" in readiness.missing_controls
    assert "bounded_output_directory" in readiness.missing_controls

    staging = _FakeStaging()
    launched = False

    def session_factory(
        _staging: WindowsAppContainerStaging,
        _spec: WindowsWorkerExecutionSpec,
    ) -> _FakeSession:
        nonlocal launched
        launched = True
        return _FakeSession()

    supervisor = WindowsWorkerProtocolSupervisor(session_factory=session_factory)
    provenance_path = tmp_path / "fail-closed.json"
    with pytest.raises(IsolationBackendUnavailable, match="execution remains disabled"):
        supervisor.execute(
            cast(WindowsAppContainerStaging, staging),
            _spec(),
            provenance_path=provenance_path,
        )

    provenance = load_worker_execution_provenance(provenance_path)
    assert provenance.status == "failed"
    assert provenance.failure_stage == "isolation_preflight"
    assert provenance.backend_verified is False
    assert staging.closed is True
    assert launched is False


def test_supervisor_completes_handshake_result_shutdown_and_provenance(
    tmp_path: Path,
) -> None:
    result, staging, session, provenance_path = _run(tmp_path)

    assert session is not None and session.closed
    assert staging.closed and staging.close_calls == 1
    description, execution = cast(tuple[WorkerDescribeResponse, WorkerExecuteResponse], result)
    provenance = load_worker_execution_provenance(provenance_path)

    assert description.metadata.plugin_id == "demo.voice"
    assert execution.status is ResultStatus.NO_ISSUE_OBSERVED
    assert execution.measurements == {"passed": True}
    assert provenance.status == "succeeded"
    assert provenance.backend_verified is True
    assert provenance.backend_runtime_version == "native-test"
    assert provenance.result_sha256 is not None
    assert provenance.exit_code == 0
    assert [type(message) for message in session.sent] == [
        WorkerDescribeRequest,
        WorkerExecuteRequest,
        WorkerShutdownRequest,
    ]


def test_supervisor_rejects_worker_description_failure_and_records_stage(
    tmp_path: Path,
) -> None:
    session = _FakeSession(description_failure=True)
    staging = _FakeStaging()
    supervisor = WindowsWorkerProtocolSupervisor(
        backend=_CompleteBackend(),
        session_factory=lambda *_args: session,
    )
    path = tmp_path / "description-failure.json"

    with pytest.raises(WindowsWorkerExecutionError, match="plugin description"):
        supervisor.execute(
            cast(WindowsAppContainerStaging, staging),
            _spec(),
            provenance_path=path,
        )

    provenance = load_worker_execution_provenance(path)
    assert provenance.status == "failed"
    assert provenance.failure_stage == "plugin_description"
    assert session.closed
    assert staging.closed


def test_supervisor_rejects_worker_failure_with_wrong_request_id(
    tmp_path: Path,
) -> None:
    wrong_id = "223e4567-e89b-42d3-a456-426614174000"
    cases = (
        (
            "description",
            _FakeSession(
                description=WorkerFailure(
                    request_id=wrong_id,
                    code="plugin_load_error",
                    message="sanitized failure",
                )
            ),
            "plugin_description",
        ),
        (
            "execution",
            _FakeSession(
                result=WorkerFailure(
                    request_id=wrong_id,
                    code="plugin_execution_error",
                    message="sanitized failure",
                )
            ),
            "plugin_execution",
        ),
    )
    for name, session, expected_stage in cases:
        staging = _FakeStaging()
        supervisor = WindowsWorkerProtocolSupervisor(
            backend=_CompleteBackend(),
            session_factory=lambda *_args, selected=session: selected,
        )
        path = tmp_path / f"wrong-failure-id-{name}.json"
        with pytest.raises(WindowsWorkerExecutionError, match=expected_stage):
            supervisor.execute(
                cast(WindowsAppContainerStaging, staging),
                _spec(),
                provenance_path=path,
            )
        provenance = load_worker_execution_provenance(path)
        assert provenance.status == "failed"
        assert provenance.failure_stage == expected_stage
        assert provenance.failure_type == "WindowsWorkerProtocolError"
        assert session.closed
        assert staging.closed


def test_supervisor_deadline_includes_runtime_staging_and_launch(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    from voxrigor.plugin_worker import windows_supervisor as supervisor_module

    clock = [0.0]
    monkeypatch.setattr(supervisor_module.time, "monotonic", lambda: clock[0])
    session = _FakeSession()
    staging = _FakeStaging()

    def factory(
        _staging: WindowsAppContainerStaging,
        _spec: WindowsWorkerExecutionSpec,
    ) -> _FakeSession:
        # Model a staging/runtime copy that consumes the whole wall-clock budget.
        clock[0] = 5.0
        return session

    supervisor = WindowsWorkerProtocolSupervisor(
        backend=_CompleteBackend(),
        session_factory=factory,
    )
    path = tmp_path / "launch-deadline.json"
    with pytest.raises(TimeoutError, match="wall-clock budget"):
        supervisor.execute(
            cast(WindowsAppContainerStaging, staging),
            _spec(policy=IsolationPolicy(wall_time_seconds=1)),
            provenance_path=path,
        )

    provenance = load_worker_execution_provenance(path)
    assert provenance.status == "timed_out"
    assert provenance.failure_stage == "protocol_handshake"
    assert session.closed
    assert staging.closed


def test_provenance_reservation_failure_still_cleans_staging(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    from voxrigor.plugin_worker import windows_supervisor as supervisor_module

    staging = _FakeStaging()

    def fail_reservation(*_args: object, **_kwargs: object) -> None:
        raise OSError("simulated provenance reservation failure")

    monkeypatch.setattr(
        supervisor_module,
        "write_worker_execution_provenance",
        fail_reservation,
    )
    supervisor = WindowsWorkerProtocolSupervisor(
        backend=_CompleteBackend(),
        session_factory=lambda *_args: _FakeSession(),
    )
    with pytest.raises(OSError, match="reservation failure"):
        supervisor.execute(
            cast(WindowsAppContainerStaging, staging),
            _spec(),
            provenance_path=tmp_path / "reservation-failed.json",
        )

    assert staging.closed
    assert staging.close_calls == 1


def test_supervisor_rejects_mismatched_description_request_id(
    tmp_path: Path,
) -> None:
    session = _FakeSession(
        description=WorkerDescribeResponse(
            request_id=REQUEST_ID,
            metadata=_metadata(),
            tests=(_descriptor(),),
        )
    )
    staging = _FakeStaging()
    supervisor = WindowsWorkerProtocolSupervisor(
        backend=_CompleteBackend(),
        session_factory=lambda *_args: session,
    )

    with pytest.raises(WindowsWorkerExecutionError, match="plugin-description|plugin_description"):
        supervisor.execute(
            cast(WindowsAppContainerStaging, staging),
            _spec(),
            provenance_path=tmp_path / "bad-description-id.json",
        )

    assert session.closed
    assert staging.closed


def test_supervisor_rejects_result_with_wrong_execution_request_id(
    tmp_path: Path,
) -> None:
    session = _FakeSession(
        result=_result(REQUEST_ID),
        preserve_result_request_id=True,
    )
    staging = _FakeStaging()
    supervisor = WindowsWorkerProtocolSupervisor(
        backend=_CompleteBackend(),
        session_factory=lambda *_args: session,
    )
    path = tmp_path / "wrong-result-request-id.json"

    with pytest.raises(WindowsWorkerExecutionError, match="plugin_execution"):
        supervisor.execute(
            cast(WindowsAppContainerStaging, staging),
            _spec(),
            provenance_path=path,
        )

    provenance = load_worker_execution_provenance(path)
    assert provenance.failure_stage == "plugin_execution"
    assert provenance.failure_type == "WindowsWorkerProtocolError"
    assert session.closed
    assert staging.closed


def test_supervisor_rejects_mismatched_result_identities(
    tmp_path: Path,
) -> None:
    session = _FakeSession(malformed_result_id=True)
    staging = _FakeStaging()
    supervisor = WindowsWorkerProtocolSupervisor(
        backend=_CompleteBackend(),
        session_factory=lambda *_args: session,
    )

    with pytest.raises(WindowsWorkerExecutionError, match="plugin_execution"):
        supervisor.execute(
            cast(WindowsAppContainerStaging, staging),
            _spec(),
            provenance_path=tmp_path / "bad-result-id.json",
        )

    provenance = load_worker_execution_provenance(tmp_path / "bad-result-id.json")
    assert provenance.failure_stage == "plugin_execution"
    assert session.closed
    assert staging.closed


def test_supervisor_discards_results_after_cancellation_and_records_cancelled(
    tmp_path: Path,
) -> None:
    cancellation = threading.Event()
    cancellation.set()
    session = _FakeSession()
    staging = _FakeStaging()
    supervisor = WindowsWorkerProtocolSupervisor(
        backend=_CompleteBackend(),
        session_factory=lambda *_args: session,
    )
    path = tmp_path / "cancelled.json"

    with pytest.raises(WindowsWorkerExecutionCancelled):
        supervisor.execute(
            cast(WindowsAppContainerStaging, staging),
            _spec(),
            provenance_path=path,
            cancellation_event=cancellation,
        )

    assert any(isinstance(message, WorkerCancelRequest) for message in session.sent)
    provenance = load_worker_execution_provenance(path)
    assert provenance.status == "cancelled"
    assert provenance.failure_stage == "plugin_execution"
    assert session.closed
    assert staging.closed


def test_supervisor_rejects_unreconciled_results_and_artifacts(
    tmp_path: Path,
) -> None:
    artifact = WorkerArtifactReference(
        relative_path="report.json",
        display_name="report.json",
        media_type="application/json",
        size_bytes=2,
        sha256="a" * 64,
    )
    for name, response in (
        (
            "unreconciled",
            _result("123e4567-e89b-42d3-a456-426614174000").model_copy(
                update={
                    "sample_accounting": WorkerSampleAccounting(
                        input=3,
                        evaluated=1,
                        excluded=0,
                    )
                }
            ),
        ),
        (
            "artifact",
            _result(
                "123e4567-e89b-42d3-a456-426614174000",
                artifacts=(artifact,),
            ),
        ),
    ):
        session = _FakeSession(result=response)
        staging = _FakeStaging()
        supervisor = WindowsWorkerProtocolSupervisor(
            backend=_CompleteBackend(),
            session_factory=lambda *_args, selected=session: selected,
        )
        with pytest.raises(WindowsWorkerExecutionError, match="artifacts|plugin_execution"):
            supervisor.execute(
                cast(WindowsAppContainerStaging, staging),
                _spec(),
                provenance_path=tmp_path / f"{name}.json",
            )
        assert session.closed
        assert staging.closed
        if name == "artifact":
            provenance = load_worker_execution_provenance(tmp_path / "artifact.json")
            assert provenance.result_sha256 is not None
            assert provenance.declared_artifacts == (artifact,)


@pytest.mark.parametrize(
    ("process_exit_code", "recorded_exit_code"),
    ((7, 7), (0xC0000005, None)),
)
def test_supervisor_records_only_exit_codes_supported_by_provenance(
    process_exit_code: int,
    recorded_exit_code: int | None,
    tmp_path: Path,
) -> None:
    class ExitedSession(_FakeSession):
        def wait(self, timeout: float) -> int:
            assert timeout > 0
            return process_exit_code

    staging = _FakeStaging()
    session = ExitedSession()
    supervisor = WindowsWorkerProtocolSupervisor(
        backend=_CompleteBackend(),
        session_factory=lambda *_args: session,
    )
    path = tmp_path / f"exit-{process_exit_code}.json"

    with pytest.raises(WindowsWorkerExecutionError, match="exited with status"):
        supervisor.execute(
            cast(WindowsAppContainerStaging, staging),
            _spec(),
            provenance_path=path,
        )

    provenance = load_worker_execution_provenance(path)
    assert provenance.status == "failed"
    assert provenance.failure_stage == "worker_shutdown"
    assert provenance.exit_code == recorded_exit_code
    assert session.closed
    assert staging.closed


def test_supervisor_refuses_unsupported_permissions_before_preflight(
    tmp_path: Path,
) -> None:
    staging = _FakeStaging()
    preflight_called = False

    class Backend:
        backend_id = "never-called"

        def preflight(self, _policy: IsolationPolicy) -> IsolationReadiness:
            nonlocal preflight_called
            preflight_called = True
            raise AssertionError("preflight should not run")

    supervisor = WindowsWorkerProtocolSupervisor(
        backend=Backend(),
        session_factory=lambda *_args: _FakeSession(),
    )
    spec = _spec(permissions=(PluginPermission.FILESYSTEM_WRITE,))
    path = tmp_path / "unsupported-write.json"

    with pytest.raises(
        WindowsWorkerExecutionError, match="permissions are unsupported"
    ) as failure:
        supervisor.execute(
            cast(WindowsAppContainerStaging, staging),
            spec,
            provenance_path=path,
        )

    assert not isinstance(failure.value, IsolationBackendUnavailable)
    assert preflight_called is False
    provenance = load_worker_execution_provenance(path)
    assert provenance.failure_stage == "permission_validation"
    assert staging.closed


def test_supervisor_times_out_non_cooperative_worker_and_records_timed_out(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    from voxrigor.plugin_worker import windows_supervisor as supervisor_module

    monkeypatch.setattr(supervisor_module, "_CANCEL_GRACE_SECONDS", 0.001)
    cancellation = threading.Event()
    cancellation.set()
    session = _FakeSession(
        cancel_acknowledges=False,
        emit_execution_result=False,
    )
    staging = _FakeStaging()
    supervisor = WindowsWorkerProtocolSupervisor(
        backend=_CompleteBackend(),
        session_factory=lambda *_args: session,
    )
    path = tmp_path / "non-cooperative-timeout.json"

    with pytest.raises(WindowsWorkerExecutionCancelled):
        supervisor.execute(
            cast(WindowsAppContainerStaging, staging),
            _spec(),
            provenance_path=path,
            cancellation_event=cancellation,
        )

    provenance = load_worker_execution_provenance(path)
    assert provenance.status == "cancelled"
    assert provenance.failure_type == "WindowsWorkerExecutionCancelled"
    assert session.closed
    assert staging.closed


def test_supervisor_rejects_duplicate_permission_grants_before_preflight(
    tmp_path: Path,
) -> None:
    preflight_called = False

    class Backend:
        backend_id = "duplicate-grants-test"

        def preflight(self, _policy: IsolationPolicy) -> IsolationReadiness:
            nonlocal preflight_called
            preflight_called = True
            raise AssertionError("preflight should not run for duplicate permissions")

    staging = _FakeStaging()
    supervisor = WindowsWorkerProtocolSupervisor(
        backend=Backend(),
        session_factory=lambda *_args: _FakeSession(),
    )
    with pytest.raises(WindowsWorkerExecutionError, match="grants must be unique"):
        supervisor.execute(
            cast(WindowsAppContainerStaging, staging),
            _spec(permissions=(PluginPermission.AUDIO_READ, PluginPermission.AUDIO_READ)),
            provenance_path=tmp_path / "duplicate-grants.json",
        )

    assert preflight_called is False
    assert staging.closed
    provenance = load_worker_execution_provenance(tmp_path / "duplicate-grants.json")
    assert provenance.failure_stage == "permission_validation"


def test_supervisor_validates_test_identity_before_preflight_and_worker_launch(
    tmp_path: Path,
) -> None:
    preflight_called = False

    class Backend:
        backend_id = "invalid-request-test"

        def preflight(self, _policy: IsolationPolicy) -> IsolationReadiness:
            nonlocal preflight_called
            preflight_called = True
            return _CompleteBackend().preflight(IsolationPolicy())

    staging = _FakeStaging()
    session_factory_called = False

    def session_factory(
        _staging: WindowsAppContainerStaging,
        _spec: WindowsWorkerExecutionSpec,
    ) -> _FakeSession:
        nonlocal session_factory_called
        session_factory_called = True
        return _FakeSession()

    supervisor = WindowsWorkerProtocolSupervisor(
        backend=Backend(),
        session_factory=session_factory,
    )
    with pytest.raises(
        WindowsWorkerExecutionError,
        match="specification failed protocol validation",
    ):
        supervisor.execute(
            cast(WindowsAppContainerStaging, staging),
            WindowsWorkerExecutionSpec(
                plugin_id="demo.voice",
                test_id="other.plugin.test",
                project_name="Invalid test identity",
            ),
            provenance_path=tmp_path / "invalid-spec.json",
        )

    assert preflight_called is False
    assert session_factory_called is False
    assert staging.closed
    provenance = load_worker_execution_provenance(tmp_path / "invalid-spec.json")
    assert provenance.failure_stage == "permission_validation"


def test_supervisor_rejects_relative_staged_input_path_before_preflight(
    tmp_path: Path,
) -> None:
    preflight_called = False

    class Backend:
        backend_id = "relative-input-test"

        def preflight(self, _policy: IsolationPolicy) -> IsolationReadiness:
            nonlocal preflight_called
            preflight_called = True
            return _CompleteBackend().preflight(IsolationPolicy())

    reference = StagedInputReference(
        input_id="audio_relative",
        sha256="a" * 64,
        size_bytes=5,
        media_kind="audio",
        display_name="voice.wav",
    )
    staging = _FakeStaging()
    session_factory_called = False

    def session_factory(
        _staging: WindowsAppContainerStaging,
        _spec: WindowsWorkerExecutionSpec,
    ) -> _FakeSession:
        nonlocal session_factory_called
        session_factory_called = True
        return _FakeSession()

    supervisor = WindowsWorkerProtocolSupervisor(
        backend=Backend(),
        session_factory=session_factory,
    )
    with pytest.raises(WindowsWorkerExecutionError, match="source paths must be absolute"):
        supervisor.execute(
            cast(WindowsAppContainerStaging, staging),
            _spec(
                permissions=(PluginPermission.AUDIO_READ,),
                staged_inputs=(WindowsHostStagedInput(reference, Path("relative-voice.wav")),),
            ),
            provenance_path=tmp_path / "relative-input.json",
        )

    assert preflight_called is False
    assert session_factory_called is False
    assert staging.closed
    provenance = load_worker_execution_provenance(tmp_path / "relative-input.json")
    assert provenance.failure_stage == "permission_validation"


def test_worker_protocol_session_bounds_stderr_and_decodes_frames() -> None:
    class FakeProcess:
        def __init__(self) -> None:
            self.stdin = io.BytesIO()
            self.stdout = io.BytesIO(encode_worker_frame(_hello()))
            self.stderr = io.BytesIO(b"x" * 20_000)
            self.closed = False

        def wait(self, timeout_seconds: float | None = None) -> int:
            assert timeout_seconds is None or timeout_seconds > 0
            return 0

        def close(self) -> None:
            self.closed = True

    process = FakeProcess()
    session = WindowsWorkerProtocolSession(cast(WindowsAppContainerProcess, process))
    try:
        assert session.receive(1) == _hello()
    finally:
        session.close()

    assert process.closed
    assert len(session.stderr_excerpt.encode("utf-8")) <= 16_384


def test_worker_protocol_session_rejects_invalid_frames_and_closes_process() -> None:
    class FakeProcess:
        def __init__(self) -> None:
            self.stdin = io.BytesIO()
            self.stdout = io.BytesIO(b'{"kind":"unknown"}\n')
            self.stderr = io.BytesIO()
            self.closed = False

        def wait(self, timeout_seconds: float | None = None) -> int:
            return 0

        def close(self) -> None:
            self.closed = True

    process = FakeProcess()
    session = WindowsWorkerProtocolSession(cast(WindowsAppContainerProcess, process))
    with pytest.raises(WindowsWorkerProtocolError, match="invalid protocol frame"):
        session.receive(1)
    session.close()
    assert process.closed


def test_windows_spec_requires_grants_for_staged_inputs_and_unique_ids(
    tmp_path: Path,
) -> None:
    path = tmp_path / "voice.wav"
    path.write_bytes(b"audio")
    reference = StagedInputReference(
        input_id="audio_01",
        sha256="a" * 64,
        size_bytes=5,
        media_kind="audio",
        display_name="voice.wav",
    )
    supervisor = WindowsWorkerProtocolSupervisor(
        backend=_CompleteBackend(),
        session_factory=lambda *_args: _FakeSession(),
    )
    assert (
        _spec(
            permissions=(PluginPermission.AUDIO_READ,),
            staged_inputs=(WindowsHostStagedInput(reference, path),),
        )
        .staged_inputs[0]
        .reference
        == reference
    )

    staging = _FakeStaging()
    with pytest.raises(WindowsWorkerExecutionError, match="requires the 'audio.read' grant"):
        supervisor.execute(
            cast(WindowsAppContainerStaging, staging),
            _spec(staged_inputs=(WindowsHostStagedInput(reference, path),)),
            provenance_path=tmp_path / "missing-audio-grant.json",
        )
    assert staging.closed

    duplicate_staging = _FakeStaging()
    with pytest.raises(WindowsWorkerExecutionError, match="IDs must be unique"):
        supervisor.execute(
            cast(WindowsAppContainerStaging, duplicate_staging),
            _spec(
                permissions=(PluginPermission.AUDIO_READ,),
                staged_inputs=(
                    WindowsHostStagedInput(reference, path),
                    WindowsHostStagedInput(reference, path),
                ),
            ),
            provenance_path=tmp_path / "duplicate-input-ids.json",
        )
    assert duplicate_staging.closed
