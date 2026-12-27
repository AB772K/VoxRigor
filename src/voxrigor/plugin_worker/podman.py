"""Rootless Podman backend for Linux plugin-worker isolation.

The backend is intentionally Linux-only. It requires a digest-pinned worker
image and a rootless Podman installation with cgroups v2 and seccomp. It
creates a private user/PID/IPC/network namespace, runs as an unmapped
non-root container UID, and checks the created container configuration plus
kernel-visible process limits before it reports readiness.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import platform
import queue
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import BinaryIO
from uuid import uuid4

from voxrigor import __version__
from voxrigor.plugin_worker.isolation import (
    REQUIRED_ISOLATION_CONTROLS,
    IsolationBackendUnavailable,
    IsolationPolicy,
    IsolationReadiness,
    verify_isolation_backend,
)
from voxrigor.plugin_worker.protocol import (
    MAX_WORKER_FRAME_BYTES,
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
    WorkerProtocolError,
    WorkerResourceLimits,
    WorkerShutdownRequest,
    WorkerShutdownResponse,
    decode_worker_frame,
    write_worker_message,
)
from voxrigor.plugin_worker.provenance import (
    WorkerExecutionProvenance,
    seal_worker_execution_provenance,
    write_worker_execution_provenance,
)
from voxrigor.plugins import PluginPermission

_PINNED_IMAGE_RE = re.compile(r"^(?:[^\s@]+@sha256:[0-9a-f]{64}|sha256:[0-9a-f]{64})$")
_CONTAINER_UID = 10001
_CONTAINER_GID = 10001
_CPU_RATE = 1.0
_STDERR_CAPTURE_BYTES = 16_384
_CANCEL_GRACE_SECONDS = 2.0


class PodmanBackendError(IsolationBackendUnavailable):
    """Raised when rootless Podman cannot establish the required boundary."""


@dataclass(frozen=True)
class HostStagedInput:
    """Host-side path and metadata for a file to be copied into the worker."""

    reference: StagedInputReference
    source_path: Path


@dataclass(frozen=True)
class WorkerExecutionSpec:
    """One plugin/test request and the explicitly approved local input files."""

    plugin_id: str
    test_id: str
    project_name: str
    granted_permissions: tuple[PluginPermission, ...] = ()
    staged_inputs: tuple[HostStagedInput, ...] = ()
    policy: IsolationPolicy = field(default_factory=IsolationPolicy)
    artifact_directory: Path | None = None


@dataclass(frozen=True)
class ValidatedWorkerArtifact:
    """One host-copied artifact whose path, size and digest have been revalidated."""

    reference: WorkerArtifactReference
    path: Path


@dataclass(frozen=True)
class _StagedArtifactExport:
    """Verified artifact files that are not visible at the final host destination yet."""

    stage_root: Path
    final_root: Path
    artifacts: tuple[ValidatedWorkerArtifact, ...]


@dataclass(frozen=True)
class _WorkerContainerState:
    """Small, validated subset of Podman's inspect state used for failure diagnosis."""

    status: str
    running: bool
    oom_killed: bool
    exit_code: int | None
    error: str


class WorkerExecutionError(RuntimeError):
    """Raised when a worker fails protocol validation or execution."""


class WorkerExecutionOOMError(WorkerExecutionError):
    """Raised when the OS reports that the isolated worker was killed by its memory limit."""

    def __init__(self, message: str, *, exit_code: int | None = None) -> None:
        super().__init__(message)
        self.exit_code = exit_code


class WorkerExecutionCrashedError(WorkerExecutionError):
    """Raised when the isolated worker exits unexpectedly with a non-zero status."""

    def __init__(self, message: str, *, exit_code: int) -> None:
        super().__init__(message)
        self.exit_code = exit_code


class WorkerRuntimeLostError(WorkerExecutionError):
    """Raised when the worker container or the Podman runtime disappears mid-execution."""


class WorkerCleanupError(WorkerExecutionError):
    """Raised when the host cannot confirm removal of an isolated worker and its resources."""


class WorkerExecutionCancelled(WorkerExecutionError):
    """Raised when an operator cancels a worker execution."""


