"""Worker-side bootstrap. This module must be executed inside an OS sandbox.

Plugin entry points are imported only after the host has established the
worker boundary and sent the first describe request. Stdout is reserved for
bounded protocol frames; plugin print/log output is redirected to stderr.
"""

from __future__ import annotations

import contextlib
import errno
import hashlib
import math
import os
import queue
import stat
import sys
import threading
from collections.abc import Callable
from importlib.metadata import EntryPoint, entry_points
from pathlib import Path, PurePosixPath
from typing import NoReturn, cast
from uuid import uuid4

from voxrigor import __version__
from voxrigor.models import ProjectManifest
from voxrigor.plugin_worker.protocol import (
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
    read_worker_message,
    write_worker_message,
)
from voxrigor.plugins import (
    PLUGIN_API_VERSION,
    PLUGIN_ENTRY_POINT_GROUP,
    PluginMetadata,
    PluginPermission,
    PluginRegistrationContext,
)
from voxrigor.testing import (
    CancellationToken,
    StagedTestInput,
    TestArtifact,
    TestCancelledError,
    TestContext,
    TestOutcome,
    TestRegistry,
)


class WorkerBootstrapError(RuntimeError):
    """Raised when the host request or installed plugin violates the worker contract."""


_WORKER_INPUTS_ENV = "VOXRIGOR_WORKER_INPUTS_DIR"
_WORKER_OUTPUT_ENV = "VOXRIGOR_WORKER_OUTPUT_DIR"
_WINDOWS_JOB_LIMITS_VERIFIED_ENV = "VOXRIGOR_WINDOWS_JOB_LIMITS_VERIFIED"
_FILE_ATTRIBUTE_REPARSE_POINT = 0x0400


def _worker_directory(environment_name: str, default: Path) -> Path:
    """Resolve a worker-only staged directory without accepting links or relative paths."""

    configured = os.environ.get(environment_name)
    selected = Path(configured) if configured is not None else default
    if not selected.is_absolute():
        raise WorkerBootstrapError("Worker staged directories must be absolute paths")
    try:
        metadata = selected.lstat()
    except OSError as exc:
        raise WorkerBootstrapError("A required worker staging directory is unavailable") from exc
    attributes = getattr(metadata, "st_file_attributes", 0)
    if (
        not stat.S_ISDIR(metadata.st_mode)
        or stat.S_ISLNK(metadata.st_mode)
        or attributes & _FILE_ATTRIBUTE_REPARSE_POINT
    ):
        raise WorkerBootstrapError(
            "Worker staged directories must be ordinary directories, not reparse points"
        )
    return selected


def _worker_inputs_directory() -> Path:
    """Return the host-selected read-only staged-input directory (Linux default preserved)."""

    return _worker_directory(_WORKER_INPUTS_ENV, Path("/inputs"))


def _worker_output_directory() -> Path:
    """Return the host-selected per-run output directory (Linux default preserved)."""

    return _worker_directory(_WORKER_OUTPUT_ENV, Path("/output"))


def _apply_process_limits(cpu_seconds: int, open_file_count: int) -> None:
    """Apply or fail closed on the hard resource limits required by a worker."""

    if os.name == "nt":
        if os.environ.get(_WINDOWS_JOB_LIMITS_VERIFIED_ENV) != "1":
            raise WorkerBootstrapError(
                "Windows worker requires host-verified Job Object CPU, memory and process limits"
            )
        missing = []
        if open_file_count:
            missing.append("a kernel-enforced open-handle limit")
        missing.append("a hard per-run writable Temp/output disk quota")
        raise WorkerBootstrapError(
            "Windows worker execution remains disabled until "
            + " and ".join(missing)
            + " are enforced and independently verified"
        )
    if os.name != "posix":
        raise WorkerBootstrapError(
            "This worker build has no verified resource-limit backend for this platform"
        )
    import resource

    set_rlimit = cast(
        Callable[[int, tuple[int, int]], None] | None,
        getattr(resource, "setrlimit", None),
    )
    get_rlimit = cast(
        Callable[[int], tuple[int, int]] | None,
        getattr(resource, "getrlimit", None),
    )
    rlimit_cpu = getattr(resource, "RLIMIT_CPU", None)
    rlimit_nofile = getattr(resource, "RLIMIT_NOFILE", None)
    rlimit_infinity = getattr(resource, "RLIM_INFINITY", None)
    if (
        not callable(set_rlimit)
        or not callable(get_rlimit)
        or not isinstance(rlimit_cpu, int)
        or not isinstance(rlimit_nofile, int)
        or not isinstance(rlimit_infinity, int)
    ):
        raise WorkerBootstrapError("This worker build requires POSIX resource-limit constants")

    set_rlimit(rlimit_cpu, (cpu_seconds, cpu_seconds))
    _, current_hard = get_rlimit(rlimit_nofile)
    selected = open_file_count
    if current_hard != rlimit_infinity:
        selected = min(selected, current_hard)
    if selected < 16:
        raise WorkerBootstrapError("The runtime cannot provide the minimum open-file limit")
    set_rlimit(rlimit_nofile, (selected, selected))


