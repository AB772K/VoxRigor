"""Fail-closed Windows AppContainer worker protocol supervision.

The transport and orchestration are implemented for integration and testing.
The Windows backend is intentionally not registered: the current Job Object
cannot enforce an open-handle ceiling and writable Temp/output paths have no
hard per-run disk quota. Normal execution is rejected before worker launch.
"""

from __future__ import annotations

import hashlib
import json
import platform
import queue
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import BinaryIO, Protocol
from uuid import uuid4

from voxrigor import __version__
from voxrigor.plugin_worker.isolation import (
    REQUIRED_ISOLATION_CONTROLS,
    IsolationBackendUnavailable,
    IsolationPolicy,
    IsolationReadiness,
)
from voxrigor.plugin_worker.protocol import (
    MAX_WORKER_FRAME_BYTES,
    StagedInputReference,
    WorkerCancelled,
    WorkerCancelRequest,
    WorkerDescribeRequest,
    WorkerDescribeResponse,
    WorkerExecuteRequest,
    WorkerExecuteResponse,
    WorkerFailure,
    WorkerHello,
    WorkerMessage,
    WorkerProtocolError,
    WorkerResourceLimits,
    WorkerShutdownRequest,
    WorkerShutdownResponse,
    read_worker_message,
    write_worker_message,
)
from voxrigor.plugin_worker.provenance import (
    WorkerExecutionProvenance,
    seal_worker_execution_provenance,
    write_worker_execution_provenance,
)
from voxrigor.plugin_worker.windows_process import (
    WindowsAppContainerProcess,
    WindowsAppContainerProcessError,
)
from voxrigor.plugin_worker.windows_staging import WindowsAppContainerStaging
from voxrigor.plugins import PluginPermission

_STDERR_CAPTURE_BYTES = 16_384
_CANCEL_GRACE_SECONDS = 2.0


class WindowsWorkerProtocolError(RuntimeError):
    """Raised when a Windows worker stream or lifecycle violates the protocol."""


class WindowsWorkerExecutionError(IsolationBackendUnavailable):
    """Raised when Windows execution cannot be proven safe or the worker fails."""


class WindowsWorkerExecutionCancelled(WindowsWorkerExecutionError):
    """Raised when a Windows worker run is cancelled by the host."""


class WindowsWorkerCleanupError(WindowsWorkerExecutionError):
    """Raised when process, pipe or staging resources cannot be cleaned up."""


class WindowsAppContainerBackend:
    """Fail-closed backend descriptor for the current Windows isolation primitives.

    This class is deliberately not registered with VoxRigor. Native probes
    verify a number of controls, but hard output-disk and open-handle limits
    are not enforced. Additional host isolation controls are also unverified.
    """

    backend_id = "windows-appcontainer"

    def preflight(self, policy: IsolationPolicy) -> IsolationReadiness:
        enforced = (
            "separate_process",
            "restricted_identity",
            "staged_inputs_only",
            "no_network",
            "cpu_limit",
            "memory_limit",
            "process_limit",
            "wall_time_limit",
            "child_process_cleanup",
        )
        missing = tuple(sorted(REQUIRED_ISOLATION_CONTROLS - set(enforced)))
        return IsolationReadiness(
            backend_id=self.backend_id,
            runtime_version=platform.version() if platform.system() == "Windows" else "unsupported",
            verified=False,
            enforced_controls=enforced,
            missing_controls=missing,
            detail=(
                "Windows plugin execution is disabled: an open-handle ceiling and a hard "
                "per-run writable-disk quota are not enforced, and additional host "
                "isolation controls remain unverified."
            ),
        )


class _ProtocolSession(Protocol):
    stderr_excerpt: str

    def send(self, message: WorkerMessage) -> None: ...

    def receive(self, timeout: float) -> WorkerMessage: ...

    def wait(self, timeout: float) -> int: ...

    def close(self) -> None: ...