class _WorkerSession:
    """Bounded stdio transport attached to one named Podman container."""

    def __init__(
        self,
        backend: RootlessPodmanBackend,
        container_name: str,
        spec: WorkerExecutionSpec,
        staged_directory: tempfile.TemporaryDirectory[str],
        staged_mounts: tuple[tuple[StagedInputReference, Path], ...],
    ) -> None:
        self.backend = backend
        self.container_name = container_name
        self.spec = spec
        self.staged_directory = staged_directory
        self.staged_mounts = staged_mounts
        self.process: subprocess.Popen[bytes] | None = None
        # Only one not-yet-consumed frame may be retained on the host. A
        # compromised worker that floods stdout is back-pressured by this
        # queue instead of growing host memory without bound.
        self._messages: queue.Queue[WorkerMessage | BaseException | None] = queue.Queue(maxsize=1)
        self.container_id: str | None = None
        self._stderr = bytearray()
        self._stderr_lock = threading.Lock()
        self._reader_threads: list[threading.Thread] = []
        self._closed = False

    def start(self) -> None:
        """Create, inspect and start the worker container, attaching only stdio."""

        if self.process is not None:
            raise WorkerExecutionError("Worker session has already been started")
        container_id: str | None = None
        try:
            command = self.backend._container_command(
                action="create",
                name=self.container_name,
                policy=self.spec.policy,
                image=self.backend.worker_image,
                mounts=self.staged_mounts,
                entrypoint="python",
                worker_command=("-m", "voxrigor.plugin_worker.worker_main"),
                interactive=True,
                output_writable=PluginPermission.FILESYSTEM_WRITE in self.spec.granted_permissions,
            )
            raw_id = self.backend._run_checked(
                command,
                timeout=30,
                operation="create isolated plugin worker",
            )
            container_id = raw_id.strip()
            if not container_id:
                raise WorkerExecutionError("Podman returned no container ID")
            self.container_id = container_id
            expected_binds = tuple(
                (str(path), f"/inputs/{reference.input_id}")
                for reference, path in self.staged_mounts
            )
            self.backend._verify_container(
                container_id,
                self.spec.policy,
                expected_binds=expected_binds,
                output_writable=PluginPermission.FILESYSTEM_WRITE in self.spec.granted_permissions,
            )
            attach = subprocess.Popen(
                [self.backend.binary, "start", "--attach", "--interactive", container_id],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                bufsize=0,
                start_new_session=True,
            )
            self.process = attach
            self._start_reader_threads()
        except BaseException:
            try:
                self.backend._remove_container(container_id or self.container_name)
            finally:
                self.container_id = None
                self.staged_directory.cleanup()
            raise

    def _start_reader_threads(self) -> None:
        process = self.process
        if process is None or process.stdout is None or process.stderr is None:
            raise WorkerExecutionError("Podman worker pipes were not created")
        stdout_thread = threading.Thread(
            target=self._read_protocol,
            args=(process.stdout,),
            name="voxrigor-worker-stdout",
            daemon=True,
        )
        stderr_thread = threading.Thread(
            target=self._read_stderr,
            args=(process.stderr,),
            name="voxrigor-worker-stderr",
            daemon=True,
        )
        stdout_thread.start()
        stderr_thread.start()
        self._reader_threads.extend((stdout_thread, stderr_thread))

    def _enqueue_message(self, message: WorkerMessage | BaseException | None) -> bool:
        """Queue one frame with backpressure; never buffer an unbounded worker stream."""

        while not self._closed:
            try:
                self._messages.put(message, timeout=0.1)
                return True
            except queue.Full:
                continue
        return False

    def _read_protocol(self, stream: BinaryIO) -> None:
        while True:
            try:
                frame = stream.readline(MAX_WORKER_FRAME_BYTES + 2)
                if not frame:
                    self._enqueue_message(None)
                    return
                message = decode_worker_frame(frame)
                if not self._enqueue_message(message):
                    return
            except BaseException as exc:
                self._enqueue_message(exc)
                return

    def _read_stderr(self, stream: BinaryIO) -> None:
        while True:
            block = stream.read(4096)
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
        process = self.process
        if process is None:
            raise WorkerExecutionError("Worker process is not running")
        if process.stdin is None:
            raise WorkerExecutionError("Worker process stdin was not created")
        process_exit_code = process.poll()
        if process_exit_code is not None:
            raise self._failure_after_unexpected_exit(
                "Worker process is not running",
                process_exit_code=process_exit_code,
            )
        try:
            write_worker_message(process.stdin, message)
        except (BrokenPipeError, OSError, WorkerProtocolError) as exc:
            raise WorkerExecutionError("Could not send a valid worker protocol frame") from exc

    def receive(self, timeout: float) -> WorkerMessage:
        if timeout <= 0:
            raise TimeoutError("Plugin worker exceeded its wall-clock budget")
        try:
            item = self._messages.get(timeout=timeout)
        except queue.Empty as exc:
            raise TimeoutError("Plugin worker exceeded its wall-clock budget") from exc
        if item is None:
            raise self._failure_after_unexpected_exit(
                "Plugin worker closed its protocol stream unexpectedly"
            )
        if isinstance(item, BaseException):
            raise WorkerExecutionError(
                f"Plugin worker emitted an invalid protocol frame ({type(item).__name__})"
            ) from item
        return item

    def wait(self, timeout: float) -> int:
        process = self.process
        if process is None:
            raise WorkerExecutionError("Worker process was not started")
        try:
            return process.wait(timeout=timeout)
        except subprocess.TimeoutExpired as exc:
            raise TimeoutError("Plugin worker did not exit after shutdown acknowledgement") from exc

    def _failure_after_unexpected_exit(
        self,
        message: str,
        *,
        process_exit_code: int | None = None,
    ) -> WorkerExecutionError:
        """Use Podman state to classify OOM, process crash and runtime loss."""

        if self.container_id is None:
            if process_exit_code is not None and process_exit_code != 0:
                return WorkerExecutionCrashedError(
                    f"{message} (worker exit code {process_exit_code})",
                    exit_code=process_exit_code,
                )
            return WorkerExecutionError(message)

        try:
            state = self.backend._inspect_worker_state(self.container_id)
        except WorkerRuntimeLostError as exc:
            return exc

        if state.oom_killed:
            return WorkerExecutionOOMError(
                "The isolated worker was killed by its container memory limit.",
                exit_code=state.exit_code,
            )

        exit_code = state.exit_code
        if exit_code is None:
            exit_code = process_exit_code
        if exit_code is not None and exit_code != 0:
            detail = f": {state.error}" if state.error else ""
            return WorkerExecutionCrashedError(
                f"{message} (worker exit code {exit_code}){detail}",
                exit_code=exit_code,
            )

        if state.running and process_exit_code is not None:
            return WorkerRuntimeLostError(
                "The Podman attach process exited while the isolated worker container remained running."
            )
        return WorkerExecutionError(message)

    def _kill_container(self) -> None:
        if self.container_id is None:
            return
        # A worker may already have exited, so a failed "kill" is not itself
        # fatal. The forced removal below is the authoritative cleanup gate.
        with contextlib.suppress(OSError, subprocess.TimeoutExpired):
            subprocess.run(
                [self.backend.binary, "kill", "--signal", "KILL", self.container_id],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
                timeout=8,
            )
        self.backend._remove_container(self.container_id)
        self.container_id = None

    def close(self) -> None:
        if self._closed:
            return
        process = self.process
        cleanup_errors: list[BaseException] = []
        try:
            self._kill_container()
        except BaseException as exc:
            cleanup_errors.append(exc)

        if process is not None:
            try:
                if process.poll() is None:
                    try:
                        process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        try:
                            process.kill()
                            process.wait(timeout=5)
                        except BaseException as exc:
                            cleanup_errors.append(exc)
            except BaseException as exc:
                cleanup_errors.append(exc)

            for stream in (process.stdin, process.stdout, process.stderr):
                if stream is not None:
                    try:
                        stream.close()
                    except OSError:
                        pass
                    except BaseException as exc:
                        cleanup_errors.append(exc)

        for thread in self._reader_threads:
            try:
                thread.join(timeout=1)
                if thread.is_alive():
                    cleanup_errors.append(
                        TimeoutError("A worker output-reader thread did not stop during cleanup")
                    )
            except BaseException as exc:
                cleanup_errors.append(exc)

        try:
            self.staged_directory.cleanup()
        except BaseException as exc:
            cleanup_errors.append(exc)

        if cleanup_errors:
            cleanup_failure = WorkerCleanupError(
                "Could not confirm removal or full cleanup of the isolated worker session"
            )
            for error in cleanup_errors[1:]:
                cleanup_failure.add_note(f"Additional cleanup failure: {type(error).__name__}")
            # Keep the session retryable. A later close() can retry transient
            # runtime removal, process termination, reader shutdown or staging cleanup.
            self._closed = False
            raise cleanup_failure from cleanup_errors[0]

        self._closed = True

    def __enter__(self) -> _WorkerSession:
        self.start()
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        try:
            self.close()
        except WorkerCleanupError as cleanup_error:
            if isinstance(exc, BaseException):
                cleanup_error.add_note(
                    f"The worker operation was already failing with {type(exc).__name__}: {exc}"
                )
            raise