def _entry_point_for(plugin_id: str) -> EntryPoint:
    matches = [
        item for item in entry_points(group=PLUGIN_ENTRY_POINT_GROUP) if item.name == plugin_id
    ]
    if len(matches) != 1:
        raise WorkerBootstrapError("Expected exactly one installed entry point for this plugin ID")
    return matches[0]


def _load_plugin(
    plugin_id: str,
    granted_permissions: tuple[PluginPermission, ...],
) -> tuple[PluginMetadata, TestRegistry]:
    """Import and register one plugin inside the isolated worker only."""

    entry_point = _entry_point_for(plugin_id)
    factory = entry_point.load()
    if not callable(factory):
        raise WorkerBootstrapError("Plugin entry point did not resolve to a callable factory")
    plugin_object = factory()
    metadata = getattr(plugin_object, "metadata", None)
    if not isinstance(metadata, PluginMetadata):
        raise WorkerBootstrapError("Plugin factory returned invalid metadata")
    if metadata.plugin_id != plugin_id:
        raise WorkerBootstrapError("Plugin metadata ID does not match the requested ID")
    if metadata.api_version != PLUGIN_API_VERSION:
        raise WorkerBootstrapError("Plugin API version is not supported by this worker")
    if set(metadata.required_permissions) != set(granted_permissions):
        raise WorkerBootstrapError("Granted permissions do not match the plugin declaration")
    register = getattr(plugin_object, "register", None)
    if not callable(register):
        raise WorkerBootstrapError("Plugin object has no callable register method")

    context = PluginRegistrationContext(metadata, frozenset(granted_permissions))
    register(context)
    if not context.pending_tests:
        raise WorkerBootstrapError("Plugin registered no tests")
    registry = TestRegistry()
    registry.register_many(context.pending_tests)
    return metadata, registry


def _staged_test_inputs(request: WorkerExecuteRequest) -> tuple[StagedTestInput, ...]:
    if not request.staged_inputs:
        return ()
    staged: list[StagedTestInput] = []
    input_root = _worker_inputs_directory()
    for reference in request.staged_inputs:
        path = input_root / reference.input_id
        try:
            metadata = path.lstat()
        except OSError as exc:
            raise WorkerBootstrapError(
                "A declared staged input is not available as a regular file"
            ) from exc
        attributes = getattr(metadata, "st_file_attributes", 0)
        if (
            not stat.S_ISREG(metadata.st_mode)
            or stat.S_ISLNK(metadata.st_mode)
            or attributes & _FILE_ATTRIBUTE_REPARSE_POINT
        ):
            raise WorkerBootstrapError("A declared staged input is not available as a regular file")
        if metadata.st_size != reference.size_bytes:
            raise WorkerBootstrapError(
                "A staged input size differs from its host-verified metadata"
            )
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(block)
        if digest.hexdigest() != reference.sha256:
            raise WorkerBootstrapError(
                "A staged input hash differs from its host-verified metadata"
            )
        staged.append(
            StagedTestInput(
                input_id=reference.input_id,
                path=path,
                display_name=reference.display_name,
                media_kind=reference.media_kind,
                sha256=reference.sha256,
                size_bytes=reference.size_bytes,
            )
        )
    return tuple(staged)