class WindowsWorkerProtocolSession:
    """Bounded JSON-lines transport over an AppContainer process's stdio pipes."""

    def __init__(self, process: WindowsAppContainerProcess) -> None:
        self.process = process
        self._messages: queue.Queue[WorkerMessage | BaseException | None] = queue.Queue(maxsize=1)
        self._stderr = bytearray()
        self._stderr_lock = threading.Lock()
        self._closing = threading.Event()
        self._closed = False
        if process.stdin is None or process.stdout is None or process.stderr is None:
            try:
                process.close()
            finally:
                raise WindowsWorkerProtocolError(
                    "The AppContainer process did not expose all three IPC streams"
                )

        self._stdout_thread = threading.Thread(
            target=self._read_protocol,
            args=(process.stdout,),
            name="voxrigor-windows-worker-stdout",
            daemon=True,
        )
        self._stderr_thread = threading.Thread(
            target=self._read_stderr,
            args=(process.stderr,),
            name="voxrigor-windows-worker-stderr",
            daemon=True,
        )
        try:
            self._stdout_thread.start()
            self._stderr_thread.start()
        except BaseException:
            self._closing.set()
            process.close()
            raise

    def _enqueue(self, item: WorkerMessage | BaseException | None) -> bool:
        while not self._closing.is_set():
            try:
                self._messages.put(item, timeout=0.1)
                return True
            except queue.Full:
                continue
        return False

    def _read_protocol(self, stream: BinaryIO) -> None:
        while not self._closing.is_set():
            try:
                message = read_worker_message(stream, max_bytes=MAX_WORKER_FRAME_BYTES)
                if not self._enqueue(message):
                    return
                if message is None:
                    return
            except BaseException as exc:
                self._enqueue(exc)
                return

    def _read_stderr(self, stream: BinaryIO) -> None:
        while not self._closing.is_set():
            try:
                block = stream.read(4096)
            except (OSError, ValueError):
                return
            if not block:
                return
            with self._stderr_lock:
                remaining = _STDERR_CAPTURE_BYTES - len(self._stderr)
                if remaining > 0:
                    self._stderr.extend(block[:remaining])

    @property
    def stderr_excerpt(self) -> str:
        with self._stderr_lock:
            return bytes(self._stderr).decode("utf-8", errors="replace")

    def send(self, message: WorkerMessage) -> None:
        if self._closed or self.process.stdin is None:
            raise WindowsWorkerProtocolError("The Windows worker stdin is closed")
        try:
            write_worker_message(self.process.stdin, message, max_bytes=MAX_WORKER_FRAME_BYTES)
        except (OSError, ValueError, WorkerProtocolError) as exc:
            raise WindowsWorkerProtocolError(
                "Could not send a valid Windows worker protocol frame"
            ) from exc

    def receive(self, timeout: float) -> WorkerMessage:
        if self._closed:
            raise WindowsWorkerProtocolError("The Windows worker session is closed")
        if timeout <= 0:
            raise TimeoutError("Windows worker exceeded its wall-clock budget")
        try:
            item = self._messages.get(timeout=timeout)
        except queue.Empty as exc:
            raise TimeoutError("Windows worker exceeded its wall-clock budget") from exc
        if item is None:
            raise WindowsWorkerProtocolError("Windows worker closed its protocol stream")
        if isinstance(item, BaseException):
            raise WindowsWorkerProtocolError(
                f"Windows worker emitted an invalid protocol frame ({type(item).__name__})"
            ) from item
        return item

    def wait(self, timeout: float) -> int:
        if self._closed:
            raise WindowsWorkerProtocolError("The Windows worker session is closed")
        try:
            return self.process.wait(timeout_seconds=timeout)
        except (TimeoutError, WindowsAppContainerProcessError):
            raise

    def close(self) -> None:
        if self._closed:
            return
        self._closing.set()
        failure: BaseException | None = None
        try:
            self.process.close()
        except BaseException as exc:
            failure = exc
        self._stdout_thread.join(timeout=2)
        self._stderr_thread.join(timeout=2)
        alive = [
            thread.name
            for thread in (self._stdout_thread, self._stderr_thread)
            if thread.is_alive()
        ]
        if alive and failure is None:
            failure = TimeoutError(
                "Windows worker pipe reader threads did not stop: " + ", ".join(alive)
            )
        self._closed = failure is None
        if failure is not None:
            raise WindowsWorkerCleanupError(
                "Could not confirm Windows worker process and pipe cleanup"
            ) from failure

    def __enter__(self) -> WindowsWorkerProtocolSession:
        return self

    def __exit__(
        self,
        exc_type: object,
        exc: object,
        traceback: object,
    ) -> None:
        try:
            self.close()
        except WindowsWorkerCleanupError as cleanup_error:
            if isinstance(exc, BaseException):
                cleanup_error.add_note(
                    f"The worker operation was already failing with {type(exc).__name__}: {exc}"
                )
            raise