class RootlessPodmanBackend:
    """Linux rootless Podman backend with live preflight and bounded worker launch."""

    backend_id = "podman-rootless-oci"

    def __init__(self, worker_image: str, binary: str = "podman") -> None:
        if not _PINNED_IMAGE_RE.fullmatch(worker_image):
            raise ValueError(
                "worker_image must be an immutable @sha256 reference or local sha256 image ID"
            )
        if Path(binary).name != binary:
            raise ValueError("binary must be an executable name resolved through PATH")
        self.worker_image = worker_image
        self.binary = binary

    def _run_checked(
        self,
        command: list[str],
        *,
        timeout: int,
        operation: str,
    ) -> str:
        try:
            completed = subprocess.run(
                command,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                check=False,
                timeout=timeout,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise PodmanBackendError(
                f"Podman could not {operation} ({type(exc).__name__})"
            ) from exc
        if completed.returncode != 0:
            detail = completed.stderr.strip().replace("\n", " ")[:400]
            raise PodmanBackendError(
                f"Podman could not {operation} (exit {completed.returncode}): {detail}"
            )
        return completed.stdout

    def _inspect_worker_state(self, container_id: str) -> _WorkerContainerState:
        """Read the terminal worker state without treating runtime loss as a normal crash."""

        try:
            completed = subprocess.run(
                [self.binary, "inspect", container_id],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                check=False,
                timeout=10,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise WorkerRuntimeLostError(
                f"Podman became unavailable while diagnosing worker {container_id} "
                f"({type(exc).__name__})."
            ) from exc

        if completed.returncode != 0:
            detail = completed.stderr.strip().replace("\n", " ")[:300]
            raise WorkerRuntimeLostError(
                "The isolated worker container disappeared or Podman could not inspect it"
                + (f": {detail}" if detail else ".")
            )

        document = self._json_document(completed.stdout, operation="worker termination state")
        raw_state = document.get("State")
        if not isinstance(raw_state, dict):
            raise WorkerExecutionError("Podman worker inspect omitted its State object")

        status_value = raw_state.get("Status")
        exit_value = raw_state.get("ExitCode")
        error_value = raw_state.get("Error")
        return _WorkerContainerState(
            status=status_value.lower() if isinstance(status_value, str) else "unknown",
            running=raw_state.get("Running") is True,
            oom_killed=raw_state.get("OOMKilled") is True,
            exit_code=(
                exit_value
                if isinstance(exit_value, int) and not isinstance(exit_value, bool)
                else None
            ),
            error=(
                error_value.strip().replace("\n", " ")[:200] if isinstance(error_value, str) else ""
            ),
        )

    @staticmethod
    def _json_document(raw: str, *, operation: str) -> dict[str, object]:
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise PodmanBackendError(f"Podman returned invalid JSON during {operation}") from exc
        if isinstance(parsed, list) and parsed:
            parsed = parsed[0]
        if not isinstance(parsed, dict):
            raise PodmanBackendError(f"Podman returned an unexpected JSON shape during {operation}")
        return parsed

    @staticmethod
    def _nested(document: dict[str, object], *keys: str) -> object:
        value: object = document
        for key in keys:
            if not isinstance(value, dict):
                return None
            value = value.get(key)
        return value

    def _runtime_preflight(self) -> dict[str, object]:
        if not sys.platform.startswith("linux") or os.name != "posix":
            raise PodmanBackendError("Rootless Podman isolation is supported only on native Linux")
        get_effective_uid = getattr(os, "geteuid", None)
        if not callable(get_effective_uid) or get_effective_uid() == 0:
            raise PodmanBackendError("Podman must run as a non-root host user in rootless mode")
        if shutil.which(self.binary) is None:
            raise PodmanBackendError("Podman executable was not found on PATH")
        info_raw = self._run_checked(
            [self.binary, "info", "--format", "json"],
            timeout=15,
            operation="inspect runtime security capabilities",
        )
        info = self._json_document(info_raw, operation="runtime info")
        if self._nested(info, "host", "security", "rootless") is not True:
            raise PodmanBackendError("Podman runtime is not rootless")
        if self._nested(info, "host", "security", "seccompEnabled") is not True:
            raise PodmanBackendError("Podman runtime does not report seccomp enabled")
        if self._nested(info, "host", "cgroupVersion") != "v2":
            raise PodmanBackendError("Rootless plugin workers require cgroups v2")
        self._run_checked(
            [self.binary, "image", "exists", self.worker_image],
            timeout=15,
            operation="locate the digest-pinned worker image",
        )
        return info

    def _container_command(
        self,
        *,
        action: str,
        name: str,
        policy: IsolationPolicy,
        image: str,
        mounts: tuple[tuple[StagedInputReference, Path], ...],
        entrypoint: str,
        worker_command: tuple[str, ...],
        interactive: bool,
        output_writable: bool = False,
    ) -> list[str]:
        if policy.output_bytes < 4096:
            raise PodmanBackendError(
                "Rootless Podman requires at least 4096 bytes of bounded output tmpfs"
            )
        if policy.network_enabled or policy.microphone_enabled or policy.host_filesystem_enabled:
            raise PodmanBackendError(
                "Initial rootless worker backend denies network, microphone and host filesystem"
            )
        uid = str(_CONTAINER_UID)
        gid = str(_CONTAINER_GID)
        temporary_size = max(16 * 1024 * 1024, min(policy.memory_bytes // 4, 64 * 1024 * 1024))
        output_mode = (
            "rw,noexec,nosuid,nodev,size={size},mode=1777"
            if output_writable
            else "ro,noexec,nosuid,nodev,size={size},mode=0555"
        )
        output_mount = "/output:" + output_mode.format(size=policy.output_bytes)
        # Podman accepts the tmpfs mode flag but rejects Docker-style uid/gid
        # mount options. A sticky world-writable /tmp is safe within this
        # private PID/network/user namespace and remains size-bounded.
        temporary_mount = f"/tmp:rw,noexec,nosuid,nodev,size={temporary_size},mode=1777"
        command = [
            self.binary,
            action,
            "--name",
            name,
            "--pull=never",
            "--network=none",
            "--pid=private",
            "--ipc=private",
            "--userns=auto",
            "--user",
            f"{uid}:{gid}",
            "--read-only",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges",
            "--pids-limit",
            str(policy.process_count),
            "--memory",
            str(policy.memory_bytes),
            # Podman defines --memory-swap as memory plus swap and requires
            # it to exceed --memory. Permit only one byte beyond the RAM cap.
            "--memory-swap",
            str(policy.memory_bytes + 1),
            "--log-driver=none",
            "--cpus",
            str(_CPU_RATE),
            "--ulimit",
            f"cpu={policy.cpu_time_seconds}:{policy.cpu_time_seconds}",
            "--ulimit",
            f"nofile={policy.open_file_count}:{policy.open_file_count}",
            "--tmpfs",
            temporary_mount,
            "--tmpfs",
            output_mount,
            "--unsetenv-all",
            "--env",
            "HOME=/tmp/worker-home",
            "--env",
            "PATH=/usr/local/bin:/usr/bin:/bin",
            "--env",
            "PYTHONPATH=/opt/voxrigor-site-packages",
            "--env",
            "PYTHONNOUSERSITE=1",
            "--env",
            "PYTHONDONTWRITEBYTECODE=1",
            "--no-hosts",
            "--init",
        ]
        if interactive:
            command.append("--interactive")
        for reference, staged_path in mounts:
            command.extend(
                [
                    "--volume",
                    f"{staged_path}:/inputs/{reference.input_id}:ro,Z",
                ]
            )
        command.extend(
            [
                "--entrypoint",
                entrypoint,
                image,
                *worker_command,
            ]
        )
        return command

    @staticmethod
    def _verify_container_document(
        document: dict[str, object],
        policy: IsolationPolicy,
        *,
        expected_binds: tuple[tuple[str, str], ...],
        output_writable: bool = False,
    ) -> None:
        host = document.get("HostConfig")
        config = document.get("Config")
        if not isinstance(host, dict) or not isinstance(config, dict):
            raise PodmanBackendError("Container inspect document omitted HostConfig or Config")

        checks: dict[str, tuple[object, object]] = {
            "read-only root": (host.get("ReadonlyRootfs"), True),
            "network isolation": (host.get("NetworkMode"), "none"),
            "PID namespace": (host.get("PidMode") or "private", "private"),
            "IPC namespace": (host.get("IpcMode") or "private", "private"),
            "memory limit": (host.get("Memory"), policy.memory_bytes),
            "memory plus swap limit": (host.get("MemorySwap"), policy.memory_bytes + 1),
            "process-count limit": (host.get("PidsLimit"), policy.process_count),
            "CPU quota": (host.get("NanoCpus"), 1_000_000_000),
            "container identity": (config.get("User"), f"{_CONTAINER_UID}:{_CONTAINER_GID}"),
        }
        for label, (actual, expected) in checks.items():
            if actual != expected:
                raise PodmanBackendError(f"Podman did not apply the required {label}")
        user_namespace = host.get("UsernsMode")
        # Podman's rootless outer user namespace is created outside libpod and
        # may be reported as an empty mode. Accept that representation only
        # because the in-container uid_map/gid_map probe below must prove the
        # host caller's UID/GID are absent. Explicit host/shared modes fail.
        if not isinstance(user_namespace, str) or (
            user_namespace not in ("", "private") and not user_namespace.startswith("auto")
        ):
            raise PodmanBackendError(
                f"Podman reported an unsupported user namespace mode: {user_namespace!r}"
            )
        id_mappings = host.get("IDMappings")
        if not isinstance(id_mappings, dict):
            raise PodmanBackendError("Podman did not report effective UID/GID mappings")
        for label, key in (("UID", "UidMap"), ("GID", "GidMap")):
            entries = id_mappings.get(key)
            if not isinstance(entries, list) or not entries:
                raise PodmanBackendError(f"Podman did not report effective {label} mappings")
            for entry in entries:
                if not isinstance(entry, str):
                    raise PodmanBackendError(f"Podman returned an invalid {label} mapping")
                fields = entry.split(":")
                if len(fields) != 3:
                    raise PodmanBackendError(f"Podman returned an invalid {label} mapping")
                try:
                    container_start, parent_start, length = map(int, fields)
                except ValueError as exc:
                    raise PodmanBackendError(
                        f"Podman returned a non-numeric {label} mapping"
                    ) from exc
                if container_start < 0 or parent_start < 0 or length <= 0:
                    raise PodmanBackendError(f"Podman returned an invalid {label} mapping")
                # In the rootless parent namespace, podman unshare runs as UID/GID 0.
                # auto/nomap must not map that identity into the worker, even when
                # libpod displays UsernsMode as empty for rootless containers.
                if parent_start == 0:
                    raise PodmanBackendError(
                        f"Podman mapped the rootless parent {label} into the worker"
                    )

        # Podman's inspect capability arrays are configuration summaries, not
        # proof of the capabilities available to a live worker process. The
        # preflight below checks CapInh/Prm/Eff/Bnd/Amb from /proc/self/status
        # inside the constrained container before any plugin code is launched.
        added_capabilities = host.get("CapAdd")
        if not isinstance(added_capabilities, list) or added_capabilities:
            raise PodmanBackendError("Podman unexpectedly added Linux capabilities")
        security_options = host.get("SecurityOpt")
        if not isinstance(security_options, list) or not any(
            "no-new-privileges" in str(value).lower() for value in security_options
        ):
            raise PodmanBackendError("Podman did not enable no-new-privileges")
        if any(str(value).strip().lower() == "seccomp=unconfined" for value in security_options):
            raise PodmanBackendError("Podman explicitly disabled the seccomp profile")

        log_config = host.get("LogConfig")
        if not isinstance(log_config, dict) or log_config.get("Type") != "none":
            raise PodmanBackendError("Podman did not disable persistent container logging")

        devices = host.get("Devices")
        if devices not in (None, []):
            raise PodmanBackendError("Podman unexpectedly passed host devices into the worker")

        environment = config.get("Env")
        allowed_environment = {
            "HOME=/tmp/worker-home",
            "PATH=/usr/local/bin:/usr/bin:/bin",
            "PYTHONPATH=/opt/voxrigor-site-packages",
            "PYTHONNOUSERSITE=1",
            "PYTHONDONTWRITEBYTECODE=1",
            "container=podman",
        }
        if (
            not isinstance(environment, list)
            or not set(environment).issubset(allowed_environment)
            or not allowed_environment - {"container=podman"} <= set(environment)
        ):
            raise PodmanBackendError(
                "Worker environment is not limited to the explicit safe allow-list"
            )

        # Podman's HostConfig.Ulimits is a Docker-compatible inspect summary.
        # The live preflight process verifies both RLIMITs with getrlimit below,
        # which is the effective kernel limit seen by a worker process.

        tmpfs = host.get("Tmpfs")
        if not isinstance(tmpfs, dict):
            raise PodmanBackendError("Podman did not configure bounded tmpfs mounts")
        output_settings = set(str(tmpfs.get("/output", "")).lower().split(","))
        required_output_settings = {
            "rw" if output_writable else "ro",
            "noexec",
            "nosuid",
            "nodev",
            f"size={policy.output_bytes}",
            "mode=1777" if output_writable else "mode=0555",
        }
        if not required_output_settings.issubset(output_settings):
            raise PodmanBackendError(
                "Podman did not apply the bounded read-only output mount policy"
            )
        temporary_size = max(16 * 1024 * 1024, min(policy.memory_bytes // 4, 64 * 1024 * 1024))
        temporary_settings = set(str(tmpfs.get("/tmp", "")).lower().split(","))
        required_temporary_settings = {
            "rw",
            "noexec",
            "nosuid",
            "nodev",
            f"size={temporary_size}",
            "mode=1777",
        }
        if not required_temporary_settings.issubset(temporary_settings):
            raise PodmanBackendError(
                "Podman did not apply the bounded writable temporary-directory policy"
            )

        binds = host.get("Binds") or []
        if not isinstance(binds, list):
            raise PodmanBackendError("Podman returned an invalid bind-mount list")
        actual_binds: set[tuple[str, str]] = set()
        for bind in binds:
            parts = str(bind).split(":")
            if len(parts) < 3:
                raise PodmanBackendError("Podman returned an invalid bind-mount declaration")
            options = {part.lower() for part in ",".join(parts[2:]).split(",")}
            if "ro" not in options or "rw" in options:
                raise PodmanBackendError("Every staged-input bind mount must be read-only")
            actual_binds.add((parts[0], parts[1]))
        if actual_binds != set(expected_binds):
            raise PodmanBackendError("Worker bind mounts differ from the explicitly staged inputs")

        mounts = document.get("Mounts") or []
        if not isinstance(mounts, list):
            raise PodmanBackendError("Podman returned an invalid effective-mount list")
        allowed_host_config_mounts = {
            "/etc/hosts",
            "/etc/hostname",
            "/etc/resolv.conf",
        }
        expected_bind_destinations = {destination for _, destination in expected_binds}
        for mount in mounts:
            if not isinstance(mount, dict):
                raise PodmanBackendError("Podman returned an invalid effective-mount entry")
            mount_type = str(mount.get("Type", "")).lower()
            destination = str(mount.get("Destination", ""))
            if mount_type == "volume":
                raise PodmanBackendError(
                    "Anonymous or named volumes are not permitted for plugin workers"
                )
            if mount_type == "bind":
                if destination in expected_bind_destinations:
                    if mount.get("RW") is not False:
                        raise PodmanBackendError("Staged inputs must be mounted read-only")
                elif destination not in allowed_host_config_mounts:
                    raise PodmanBackendError(
                        "Podman added an unapproved host bind mount to the plugin worker"
                    )

        if host.get("VolumesFrom") not in (None, []):
            raise PodmanBackendError("Worker must not inherit mounts from another container")

    def _verify_container(
        self,
        container_id: str,
        policy: IsolationPolicy,
        *,
        expected_binds: tuple[tuple[str, str], ...],
        output_writable: bool = False,
    ) -> None:
        """Inspect the actual container configuration before it can execute."""

        inspect_raw = self._run_checked(
            [self.binary, "inspect", container_id],
            timeout=15,
            operation="inspect isolated worker container",
        )
        document = self._json_document(inspect_raw, operation="worker container inspect")
        self._verify_container_document(
            document,
            policy,
            expected_binds=expected_binds,
            output_writable=output_writable,
        )

    def _create_and_inspect(
        self,
        policy: IsolationPolicy,
        *,
        command: list[str],
        expected_binds: tuple[tuple[str, str], ...] = (),
        output_writable: bool = False,
    ) -> str:
        raw_id = self._run_checked(
            command, timeout=30, operation="create isolation probe container"
        )
        container_id = raw_id.strip()
        if not container_id:
            raise PodmanBackendError("Podman returned an empty container ID")
        try:
            self._verify_container(
                container_id,
                policy,
                expected_binds=expected_binds,
                output_writable=output_writable,
            )
            return container_id
        except BaseException:
            self._remove_container(container_id)
            raise

    def _remove_container(self, container_id: str) -> None:
        try:
            completed = subprocess.run(
                [self.binary, "rm", "--force", "--volumes", container_id],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                check=False,
                timeout=10,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise PodmanBackendError(
                f"Could not remove isolated worker container ({type(exc).__name__})"
            ) from exc
        if completed.returncode != 0:
            detail = completed.stderr.strip().replace("\n", " ")[:400]
            lowered = detail.lower()
            if any(
                phrase in lowered
                for phrase in ("no such container", "no container with name", "not found")
            ):
                return
            raise PodmanBackendError(
                f"Could not remove isolated worker container (exit {completed.returncode}): "
                f"{detail}"
            )

    def _probe_script(self, policy: IsolationPolicy) -> str:
        """Probe kernel-visible controls from inside the configured container."""

        # /proc/*_map reports IDs relative to the parent user namespace.
        # For rootless Podman that parent is podman unshare, where the
        # invoking host identity is represented by UID/GID 0.
        parent_uid = 0
        parent_gid = 0
        return (
            "\n".join(
                (
                    "import json,os,resource",
                    "status={}",
                    "with open('/proc/self/status',encoding='utf-8') as stream:",
                    "    for line in stream:",
                    "        if ':' in line:",
                    "            key,value=line.split(':',1)",
                    "            status[key]=value.strip()",
                    "assert status.get('NoNewPrivs')=='1'",
                    "assert status.get('Seccomp')=='2'",
                    "capability_keys=('CapInh','CapPrm','CapEff','CapBnd','CapAmb')",
                    "assert all(key in status for key in capability_keys)",
                    "capabilities={key:int(status[key],16) for key in capability_keys}",
                    "assert not any(capabilities.values()), f'Worker capability sets are not empty: {capabilities}'",
                    f"assert os.getuid()=={_CONTAINER_UID}",
                    f"assert os.getuid()!={parent_uid}",
                    f"assert os.getgid()!={parent_gid}",
                    "uid_map=[tuple(map(int,line.split())) for line in open('/proc/self/uid_map',encoding='utf-8')]",
                    "gid_map=[tuple(map(int,line.split())) for line in open('/proc/self/gid_map',encoding='utf-8')]",
                    f"assert all(not parent_start <= {parent_uid} < parent_start + length for _,parent_start,length in uid_map)",
                    f"assert all(not parent_start <= {parent_gid} < parent_start + length for _,parent_start,length in gid_map)",
                    "assert set(os.listdir('/sys/class/net'))<= {'lo'}",
                    "cpu_limit=resource.getrlimit(resource.RLIMIT_CPU)",
                    f"assert cpu_limit==({policy.cpu_time_seconds},{policy.cpu_time_seconds}), 'CPU-time limit mismatch: %r' % (cpu_limit,)",
                    "nofile_limit=resource.getrlimit(resource.RLIMIT_NOFILE)",
                    f"assert nofile_limit==({policy.open_file_count},{policy.open_file_count}), 'open-file limit mismatch: %r' % (nofile_limit,)",
                    "pids=open('/sys/fs/cgroup/pids.max').read().strip()",
                    f"assert pids=={str(policy.process_count)!r}, 'pids.max mismatch: %r' % (pids,)",
                    "mem=open('/sys/fs/cgroup/memory.max').read().strip()",
                    f"assert mem=={str(policy.memory_bytes)!r}, 'memory.max mismatch: %r' % (mem,)",
                    "swap=open('/sys/fs/cgroup/memory.swap.max').read().strip()",
                    "assert swap.isdecimal() and 0 <= int(swap) <= 1, f'memory.swap.max mismatch: {swap}'",
                    "cpu=open('/sys/fs/cgroup/cpu.max').read().split()",
                    "assert len(cpu)==2 and cpu[0]!='max' and int(cpu[0])<=int(cpu[1]), f'cpu.max mismatch: {cpu}'",
                    f"probe_path='/etc/.voxrigor-read-only-probe-{uuid4().hex}'",
                    "read_only=False",
                    "try:",
                    "    with open(probe_path,'x'): pass",
                    "except OSError:",
                    "    read_only=True",
                    "assert read_only, 'worker root filesystem remained writable'",
                    "print(json.dumps({'ok':True,'uid':os.getuid(),'seccomp':status['Seccomp']}))",
                )
            )
            + "\n"
        )

    def _run_probe(self, container_id: str) -> None:
        try:
            completed = subprocess.run(
                [self.binary, "start", "--attach", container_id],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                check=False,
                timeout=30,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise PodmanBackendError(
                f"Rootless Podman security probe did not complete ({type(exc).__name__})"
            ) from exc
        if completed.returncode != 0:
            excerpt = completed.stderr.strip().replace("\n", " ")[:400]
            raise PodmanBackendError(
                f"Rootless Podman security probe failed (exit {completed.returncode}): {excerpt}"
            )
        try:
            result = json.loads(completed.stdout.strip().splitlines()[-1])
        except (json.JSONDecodeError, IndexError) as exc:
            raise PodmanBackendError(
                "Rootless Podman security probe returned invalid output"
            ) from exc
        if not isinstance(result, dict) or result.get("ok") is not True:
            raise PodmanBackendError("Rootless Podman security probe did not verify the boundary")

    def preflight(self, policy: IsolationPolicy) -> IsolationReadiness:
        """Actively verify rootless runtime, inspect a constrained container and probe it."""

        if policy.network_enabled or policy.microphone_enabled or policy.host_filesystem_enabled:
            raise PodmanBackendError(
                "Initial worker policy denies network, microphone and host filesystem"
            )
        self._runtime_preflight()
        name = f"voxrigor-preflight-{uuid4().hex[:16]}"
        command = self._container_command(
            action="create",
            name=name,
            policy=policy,
            image=self.worker_image,
            mounts=(),
            entrypoint="python",
            worker_command=("-c", self._probe_script(policy)),
            interactive=False,
        )
        container_id = self._create_and_inspect(policy, command=command)
        try:
            self._run_probe(container_id)
        finally:
            self._remove_container(container_id)
        return IsolationReadiness(
            backend_id=self.backend_id,
            runtime_version="rootless-podman-cgroups-v2-seccomp",
            verified=True,
            enforced_controls=tuple(sorted(REQUIRED_ISOLATION_CONTROLS)),
            missing_controls=(),
            detail="Runtime info, container inspect and in-container kernel probes passed.",
        )

    @staticmethod
    def _open_staged_input(path: Path) -> BinaryIO:
        """Open the original absolute input path without following any symlink."""

        no_follow = getattr(os, "O_NOFOLLOW", 0)
        close_on_exec = getattr(os, "O_CLOEXEC", 0)
        non_blocking = getattr(os, "O_NONBLOCK", 0)
        directory_flag = getattr(os, "O_DIRECTORY", 0)
        file_flags = os.O_RDONLY | close_on_exec | non_blocking | no_follow

        # On POSIX platforms with dir_fd support, walk from the filesystem root
        # using O_NOFOLLOW for every directory component. This closes the gap
        # between the earlier path validation and opening the selected file.
        if (
            no_follow
            and directory_flag
            and os.name == "posix"
            and os.open in getattr(os, "supports_dir_fd", set())
        ):
            directory_flags = os.O_RDONLY | directory_flag | close_on_exec | no_follow
            current_fd = os.open(path.anchor, directory_flags)
            try:
                for component in path.parts[1:-1]:
                    next_fd = os.open(component, directory_flags, dir_fd=current_fd)
                    os.close(current_fd)
                    current_fd = next_fd
                descriptor = os.open(path.name, file_flags, dir_fd=current_fd)
            finally:
                os.close(current_fd)
        else:
            # The isolated backend is Linux-only. This fallback keeps portable
            # unit tests usable on other hosts; actual Windows execution remains
            # disabled by backend preflight.
            descriptor = os.open(path, file_flags)

        try:
            return os.fdopen(descriptor, "rb")
        except BaseException:
            os.close(descriptor)
            raise

    @staticmethod
    def _copy_staged_inputs(
        inputs: tuple[HostStagedInput, ...],
    ) -> tuple[tempfile.TemporaryDirectory[str], tuple[tuple[StagedInputReference, Path], ...]]:
        directory = tempfile.TemporaryDirectory(prefix="voxrigor-worker-inputs-")
        root = Path(directory.name)
        os.chmod(root, 0o700)
        mounts: list[tuple[StagedInputReference, Path]] = []
        seen: set[str] = set()
        try:
            for item in inputs:
                reference = item.reference
                if reference.input_id in seen:
                    raise WorkerExecutionError("Duplicate staged input ID")
                seen.add(reference.input_id)
                source = Path(item.source_path)
                absolute = Path(os.path.abspath(source))
                for component in (absolute, *absolute.parents):
                    if component.is_symlink():
                        raise WorkerExecutionError("Symlinked staged input paths are not permitted")
                destination = root / reference.input_id
                digest = hashlib.sha256()
                copied = 0
                try:
                    source_stream = RootlessPodmanBackend._open_staged_input(absolute)
                except OSError as exc:
                    raise WorkerExecutionError(
                        "Could not safely open staged input without following links"
                    ) from exc

                with source_stream as source_handle:
                    before = os.fstat(source_handle.fileno())
                    if not stat.S_ISREG(before.st_mode):
                        raise WorkerExecutionError("Staged input must be a regular file")
                    if before.st_size != reference.size_bytes:
                        raise WorkerExecutionError(
                            "Staged input size differs from declared metadata"
                        )
                    with destination.open("xb") as target_stream:
                        while block := source_handle.read(1024 * 1024):
                            digest.update(block)
                            target_stream.write(block)
                            copied += len(block)
                    after = os.fstat(source_handle.fileno())

                before_state = (
                    before.st_dev,
                    before.st_ino,
                    before.st_size,
                    before.st_mtime_ns,
                    before.st_ctime_ns,
                )
                after_state = (
                    after.st_dev,
                    after.st_ino,
                    after.st_size,
                    after.st_mtime_ns,
                    after.st_ctime_ns,
                )
                if before_state != after_state:
                    raise WorkerExecutionError("Staged input changed while it was being copied")
                if copied != reference.size_bytes or digest.hexdigest() != reference.sha256:
                    raise WorkerExecutionError(
                        "Staged input did not match its declared hash and size"
                    )
                os.chmod(destination, 0o444)
                mounts.append((reference, destination))
            os.chmod(root, 0o555)
            return directory, tuple(mounts)
        except BaseException:
            directory.cleanup()
            raise

    @staticmethod
    def _safe_artifact_parts(relative_path: str) -> tuple[str, ...]:
        """Validate an untrusted artifact path as normalized POSIX components."""

        pure = PurePosixPath(relative_path)
        parts = tuple(relative_path.split("/"))
        if (
            not relative_path
            or len(relative_path) > 240
            or relative_path.startswith("/")
            or "\\" in relative_path
            or ":" in relative_path
            or pure.as_posix() != relative_path
            or any(part in {"", ".", ".."} for part in parts)
            or any(ord(character) < 32 for character in relative_path)
        ):
            raise WorkerExecutionError("Worker returned an unsafe artifact path")
        return parts

    @staticmethod
    def _ensure_artifact_root(path: Path) -> Path:
        """Create the caller-selected destination without following symlink components."""

        selected = Path(path)
        if not selected.is_absolute():
            raise WorkerExecutionError("Artifact destination must be an absolute host path")
        current = Path(selected.anchor)
        for part in selected.parts[1:]:
            current = current / part
            try:
                metadata = current.lstat()
            except FileNotFoundError:
                with contextlib.suppress(FileExistsError):
                    current.mkdir(mode=0o700)
                metadata = current.lstat()
            except OSError as exc:
                raise WorkerExecutionError("Could not inspect artifact destination") from exc
            if stat.S_ISLNK(metadata.st_mode) or not stat.S_ISDIR(metadata.st_mode):
                raise WorkerExecutionError(
                    "Artifact destination must not contain symlinks or non-directory components"
                )
        return selected

    def _stage_artifacts(
        self,
        container_id: str,
        spec: WorkerExecutionSpec,
        references: tuple[WorkerArtifactReference, ...],
    ) -> _StagedArtifactExport | None:
        """Copy and validate declared files while the worker's tmpfs is still mounted.

        The returned directory is private staging state. It must only be atomically
        published after the worker has acknowledged shutdown and exited cleanly.
        """

        if not references:
            return None
        if PluginPermission.FILESYSTEM_WRITE not in spec.granted_permissions:
            raise WorkerExecutionError(
                "Worker returned artifacts without the filesystem.write capability"
            )
        if spec.artifact_directory is None:
            raise WorkerExecutionError("No host artifact destination was supplied")
        if len(references) > 32:
            raise WorkerExecutionError("Worker returned too many artifacts")

        total_bytes = 0
        seen_paths: set[str] = set()
        for reference in references:
            parts = self._safe_artifact_parts(reference.relative_path)
            if reference.relative_path in seen_paths:
                raise WorkerExecutionError("Worker returned duplicate artifact paths")
            seen_paths.add(reference.relative_path)
            if reference.size_bytes > spec.policy.output_bytes - total_bytes:
                raise WorkerExecutionError("Worker artifact manifest exceeds the output byte quota")
            total_bytes += reference.size_bytes
            # Re-validate all worker-declared metadata on the trusted side.
            try:
                WorkerArtifactReference.model_validate(reference.model_dump())
            except Exception as exc:
                raise WorkerExecutionError("Worker returned invalid artifact metadata") from exc
            if len(parts) != len(PurePosixPath(reference.relative_path).parts):
                raise WorkerExecutionError("Worker returned an invalid artifact path")

        output_root = self._ensure_artifact_root(spec.artifact_directory)
        stage_root = Path(tempfile.mkdtemp(prefix=".voxrigor-artifacts-", dir=output_root))
        os.chmod(stage_root, 0o700)
        final_root = output_root / f"run-{uuid4().hex}"
        staged: list[tuple[WorkerArtifactReference, Path]] = []
        try:
            for reference in references:
                parts = self._safe_artifact_parts(reference.relative_path)
                target = stage_root
                for part in parts[:-1]:
                    target = target / part
                    with contextlib.suppress(FileExistsError):
                        target.mkdir(mode=0o700)
                    metadata = target.lstat()
                    if stat.S_ISLNK(metadata.st_mode) or not stat.S_ISDIR(metadata.st_mode):
                        raise WorkerExecutionError("Artifact staging path is not a real directory")
                destination = target / parts[-1]
                if destination.exists() or destination.is_symlink():
                    raise WorkerExecutionError("Artifact staging destination already exists")
                try:
                    completed = subprocess.run(
                        [
                            self.binary,
                            "cp",
                            f"{container_id}:/output/{reference.relative_path}",
                            str(destination),
                        ],
                        stdin=subprocess.DEVNULL,
                        capture_output=True,
                        text=True,
                        check=False,
                        timeout=30,
                    )
                except (OSError, subprocess.TimeoutExpired) as exc:
                    raise WorkerExecutionError(
                        f"Could not copy declared worker artifact ({type(exc).__name__})"
                    ) from exc
                if completed.returncode != 0:
                    # A failed copy can mean either a missing artifact or a
                    # disappeared container/runtime. Inspect the worker before
                    # classifying it as an ordinary artifact-copy failure.
                    try:
                        state = self._inspect_worker_state(container_id)
                    except WorkerRuntimeLostError:
                        raise
                    if state.oom_killed:
                        raise WorkerExecutionOOMError(
                            "The isolated worker was OOM-killed during artifact export.",
                            exit_code=state.exit_code,
                        )
                    if state.exit_code is not None and state.exit_code != 0:
                        raise WorkerExecutionCrashedError(
                            "The isolated worker exited during artifact export.",
                            exit_code=state.exit_code,
                        )
                    detail = (completed.stderr or "").strip().replace("\n", " ")[:300]
                    suffix = f": {detail}" if detail else ""
                    raise WorkerExecutionError(
                        f"Podman could not copy a declared worker artifact{suffix}"
                    )

                try:
                    metadata = destination.lstat()
                except OSError as exc:
                    raise WorkerExecutionError("Copied worker artifact is missing") from exc
                if stat.S_ISLNK(metadata.st_mode) or not stat.S_ISREG(metadata.st_mode):
                    raise WorkerExecutionError("Copied worker artifact is not a regular file")
                if metadata.st_size != reference.size_bytes:
                    raise WorkerExecutionError(
                        "Copied worker artifact size did not match its manifest"
                    )
                digest = hashlib.sha256()
                copied_bytes = 0
                with destination.open("rb") as stream:
                    for block in iter(lambda: stream.read(1024 * 1024), b""):
                        copied_bytes += len(block)
                        if copied_bytes > reference.size_bytes:
                            raise WorkerExecutionError(
                                "Copied worker artifact exceeded its declared size"
                            )
                        digest.update(block)
                if copied_bytes != reference.size_bytes or digest.hexdigest() != reference.sha256:
                    raise WorkerExecutionError(
                        "Copied worker artifact hash did not match its manifest"
                    )
                os.chmod(destination, 0o600)
                staged.append((reference, destination))

            return _StagedArtifactExport(
                stage_root=stage_root,
                final_root=final_root,
                artifacts=tuple(
                    ValidatedWorkerArtifact(
                        reference=reference,
                        path=destination,
                    )
                    for reference, destination in staged
                ),
            )
        except BaseException:
            shutil.rmtree(stage_root, ignore_errors=True)
            raise

    @staticmethod
    def _publish_staged_artifacts(
        staged_export: _StagedArtifactExport | None,
    ) -> tuple[ValidatedWorkerArtifact, ...]:
        """Atomically expose a complete verified artifact directory to the caller."""

        if staged_export is None:
            return ()
        try:
            os.rename(staged_export.stage_root, staged_export.final_root)
        except BaseException:
            shutil.rmtree(staged_export.stage_root, ignore_errors=True)
            raise
        return tuple(
            ValidatedWorkerArtifact(
                reference=artifact.reference,
                path=staged_export.final_root.joinpath(
                    *RootlessPodmanBackend._safe_artifact_parts(artifact.reference.relative_path)
                ),
            )
            for artifact in staged_export.artifacts
        )

    @staticmethod
    def _discard_staged_artifacts(staged_export: _StagedArtifactExport | None) -> None:
        """Remove both staged and published artifacts when a run cannot be committed."""

        if staged_export is None:
            return
        cleanup_errors: list[BaseException] = []
        for root in (staged_export.stage_root, staged_export.final_root):
            try:
                metadata = root.lstat()
            except FileNotFoundError:
                continue
            except BaseException as exc:
                cleanup_errors.append(exc)
                continue

            try:
                if stat.S_ISDIR(metadata.st_mode) and not stat.S_ISLNK(metadata.st_mode):
                    shutil.rmtree(root)
                else:
                    # Unlink only the unexpected directory entry; never follow it.
                    root.unlink()
            except BaseException as exc:
                cleanup_errors.append(exc)

        if cleanup_errors:
            failure = WorkerCleanupError(
                "Could not remove private or published worker artifact data after run failure"
            )
            for error in cleanup_errors[1:]:
                failure.add_note(f"Additional artifact cleanup failure: {type(error).__name__}")
            raise failure from cleanup_errors[0]

    def _export_artifacts(
        self,
        container_id: str,
        spec: WorkerExecutionSpec,
        references: tuple[WorkerArtifactReference, ...],
    ) -> tuple[ValidatedWorkerArtifact, ...]:
        """Compatibility helper for tests and direct copies from a live container."""

        staged_export = self._stage_artifacts(container_id, spec, references)
        try:
            return self._publish_staged_artifacts(staged_export)
        except BaseException:
            self._discard_staged_artifacts(staged_export)
            raise

    @staticmethod
    def _validate_spec_permissions(spec: WorkerExecutionSpec) -> None:
        """Reject capabilities not implemented by this initial Linux worker slice."""

        granted = set(spec.granted_permissions)
        if PluginPermission.NETWORK_LOOPBACK in granted:
            raise PodmanBackendError(
                "network.loopback is not supported by the initial worker backend"
            )
        if PluginPermission.FILESYSTEM_WRITE in granted:
            if spec.artifact_directory is None:
                raise PodmanBackendError(
                    "filesystem.write requires an explicit host artifact destination"
                )
            if spec.policy.output_bytes < 4096:
                raise PodmanBackendError("filesystem.write requires at least 4096 output bytes")
        elif spec.artifact_directory is not None:
            raise PodmanBackendError(
                "An artifact destination requires the explicit filesystem.write grant"
            )
        for item in spec.staged_inputs:
            media_kind = item.reference.media_kind.lower()
            if media_kind == "audio" or media_kind.startswith("audio_"):
                required = PluginPermission.AUDIO_READ
            elif media_kind == "model" or media_kind.startswith("model_"):
                required = PluginPermission.MODEL_LOAD
            else:
                required = PluginPermission.FILESYSTEM_READ
            if required not in granted:
                raise PodmanBackendError(
                    f"Staged input kind {media_kind!r} requires the {required.value!r} grant"
                )

    def launch(self, spec: WorkerExecutionSpec) -> _WorkerSession:
        """Prepare host-staged inputs and return a not-yet-started worker session."""

        self._validate_spec_permissions(spec)
        if (
            spec.policy.network_enabled
            or spec.policy.microphone_enabled
            or spec.policy.host_filesystem_enabled
        ):
            raise PodmanBackendError(
                "Initial worker policy denies network, microphone and host filesystem"
            )
        if PluginPermission.FILESYSTEM_WRITE in spec.granted_permissions:
            artifact_directory = spec.artifact_directory
            if artifact_directory is None:
                raise PodmanBackendError(
                    "filesystem.write requires an explicit host artifact destination"
                )
            self._ensure_artifact_root(artifact_directory)
        staged_directory, staged_mounts = self._copy_staged_inputs(spec.staged_inputs)
        name = f"voxrigor-plugin-{uuid4().hex[:20]}"
        return _WorkerSession(self, name, spec, staged_directory, staged_mounts)


def _persist_worker_provenance(
    path: Path,
    provenance: WorkerExecutionProvenance,
    **updates: object,
) -> WorkerExecutionProvenance:
    """Seal and atomically replace the current host-authored audit record."""

    expected_current_sha256 = provenance.record_sha256
    if expected_current_sha256 is None:
        raise WorkerExecutionError("The current worker provenance record is not sealed")
    updated = provenance.model_copy(update={"record_sha256": None, **updates})
    sealed = seal_worker_execution_provenance(updated)
    write_worker_execution_provenance(
        path,
        sealed,
        expected_current_sha256=expected_current_sha256,
    )
    return sealed


def _worker_result_sha256(result: WorkerExecuteResponse) -> str:
    """Hash the canonical, validated worker result without relying on worker-supplied hashes."""

    payload = json.dumps(
        result.model_dump(mode="json"),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def execute_isolated_plugin_test(
    backend: RootlessPodmanBackend,
    spec: WorkerExecutionSpec,
    *,
    provenance_path: Path,
    cancellation_event: threading.Event | None = None,
) -> tuple[WorkerDescribeResponse, WorkerExecuteResponse, tuple[ValidatedWorkerArtifact, ...]]:
    """Execute one isolated plugin test and persist a host-authored provenance record.

    The caller must provide a new absolute provenance path. An initial started
    record is reserved before validation or worker launch; terminal records are
    atomically written after success or failure. If the host process crashes,
    the last persisted record remains marked started.

    Plugins may poll TestContext.cancellation and stop at safe checkpoints.
    If a plugin ignores cancellation, the host waits only for a short grace
    period; exiting the session then kills and removes the container.
    """

    started_at = datetime.now(UTC)
    run_id = uuid4()
    describe_id = uuid4()
    execute_id = uuid4()
    input_references = tuple(item.reference for item in spec.staged_inputs)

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
            backend_id=backend.backend_id,
            worker_image=backend.worker_image,
            project_name=spec.project_name,
            plugin_id=spec.plugin_id,
            test_id=spec.test_id,
            granted_permissions=tuple(
                sorted(permission.value for permission in spec.granted_permissions)
            ),
            policy=spec.policy,
            staged_inputs=input_references,
        )
    )
    write_worker_execution_provenance(provenance_path, provenance, create=True)

    stage = "permission_validation"
    exit_code: int | None = None
    artifacts: tuple[ValidatedWorkerArtifact, ...] = ()
    staged_export: _StagedArtifactExport | None = None

    try:
        backend._validate_spec_permissions(spec)

        stage = "isolation_preflight"
        readiness = verify_isolation_backend(backend, spec.policy)
        if not readiness.verified:
            raise PodmanBackendError("Worker isolation preflight did not verify")
        provenance = _persist_worker_provenance(
            provenance_path,
            provenance,
            backend_runtime_version=readiness.runtime_version,
            backend_verified=readiness.verified,
            enforced_controls=tuple(sorted(readiness.enforced_controls)),
        )

        limits = WorkerResourceLimits(
            wall_time_seconds=spec.policy.wall_time_seconds,
            cpu_time_seconds=spec.policy.cpu_time_seconds,
            memory_bytes=spec.policy.memory_bytes,
            process_count=spec.policy.process_count,
            open_file_count=spec.policy.open_file_count,
            output_bytes=spec.policy.output_bytes,
        )
        deadline = time.monotonic() + spec.policy.wall_time_seconds

        def remaining() -> float:
            value = deadline - time.monotonic()
            if value <= 0:
                raise TimeoutError("Plugin worker exceeded its wall-clock budget")
            return value

        def receive_execution_result(worker_session: _WorkerSession) -> WorkerMessage:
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
                        worker_session.send(WorkerCancelRequest(request_id=str(execute_id)))
                        cancellation_deadline = now + _CANCEL_GRACE_SECONDS

                if cancellation_reason is None:
                    wait_for = min(0.1, max(0.001, deadline - now))
                else:
                    assert cancellation_deadline is not None
                    wait_for = cancellation_deadline - time.monotonic()
                    if wait_for <= 0:
                        if cancellation_reason == "requested":
                            raise WorkerExecutionCancelled(
                                "Worker did not acknowledge cancellation within the grace period; "
                                "the isolated container will be terminated."
                            )
                        raise TimeoutError(
                            "Worker exceeded its wall-clock budget and did not acknowledge "
                            "cancellation; the isolated container will be terminated."
                        )

                try:
                    response = worker_session.receive(wait_for)
                except TimeoutError:
                    continue

                # Re-check immediately after receiving a frame. A cancellation
                # or deadline can race with a result becoming readable between
                # the pre-receive check and this point; such a result is untrusted
                # for the run and must be discarded.
                if cancellation_reason is None:
                    if cancellation_event is not None and cancellation_event.is_set():
                        raise WorkerExecutionCancelled(
                            "Worker returned a result as cancellation was requested; "
                            "the result was discarded."
                        )
                    if time.monotonic() >= deadline:
                        raise TimeoutError(
                            "Worker returned a result after its wall-clock budget; "
                            "the result was discarded."
                        )

                if isinstance(response, WorkerCancelled):
                    if response.request_id != str(execute_id):
                        raise WorkerExecutionError(
                            "Worker cancellation acknowledgement did not match the execution request"
                        )
                    if cancellation_reason == "requested":
                        raise WorkerExecutionCancelled(
                            "Worker acknowledged the operator's cooperative cancellation request."
                        )
                    if cancellation_reason == "wall_clock":
                        raise TimeoutError(
                            "Worker exceeded its wall-clock budget; cooperative cancellation "
                            "was acknowledged."
                        )
                    raise WorkerExecutionError(
                        "Worker cancelled execution without a matching host cancellation request"
                    )

                if cancellation_reason is not None:
                    if cancellation_reason == "requested":
                        raise WorkerExecutionCancelled(
                            "Worker returned a result after cancellation was requested; "
                            "the result was discarded."
                        )
                    raise TimeoutError(
                        "Worker returned a result after its wall-clock budget; the result was discarded."
                    )
                return response

        try:
            stage = "worker_launch"
            with backend.launch(spec) as session:
                container_id = getattr(session, "container_id", None)
                if container_id is not None:
                    provenance = _persist_worker_provenance(
                        provenance_path,
                        provenance,
                        worker_container_id_sha256=hashlib.sha256(
                            container_id.encode("utf-8")
                        ).hexdigest(),
                    )

                stage = "protocol_handshake"
                hello = session.receive(remaining())
                if not isinstance(hello, WorkerHello):
                    raise WorkerExecutionError("Worker did not send the protocol hello frame")
                provenance = _persist_worker_provenance(
                    provenance_path,
                    provenance,
                    worker_protocol_version=hello.protocol_version,
                    worker_version=hello.worker_version,
                    plugin_api_version=hello.plugin_api_version,
                )
                if hello.plugin_api_version != "0.1":
                    raise WorkerExecutionError("Worker plugin API version is unsupported")

                stage = "plugin_description"
                session.send(
                    WorkerDescribeRequest(
                        request_id=str(describe_id),
                        plugin_id=spec.plugin_id,
                        granted_permissions=spec.granted_permissions,
                        limits=limits,
                    )
                )
                description_message = session.receive(remaining())
                if isinstance(description_message, WorkerFailure):
                    raise WorkerExecutionError(
                        f"Worker rejected plugin description "
                        f"({description_message.code}): {description_message.message}"
                    )
                if not isinstance(description_message, WorkerDescribeResponse):
                    raise WorkerExecutionError("Worker returned an unexpected description response")
                description = description_message
                if (
                    description.request_id != str(describe_id)
                    or description.metadata.plugin_id != spec.plugin_id
                ):
                    raise WorkerExecutionError(
                        "Worker description response did not match the request"
                    )
                if description.metadata.api_version != hello.plugin_api_version:
                    raise WorkerExecutionError("Worker and plugin API versions did not match")
                if set(description.metadata.required_permissions) != set(spec.granted_permissions):
                    raise WorkerExecutionError(
                        "Worker plugin permissions did not match the host grants"
                    )
                if spec.test_id not in {item.test_id for item in description.tests}:
                    raise WorkerExecutionError(
                        "Selected test is not registered by the isolated plugin"
                    )
                provenance = _persist_worker_provenance(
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
                result_message = receive_execution_result(session)
                if isinstance(result_message, WorkerFailure):
                    raise WorkerExecutionError(
                        f"Worker test failed ({result_message.code}): {result_message.message}"
                    )
                if not isinstance(result_message, WorkerExecuteResponse):
                    raise WorkerExecutionError("Worker returned an unexpected test result")
                result = result_message
                if (
                    result.request_id != str(execute_id)
                    or result.plugin_id != spec.plugin_id
                    or result.test_id != spec.test_id
                ):
                    raise WorkerExecutionError(
                        "Worker result identifiers did not match the execution request"
                    )
                if not result.sample_accounting.is_reconciled():
                    raise WorkerExecutionError("Worker result sample accounting does not reconcile")
                provenance = _persist_worker_provenance(
                    provenance_path,
                    provenance,
                    result_status=result.status.value,
                    result_sha256=_worker_result_sha256(result),
                    declared_artifacts=tuple(result.artifacts),
                )

                # Podman's /output mount is tmpfs. Copy and validate declared files
                # before shutdown unmounts that filesystem, but keep them private until
                # host-confirmed container, process and reader-thread cleanup succeeds.
                stage = "artifact_export"
                if result.artifacts:
                    if container_id is None:
                        raise WorkerExecutionError(
                            "Worker session has no container ID for artifact export"
                        )
                    staged_export = backend._stage_artifacts(
                        container_id,
                        spec,
                        result.artifacts,
                    )

                stage = "worker_shutdown"
                session.send(WorkerShutdownRequest())
                acknowledgement = session.receive(min(5.0, remaining()))
                if not isinstance(acknowledgement, WorkerShutdownResponse):
                    raise WorkerExecutionError("Worker did not acknowledge shutdown")
                exit_code = session.wait(min(5.0, remaining()))
                if exit_code != 0:
                    raise session._failure_after_unexpected_exit(
                        "Isolated worker exited unexpectedly",
                        process_exit_code=exit_code,
                    )

            # The context manager has now confirmed container removal, process
            # termination and reader-thread shutdown. Only now expose staged files.
            artifacts = backend._publish_staged_artifacts(staged_export)
            provenance = _persist_worker_provenance(
                provenance_path,
                provenance,
                exit_code=exit_code,
                published_artifacts=tuple(item.reference for item in artifacts),
            )
            provenance = _persist_worker_provenance(
                provenance_path,
                provenance,
                finished_at=datetime.now(UTC),
                status="succeeded",
                failure_stage=None,
                failure_type=None,
                exit_code=0,
            )
        except BaseException as run_error:
            if staged_export is not None:
                try:
                    backend._discard_staged_artifacts(staged_export)
                except BaseException as cleanup_error:
                    run_error.add_note(
                        "Worker artifact rollback could not be confirmed "
                        f"({type(cleanup_error).__name__}); inspect the run destination."
                    )
                else:
                    artifacts = ()
            raise
        else:
            staged_export = None
            return description, result, artifacts

    except BaseException as exc:
        if isinstance(exc, WorkerExecutionCancelled):
            final_status = "cancelled"
        elif isinstance(exc, TimeoutError):
            final_status = "timed_out"
        else:
            final_status = "failed"
        recorded_exit_code = exit_code
        exception_exit_code = getattr(exc, "exit_code", None)
        if (
            recorded_exit_code is None
            and isinstance(exception_exit_code, int)
            and 0 <= exception_exit_code <= 255
        ):
            recorded_exit_code = exception_exit_code
        try:
            provenance = _persist_worker_provenance(
                provenance_path,
                provenance,
                finished_at=datetime.now(UTC),
                status=final_status,
                failure_stage=stage,
                failure_type=type(exc).__name__,
                exit_code=recorded_exit_code,
                published_artifacts=tuple(item.reference for item in artifacts),
            )
        except BaseException as provenance_exc:
            exc.add_note(
                "Worker provenance could not be finalized "
                f"({type(provenance_exc).__name__}); the last persisted record is retained."
            )
        else:
            exc.add_note(f"Worker execution provenance: {provenance_path}")
        raise