def _scalar_measurements(values: dict[str, object]) -> dict[str, str | int | float | bool | None]:
    output: dict[str, str | int | float | bool | None] = {}
    for key, value in values.items():
        if not isinstance(key, str) or not key or len(key) > 80:
            raise WorkerBootstrapError("Test result contains an invalid measurement key")
        if value is None or isinstance(value, (str, bool, int)):
            if isinstance(value, str) and len(value) > 2048:
                raise WorkerBootstrapError("Test result contains an oversized measurement string")
            output[key] = value
        elif isinstance(value, float) and math.isfinite(value):
            output[key] = value
        else:
            raise WorkerBootstrapError(
                "Worker protocol v0.1 accepts only finite scalar measurement values"
            )
    return output


def _artifact_references(
    artifacts: tuple[TestArtifact, ...],
    output_dir: Path | None,
    output_limit_bytes: int,
) -> tuple[WorkerArtifactReference, ...]:
    """Hash and validate only declared regular files beneath the bounded output tmpfs."""

    if not artifacts:
        return ()
    if output_dir is None:
        raise WorkerBootstrapError(
            "Plugin declared output artifacts without the filesystem.write capability"
        )
    root = Path(output_dir)
    try:
        root_stat = root.lstat()
        root_resolved = root.resolve(strict=True)
    except OSError as exc:
        raise WorkerBootstrapError("Worker output directory is unavailable") from exc
    root_attributes = getattr(root_stat, "st_file_attributes", 0)
    if (
        not stat.S_ISDIR(root_stat.st_mode)
        or stat.S_ISLNK(root_stat.st_mode)
        or root_attributes & _FILE_ATTRIBUTE_REPARSE_POINT
    ):
        raise WorkerBootstrapError("Worker output directory is not a real directory")
    if len(artifacts) > 32:
        raise WorkerBootstrapError("Plugin declared too many output artifacts")

    references: list[WorkerArtifactReference] = []
    seen_paths: set[str] = set()
    total_bytes = 0
    for artifact in artifacts:
        if not isinstance(artifact, TestArtifact):
            raise WorkerBootstrapError("Plugin returned an invalid artifact declaration")
        relative_path = artifact.relative_path
        pure = PurePosixPath(relative_path)
        parts = relative_path.split("/")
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
            raise WorkerBootstrapError(
                "Plugin artifact path is not a normalized path beneath /output"
            )
        if relative_path in seen_paths:
            raise WorkerBootstrapError("Plugin declared a duplicate artifact path")
        seen_paths.add(relative_path)

        remaining_bytes = output_limit_bytes - total_bytes
        digest = hashlib.sha256()
        counted = 0
        secure_dirfd = (
            hasattr(os, "O_DIRECTORY")
            and hasattr(os, "O_NOFOLLOW")
            and os.open in os.supports_dir_fd
        )
        if secure_dirfd:
            descriptors: list[int] = []
            no_follow_flag = getattr(os, "O_NOFOLLOW", 0)
            nonblocking_flag = getattr(os, "O_NONBLOCK", 0)
            directory_flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | no_follow_flag
            try:
                current_fd = os.open(root, directory_flags)
                descriptors.append(current_fd)
                if not stat.S_ISDIR(os.fstat(current_fd).st_mode):
                    raise WorkerBootstrapError("Worker output root is not a real directory")
                for part in parts[:-1]:
                    parent_fd = current_fd
                    try:
                        current_fd = os.open(
                            part,
                            directory_flags,
                            dir_fd=parent_fd,
                        )
                    except OSError as exc:
                        # Linux may report ENOTDIR for O_DIRECTORY|O_NOFOLLOW
                        # when the component is a symlink. Inspect the same
                        # component relative to the already-open parent fd.
                        try:
                            component_stat = os.stat(
                                part,
                                dir_fd=parent_fd,
                                follow_symlinks=False,
                            )
                        except OSError:
                            raise exc from None
                        if stat.S_ISLNK(component_stat.st_mode):
                            raise WorkerBootstrapError(
                                "Symbolic links are not permitted in output artifacts"
                            ) from exc
                        raise
                    descriptors.append(current_fd)
                file_fd = os.open(
                    parts[-1],
                    os.O_RDONLY | no_follow_flag | nonblocking_flag,
                    dir_fd=current_fd,
                )
                descriptors.append(file_fd)
                file_stat = os.fstat(file_fd)
                if not stat.S_ISREG(file_stat.st_mode):
                    raise WorkerBootstrapError("Declared output artifact must be a regular file")
                if file_stat.st_nlink != 1:
                    raise WorkerBootstrapError("Hard-linked output artifacts are not permitted")
                if file_stat.st_size > remaining_bytes:
                    raise WorkerBootstrapError(
                        "Declared output artifacts exceed the configured byte quota"
                    )
                with os.fdopen(os.dup(file_fd), "rb") as stream:
                    while block := stream.read(1024 * 1024):
                        counted += len(block)
                        if counted > remaining_bytes:
                            raise WorkerBootstrapError(
                                "Output artifact exceeded the configured byte quota"
                            )
                        digest.update(block)
                final_stat = os.fstat(file_fd)
                if counted != file_stat.st_size or final_stat.st_size != file_stat.st_size:
                    raise WorkerBootstrapError(
                        "Output artifact changed while its metadata was collected"
                    )
            except OSError as exc:
                if exc.errno == errno.ELOOP:
                    raise WorkerBootstrapError(
                        "Symbolic links are not permitted in output artifacts"
                    ) from exc
                raise WorkerBootstrapError(
                    "Could not safely open declared output artifact beneath /output"
                ) from exc
            finally:
                for descriptor in reversed(descriptors):
                    with contextlib.suppress(OSError):
                        os.close(descriptor)
        else:
            # This fallback supports SDK unit tests on non-POSIX hosts. The
            # real worker backend is native Linux and uses descriptor-relative
            # traversal with O_NOFOLLOW on every path component above.
            candidate = root.joinpath(*parts)
            current = root
            try:
                for part in parts:
                    current = current / part
                    current_stat = current.lstat()
                    current_attributes = getattr(current_stat, "st_file_attributes", 0)
                    if (
                        stat.S_ISLNK(current_stat.st_mode)
                        or current_attributes & _FILE_ATTRIBUTE_REPARSE_POINT
                    ):
                        raise WorkerBootstrapError(
                            "Symbolic links and reparse points are not permitted in output artifacts"
                        )
                resolved = candidate.resolve(strict=True)
                file_stat = candidate.lstat()
            except OSError as exc:
                raise WorkerBootstrapError("Declared output artifact is unavailable") from exc
            if not resolved.is_relative_to(root_resolved):
                raise WorkerBootstrapError("Declared output artifact escaped the output directory")
            file_attributes = getattr(file_stat, "st_file_attributes", 0)
            if (
                not stat.S_ISREG(file_stat.st_mode)
                or file_attributes & _FILE_ATTRIBUTE_REPARSE_POINT
            ):
                raise WorkerBootstrapError("Declared output artifact must be a regular file")
            if file_stat.st_size > remaining_bytes:
                raise WorkerBootstrapError(
                    "Declared output artifacts exceed the configured byte quota"
                )
            try:
                descriptor = os.open(
                    candidate,
                    os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0),
                )
                with os.fdopen(descriptor, "rb") as stream:
                    opened_stat = os.fstat(stream.fileno())
                    if not stat.S_ISREG(opened_stat.st_mode):
                        raise WorkerBootstrapError("Opened output artifact is not a regular file")
                    if opened_stat.st_nlink != 1:
                        raise WorkerBootstrapError("Hard-linked output artifacts are not permitted")
                    while block := stream.read(1024 * 1024):
                        counted += len(block)
                        if counted > remaining_bytes:
                            raise WorkerBootstrapError(
                                "Output artifact exceeded the configured byte quota"
                            )
                        digest.update(block)
            except OSError as exc:
                raise WorkerBootstrapError(
                    "Could not read declared output artifact safely"
                ) from exc
            if counted != file_stat.st_size:
                raise WorkerBootstrapError(
                    "Output artifact changed while its metadata was collected"
                )
        total_bytes += counted
        try:
            reference = WorkerArtifactReference(
                relative_path=relative_path,
                display_name=artifact.display_name,
                media_type=artifact.media_type,
                size_bytes=counted,
                sha256=digest.hexdigest(),
            )
        except ValueError as exc:
            raise WorkerBootstrapError("Plugin declared invalid output artifact metadata") from exc
        references.append(reference)

    return tuple(references)