@dataclass(frozen=True, slots=True)
class WindowsHostStagedInput:
    """Host path paired with one opaque, digest-verified worker input reference."""

    reference: StagedInputReference
    source_path: Path


@dataclass(frozen=True, slots=True)
class WindowsWorkerExecutionSpec:
    """One Windows AppContainer request; filesystem writes are not supported."""

    plugin_id: str
    test_id: str
    project_name: str
    granted_permissions: tuple[PluginPermission, ...] = ()
    staged_inputs: tuple[WindowsHostStagedInput, ...] = ()
    policy: IsolationPolicy = IsolationPolicy()


def _persist_provenance(
    path: Path,
    provenance: WorkerExecutionProvenance,
    **updates: object,
) -> WorkerExecutionProvenance:
    expected = provenance.record_sha256
    if expected is None:
        raise WindowsWorkerExecutionError("The current Windows provenance record is not sealed")
    updated = provenance.model_copy(update={"record_sha256": None, **updates})
    sealed = seal_worker_execution_provenance(updated)
    write_worker_execution_provenance(
        path,
        sealed,
        expected_current_sha256=expected,
    )
    return sealed


def _result_digest(result: WorkerExecuteResponse) -> str:
    payload = json.dumps(
        result.model_dump(mode="json"),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _validate_windows_spec(
    spec: WindowsWorkerExecutionSpec,
    *,
    request_id: str,
) -> tuple[StagedInputReference, ...]:
    if not isinstance(spec.granted_permissions, tuple) or any(
        not isinstance(permission, PluginPermission) for permission in spec.granted_permissions
    ):
        raise WindowsWorkerExecutionError(
            "Windows permission grants must be a tuple of permissions"
        )
    if not isinstance(spec.staged_inputs, tuple) or any(
        not isinstance(item, WindowsHostStagedInput) for item in spec.staged_inputs
    ):
        raise WindowsWorkerExecutionError(
            "Windows staged inputs must be a tuple of host input references"
        )
    if len(set(spec.granted_permissions)) != len(spec.granted_permissions):
        raise WindowsWorkerExecutionError("Windows worker permission grants must be unique")
    if (
        spec.policy.network_enabled
        or spec.policy.microphone_enabled
        or spec.policy.host_filesystem_enabled
    ):
        raise WindowsWorkerExecutionError(
            "Windows AppContainer policy denies network, microphone and general host-filesystem access"
        )
    unsupported = set(spec.granted_permissions) - {
        PluginPermission.AUDIO_READ,
        PluginPermission.FILESYSTEM_READ,
        PluginPermission.MODEL_LOAD,
    }
    if unsupported:
        raise WindowsWorkerExecutionError(
            "Windows worker permissions are unsupported: "
            + ", ".join(sorted(item.value for item in unsupported))
        )
    references: list[StagedInputReference] = []
    for staged in spec.staged_inputs:
        if not isinstance(staged.reference, StagedInputReference):
            raise WindowsWorkerExecutionError("Windows staged input reference has an invalid type")
        if not isinstance(staged.source_path, Path) or not staged.source_path.is_absolute():
            raise WindowsWorkerExecutionError("Windows staged input source paths must be absolute")
        media_kind = staged.reference.media_kind.lower()
        if media_kind == "audio" or media_kind.startswith("audio_"):
            required = PluginPermission.AUDIO_READ
        elif media_kind == "model" or media_kind.startswith("model_"):
            required = PluginPermission.MODEL_LOAD
        else:
            required = PluginPermission.FILESYSTEM_READ
        if required not in spec.granted_permissions:
            raise WindowsWorkerExecutionError(
                f"Staged input kind {media_kind!r} requires the {required.value!r} grant"
            )
        references.append(staged.reference)
    if len({item.input_id for item in references}) != len(references):
        raise WindowsWorkerExecutionError("Windows staged input IDs must be unique")
    limits = WorkerResourceLimits(
        wall_time_seconds=spec.policy.wall_time_seconds,
        cpu_time_seconds=spec.policy.cpu_time_seconds,
        memory_bytes=spec.policy.memory_bytes,
        process_count=spec.policy.process_count,
        open_file_count=spec.policy.open_file_count,
        output_bytes=spec.policy.output_bytes,
    )
    try:
        WorkerExecuteRequest(
            request_id=request_id,
            plugin_id=spec.plugin_id,
            test_id=spec.test_id,
            project_name=spec.project_name,
            staged_inputs=tuple(references),
            limits=limits,
        )
    except ValueError as exc:
        raise WindowsWorkerExecutionError(
            "Windows worker execution specification failed protocol validation"
        ) from exc
    return tuple(references)


class WindowsWorkerProtocolSupervisor:
    """Host protocol orchestration that still requires a separately verified backend."""

    def __init__(
        self,
        backend: object | None = None,
        *,
        session_factory: Callable[
            [WindowsAppContainerStaging, WindowsWorkerExecutionSpec],
            _ProtocolSession,
        ]
        | None = None,
    ) -> None:
        self.backend = backend or WindowsAppContainerBackend()
        self.session_factory = session_factory or self._launch_session

    @staticmethod
    def _launch_session(
        staging: WindowsAppContainerStaging,
        spec: WindowsWorkerExecutionSpec,
    ) -> WindowsWorkerProtocolSession:
        python_executable = staging.stage_python_runtime(spec.plugin_id)
        staging.stage_inputs(
            tuple((item.reference, item.source_path) for item in spec.staged_inputs)
        )
        environment = staging.layout.worker_environment()
        environment.pop("VOXRIGOR_WORKER_OUTPUT_DIR", None)
        process = WindowsAppContainerProcess(
            staging.profile,
            (
                str(python_executable),
                "-m",
                "voxrigor.plugin_worker.worker_main",
            ),
            cwd=str(staging.runtime),
            environment=environment,
            policy=spec.policy,
        )
        return WindowsWorkerProtocolSession(process)

    def _require_verified_backend(self, policy: IsolationPolicy) -> IsolationReadiness:
        try:
            readiness = self.backend.preflight(policy)  # type: ignore[attr-defined]
        except Exception as exc:
            raise IsolationBackendUnavailable(
                f"Windows isolation preflight failed ({type(exc).__name__})"
            ) from exc
        if not isinstance(readiness, IsolationReadiness):
            raise IsolationBackendUnavailable(
                "Windows preflight returned an invalid readiness record"
            )
        backend_id = getattr(self.backend, "backend_id", None)
        if readiness.backend_id != backend_id:
            raise IsolationBackendUnavailable("Windows preflight backend identity did not match")
        enforced = set(readiness.enforced_controls)
        unknown = enforced - REQUIRED_ISOLATION_CONTROLS
        if unknown:
            raise IsolationBackendUnavailable(
                "Windows preflight reported unknown controls: " + ", ".join(sorted(unknown))
            )
        missing = tuple(
            sorted((REQUIRED_ISOLATION_CONTROLS - enforced) | set(readiness.missing_controls))
        )
        if not readiness.verified or missing:
            raise IsolationBackendUnavailable(
                "Windows plugin execution remains disabled; required controls are unverified: "
                + ", ".join(missing or ("verified_boundary",))
            )
        return readiness

    def execute(
        self,
        staging: WindowsAppContainerStaging,
        spec: WindowsWorkerExecutionSpec,
        *,
        provenance_path: Path,
        cancellation_event: threading.Event | None = None,
    ) -> tuple[WorkerDescribeResponse, WorkerExecuteResponse]:
        """Run one protocol exchange, writing provenance and cleaning the stage on every path."""

        started_at = datetime.now(UTC)
        run_id = uuid4()
        describe_id = uuid4()
        execute_id = uuid4()
        input_references = (
            tuple(
                item.reference
                for item in spec.staged_inputs
                if isinstance(item, WindowsHostStagedInput)
                and isinstance(item.reference, StagedInputReference)
            )
            if isinstance(spec.staged_inputs, tuple)
            else ()
        )
        granted_permissions = (
            tuple(
                sorted(
                    permission.value
                    for permission in spec.granted_permissions
                    if isinstance(permission, PluginPermission)
                )
            )
            if isinstance(spec.granted_permissions, tuple)
            else ()
        )
        backend_id = getattr(self.backend, "backend_id", "windows-appcontainer")
        provenance = seal_worker_execution_provenance(
            WorkerExecutionProvenance(
                run_id=run_id,
                describe_request_id=describe_id,
                execute_request_id=execute_id,
                started_at=started_at,
                status="started",
                framework_version=__version__,
                host_python_version=platform.python_version(),
                host_platform=platform.platform(),
                backend_id=backend_id,
                worker_image="windows-appcontainer-staged-python-runtime",
                project_name=spec.project_name,
                plugin_id=spec.plugin_id,
                test_id=spec.test_id,
                granted_permissions=granted_permissions,
                policy=spec.policy,
                staged_inputs=input_references,
            )
        )
        try:
            write_worker_execution_provenance(provenance_path, provenance, create=True)
        except BaseException as exc:
            try:
                staging.close()
            except BaseException as cleanup_error:
                exc.add_note(
                    "Windows staging cleanup after provenance reservation failure also failed "
                    f"({type(cleanup_error).__name__})."
                )
            raise

        stage = "permission_validation"
        exit_code: int | None = None
        try:
            input_references = _validate_windows_spec(spec, request_id=str(execute_id))
            limits = WorkerResourceLimits(
                wall_time_seconds=spec.policy.wall_time_seconds,
                cpu_time_seconds=spec.policy.cpu_time_seconds,
                memory_bytes=spec.policy.memory_bytes,
                process_count=spec.policy.process_count,
                open_file_count=spec.policy.open_file_count,
                output_bytes=spec.policy.output_bytes,
            )
            stage = "isolation_preflight"
            readiness = self._require_verified_backend(spec.policy)
            provenance = _persist_provenance(
                provenance_path,
                provenance,
                backend_runtime_version=readiness.runtime_version,
                backend_verified=True,
                enforced_controls=tuple(sorted(readiness.enforced_controls)),
            )

            deadline = time.monotonic() + spec.policy.wall_time_seconds
            stage = "worker_launch"
            session = self.session_factory(staging, spec)
            try:

                def remaining() -> float:
                    value = deadline - time.monotonic()
                    if value <= 0:
                        raise TimeoutError("Windows plugin worker exceeded its wall-clock budget")
                    return value

                def receive_execution_result() -> WorkerMessage:
                    cancellation_reason: str | None = None
                    cancellation_deadline: float | None = None
                    while True:
                        now = time.monotonic()
                        if cancellation_reason is None:
                            if cancellation_event is not None and cancellation_event.is_set():
                                cancellation_reason = "requested"
                            elif now >= deadline:
                                cancellation_reason = "wall_clock"
                            if cancellation_reason is not None:
                                session.send(WorkerCancelRequest(request_id=str(execute_id)))
                                cancellation_deadline = now + _CANCEL_GRACE_SECONDS

                        if cancellation_reason is None:
                            timeout = min(0.1, max(0.001, deadline - now))
                        else:
                            assert cancellation_deadline is not None
                            timeout = cancellation_deadline - time.monotonic()
                            if timeout <= 0:
                                if cancellation_reason == "requested":
                                    raise WindowsWorkerExecutionCancelled(
                                        "Windows worker did not acknowledge host cancellation"
                                    )
                                raise TimeoutError(
                                    "Windows worker exceeded its wall-clock budget and did not acknowledge cancellation"
                                )
                        try:
                            message = session.receive(timeout)
                        except TimeoutError:
                            continue

                        if cancellation_reason is None:
                            if cancellation_event is not None and cancellation_event.is_set():
                                raise WindowsWorkerExecutionCancelled(
                                    "Windows worker result raced with host cancellation and was discarded"
                                )
                            if time.monotonic() >= deadline:
                                raise TimeoutError(
                                    "Windows worker result arrived after the wall-clock deadline and was discarded"
                                )

                        if isinstance(message, WorkerCancelled):
                            if message.request_id != str(execute_id):
                                raise WindowsWorkerProtocolError(
                                    "Windows cancellation acknowledgement request ID did not match"
                                )
                            if cancellation_reason == "requested":
                                raise WindowsWorkerExecutionCancelled(
                                    "Windows worker acknowledged host cancellation"
                                )
                            if cancellation_reason == "wall_clock":
                                raise TimeoutError(
                                    "Windows worker acknowledged deadline cancellation"
                                )
                            raise WindowsWorkerProtocolError(
                                "Windows worker cancelled without a host cancellation request"
                            )
                        if cancellation_reason is not None:
                            if cancellation_reason == "requested":
                                raise WindowsWorkerExecutionCancelled(
                                    "Windows worker returned a result after cancellation; result discarded"
                                )
                            raise TimeoutError(
                                "Windows worker returned a result after its deadline; result discarded"
                            )
                        return message

                stage = "protocol_handshake"
                hello = session.receive(remaining())
                if not isinstance(hello, WorkerHello):
                    raise WindowsWorkerProtocolError("Windows worker did not send a hello frame")
                provenance = _persist_provenance(
                    provenance_path,
                    provenance,
                    worker_protocol_version=hello.protocol_version,
                    worker_version=hello.worker_version,
                    plugin_api_version=hello.plugin_api_version,
                )

                stage = "plugin_description"
                session.send(
                    WorkerDescribeRequest(
                        request_id=str(describe_id),
                        plugin_id=spec.plugin_id,
                        granted_permissions=spec.granted_permissions,
                        limits=limits,
                    )
                )
                description = session.receive(remaining())
                if isinstance(description, WorkerFailure):
                    if description.request_id != str(describe_id):
                        raise WindowsWorkerProtocolError(
                            "Windows plugin-description failure request ID did not match"
                        )
                    raise WindowsWorkerExecutionError(
                        f"Windows worker rejected plugin description ({description.code})"
                    )
                if not isinstance(description, WorkerDescribeResponse):
                    raise WindowsWorkerProtocolError(
                        "Windows worker returned an unexpected plugin-description frame"
                    )
                if (
                    description.request_id != str(describe_id)
                    or description.metadata.plugin_id != spec.plugin_id
                    or description.metadata.api_version != hello.plugin_api_version
                ):
                    raise WindowsWorkerProtocolError(
                        "Windows worker plugin-description identifiers or API version did not match"
                    )
                if set(description.metadata.required_permissions) != set(spec.granted_permissions):
                    raise WindowsWorkerExecutionError(
                        "Windows worker permissions did not match the host grants"
                    )
                if spec.test_id not in {item.test_id for item in description.tests}:
                    raise WindowsWorkerExecutionError(
                        "Selected test was not registered by the Windows plugin"
                    )
                provenance = _persist_provenance(
                    provenance_path,
                    provenance,
                    plugin_name=description.metadata.name,
                    plugin_version=description.metadata.version,
                    plugin_publisher=description.metadata.publisher,
                )

                stage = "plugin_execution"
                session.send(
                    WorkerExecuteRequest(
                        request_id=str(execute_id),
                        plugin_id=spec.plugin_id,
                        test_id=spec.test_id,
                        project_name=spec.project_name,
                        staged_inputs=input_references,
                        limits=limits,
                    )
                )
                response = receive_execution_result()
                if isinstance(response, WorkerFailure):
                    if response.request_id != str(execute_id):
                        raise WindowsWorkerProtocolError(
                            "Windows execution failure request ID did not match"
                        )
                    raise WindowsWorkerExecutionError(
                        f"Windows plugin test failed ({response.code})"
                    )
                if not isinstance(response, WorkerExecuteResponse):
                    raise WindowsWorkerProtocolError(
                        "Windows worker returned an unexpected execution-result frame"
                    )
                result = response
                if (
                    result.request_id != str(execute_id)
                    or result.plugin_id != spec.plugin_id
                    or result.test_id != spec.test_id
                ):
                    raise WindowsWorkerProtocolError(
                        "Windows worker result identifiers did not match the execution request"
                    )
                if not result.sample_accounting.is_reconciled():
                    raise WindowsWorkerProtocolError(
                        "Windows worker result sample accounting does not reconcile"
                    )
                provenance = _persist_provenance(
                    provenance_path,
                    provenance,
                    result_status=result.status.value,
                    result_sha256=_result_digest(result),
                    declared_artifacts=tuple(result.artifacts),
                )
                if result.artifacts:
                    raise WindowsWorkerExecutionError(
                        "Windows worker artifacts are unsupported until a hard output quota and artifact broker exist"
                    )

                stage = "worker_shutdown"
                session.send(WorkerShutdownRequest())
                shutdown = session.receive(min(5.0, remaining()))
                if not isinstance(shutdown, WorkerShutdownResponse):
                    raise WindowsWorkerProtocolError("Windows worker did not acknowledge shutdown")
                process_exit_code = session.wait(min(5.0, remaining()))
                exit_code = (
                    process_exit_code if 0 <= process_exit_code <= 255 else None
                )
                if process_exit_code != 0:
                    raise WindowsWorkerExecutionError(
                        f"Windows worker exited with status {process_exit_code}"
                    )
            finally:
                session.close()

            stage = "staging_cleanup"
            staging.close()
            provenance = _persist_provenance(
                provenance_path,
                provenance,
                finished_at=datetime.now(UTC),
                status="succeeded",
                failure_stage=None,
                failure_type=None,
                exit_code=0,
            )
            return description, result

        except BaseException as exc:
            try:
                staging.close()
            except BaseException as cleanup_error:
                exc.add_note(
                    f"Windows staging cleanup also failed ({type(cleanup_error).__name__})."
                )
            if isinstance(exc, WindowsWorkerExecutionCancelled):
                final_status = "cancelled"
            elif isinstance(exc, TimeoutError):
                final_status = "timed_out"
            else:
                final_status = "failed"
            exception_exit = getattr(exc, "exit_code", None)
            if exit_code is None and isinstance(exception_exit, int) and 0 <= exception_exit <= 255:
                exit_code = exception_exit
            try:
                provenance = _persist_provenance(
                    provenance_path,
                    provenance,
                    finished_at=datetime.now(UTC),
                    status=final_status,
                    failure_stage=stage,
                    failure_type=type(exc).__name__,
                    exit_code=exit_code,
                )
            except BaseException as provenance_error:
                exc.add_note(
                    "Windows worker provenance could not be finalized "
                    f"({type(provenance_error).__name__}); the last durable record is retained."
                )
            else:
                exc.add_note(f"Windows worker execution provenance: {provenance_path}")
            if isinstance(exc, IsolationBackendUnavailable):
                raise
            if isinstance(exc, (TimeoutError, WindowsWorkerExecutionCancelled)):
                raise
            raise WindowsWorkerExecutionError(
                f"Windows worker execution failed at {stage} ({type(exc).__name__})"
            ) from exc