def _send_failure(request_id: str, code: str, message: str) -> None:
    write_worker_message(
        sys.stdout.buffer,
        WorkerFailure(request_id=request_id, code=code, message=message),
    )


def serve() -> int:
    """Serve one plugin session over stdin/stdout JSONL.

    A bounded reader thread stays active while plugin code runs. It consumes
    a matching cancellation frame and sets the test's cooperative token.
    The main worker thread remains the sole writer to stdout.
    """

    write_worker_message(
        sys.stdout.buffer,
        WorkerHello(
            protocol_version="0.1",
            worker_version=__version__,
            plugin_api_version=PLUGIN_API_VERSION,
        ),
    )
    metadata: PluginMetadata | None = None
    registry: TestRegistry | None = None
    active_plugin_id: str | None = None
    active_limits: dict[str, int] | None = None

    incoming: queue.Queue[WorkerMessage | BaseException | None] = queue.Queue(maxsize=1)
    active_lock = threading.Lock()
    active_request_id: str | None = None
    active_cancel_event: threading.Event | None = None
    pending_cancel_request_id: str | None = None

    def read_host_messages() -> None:
        nonlocal active_request_id, active_cancel_event, pending_cancel_request_id
        while True:
            try:
                message = read_worker_message(sys.stdin.buffer)
            except BaseException as exc:
                incoming.put(exc)
                return
            if message is None:
                incoming.put(None)
                return
            if isinstance(message, WorkerCancelRequest):
                with active_lock:
                    if active_request_id == message.request_id and active_cancel_event is not None:
                        active_cancel_event.set()
                        continue
                    if active_request_id is None:
                        # The host may send cancel immediately after execute.
                        # Retain one pending request so scheduling cannot make
                        # the cancellation frame arrive before the main loop
                        # registers the active request.
                        pending_cancel_request_id = message.request_id
                        continue
            incoming.put(message)
            if isinstance(message, WorkerShutdownRequest):
                # A one-shot worker must not leave a daemon thread blocked on
                # buffered stdin while the interpreter shuts down.
                return

    reader = threading.Thread(
        target=read_host_messages,
        name="voxrigor-worker-host-reader",
        daemon=True,
    )
    reader.start()

    def finish_active_request(
        request_id: str,
        cancel_event: threading.Event,
    ) -> bool:
        nonlocal active_request_id, active_cancel_event
        with active_lock:
            cancelled = cancel_event.is_set()
            if active_request_id == request_id and active_cancel_event is cancel_event:
                active_request_id = None
                active_cancel_event = None
            return cancelled

    while True:
        item = incoming.get()
        if item is None:
            return 0
        if isinstance(item, BaseException):
            return 2
        message = item

        if isinstance(message, WorkerShutdownRequest):
            reader.join(timeout=1.0)
            if reader.is_alive():
                return 2
            write_worker_message(sys.stdout.buffer, WorkerShutdownResponse())
            return 0

        if isinstance(message, WorkerCancelRequest):
            _send_failure(
                message.request_id,
                "cancel_not_active",
                "The cancellation request does not match an active test execution.",
            )
            continue

        if isinstance(message, WorkerDescribeRequest):
            if metadata is not None:
                _send_failure(
                    message.request_id,
                    "session_already_described",
                    "This worker accepts only one plugin per session.",
                )
                return 2
            try:
                _apply_process_limits(
                    message.limits.cpu_time_seconds,
                    message.limits.open_file_count,
                )
                with contextlib.redirect_stdout(sys.stderr):
                    metadata, registry = _load_plugin(
                        message.plugin_id,
                        message.granted_permissions,
                    )
                active_plugin_id = message.plugin_id
                active_limits = message.limits.model_dump()
                write_worker_message(
                    sys.stdout.buffer,
                    WorkerDescribeResponse(
                        request_id=message.request_id,
                        metadata=metadata,
                        tests=tuple(registry.list()),
                    ),
                )
            except Exception as exc:
                _send_failure(
                    message.request_id,
                    "plugin_load_error",
                    f"Plugin could not be loaded or registered ({type(exc).__name__}).",
                )
                return 2
            continue

        if isinstance(message, WorkerExecuteRequest):
            if registry is None or metadata is None or active_plugin_id is None:
                _send_failure(
                    message.request_id,
                    "plugin_not_described",
                    "The plugin must complete the describe handshake before execution.",
                )
                return 2
            if message.plugin_id != active_plugin_id:
                _send_failure(
                    message.request_id,
                    "plugin_id_mismatch",
                    "Execution request does not match this worker session.",
                )
                return 2
            if message.limits.model_dump() != active_limits:
                _send_failure(
                    message.request_id,
                    "resource_policy_mismatch",
                    "Execution limits differ from the limits applied during worker startup.",
                )
                return 2

            cancel_event = threading.Event()
            with active_lock:
                if active_request_id is not None:
                    _send_failure(
                        message.request_id,
                        "execution_already_active",
                        "This worker already has an active test execution.",
                    )
                    return 2
                if pending_cancel_request_id == message.request_id:
                    cancel_event.set()
                pending_cancel_request_id = None
                active_request_id = message.request_id
                active_cancel_event = cancel_event

            try:
                plugin_test = registry.get(message.test_id)
                staged_inputs = _staged_test_inputs(message)
                output_dir = (
                    _worker_output_directory()
                    if PluginPermission.FILESYSTEM_WRITE in metadata.required_permissions
                    else None
                )
                context = TestContext(
                    run_id=uuid4(),
                    project=ProjectManifest(name=message.project_name),
                    staged_inputs=staged_inputs,
                    cancellation=CancellationToken(cancel_event),
                    output_dir=output_dir,
                )
                with contextlib.redirect_stdout(sys.stderr):
                    outcome = plugin_test.execute(context)
                if not isinstance(outcome, TestOutcome):
                    raise WorkerBootstrapError("Plugin test returned an invalid outcome object")
                artifact_references = _artifact_references(
                    outcome.artifacts,
                    output_dir,
                    message.limits.output_bytes,
                )
                if not outcome.sample_accounting.is_reconciled():
                    raise WorkerBootstrapError("Plugin sample accounting does not reconcile")
            except TestCancelledError:
                cancelled = finish_active_request(message.request_id, cancel_event)
                if cancelled:
                    write_worker_message(
                        sys.stdout.buffer,
                        WorkerCancelled(request_id=message.request_id),
                    )
                else:
                    _send_failure(
                        message.request_id,
                        "cancel_not_requested",
                        "The plugin stopped using its cancellation path without a host request.",
                    )
                continue
            except Exception as exc:
                cancelled = finish_active_request(message.request_id, cancel_event)
                if cancelled:
                    write_worker_message(
                        sys.stdout.buffer,
                        WorkerCancelled(request_id=message.request_id),
                    )
                else:
                    _send_failure(
                        message.request_id,
                        "plugin_execution_error",
                        f"Plugin test failed ({type(exc).__name__}); details were not returned over IPC.",
                    )
                continue

            cancelled = finish_active_request(message.request_id, cancel_event)
            if cancelled:
                write_worker_message(
                    sys.stdout.buffer,
                    WorkerCancelled(request_id=message.request_id),
                )
            else:
                write_worker_message(
                    sys.stdout.buffer,
                    WorkerExecuteResponse(
                        request_id=message.request_id,
                        plugin_id=message.plugin_id,
                        test_id=message.test_id,
                        status=outcome.status,
                        measurements=_scalar_measurements(outcome.measurements),
                        limitations=tuple(outcome.limitations),
                        sample_accounting=WorkerSampleAccounting(
                            input=outcome.sample_accounting.input,
                            evaluated=outcome.sample_accounting.evaluated,
                            excluded=outcome.sample_accounting.excluded,
                        ),
                        artifacts=artifact_references,
                    ),
                )
            continue

        return 2


def main() -> NoReturn:
    """Process entry point; never write diagnostics to the protocol stream."""

    try:
        exit_code = serve()
    except BaseException:
        exit_code = 2
    raise SystemExit(exit_code)


if __name__ == "__main__":
    main()
