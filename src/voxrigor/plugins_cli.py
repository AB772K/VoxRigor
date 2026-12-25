"""CLI commands for explicit third-party plugin discovery and execution."""

from __future__ import annotations

import hashlib
import json
import os
import stat
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, NoReturn
from uuid import uuid4

import typer

from voxrigor.errors import ManifestError, ReportError
from voxrigor.manifest import load_manifest
from voxrigor.models import (
    ProjectManifest,
    ResultStatus,
    RunReport,
    RunSummary,
    SampleAccounting,
    TestDescriptor,
    TestError,
    TestResult,
)
from voxrigor.plugin_worker.isolation import IsolationPolicy
from voxrigor.plugin_worker.podman import (
    HostStagedInput,
    PodmanBackendError,
    RootlessPodmanBackend,
    ValidatedWorkerArtifact,
    WorkerExecutionError,
    WorkerExecutionSpec,
    execute_isolated_plugin_test,
)
from voxrigor.plugin_worker.protocol import (
    MAX_WORKER_INPUTS,
    StagedInputReference,
    WorkerDescribeResponse,
    WorkerExecuteResponse,
)
from voxrigor.plugin_worker.provenance import (
    WorkerExecutionProvenance,
    WorkerProvenanceError,
    load_worker_execution_provenance,
)
from voxrigor.plugins import (
    PLUGIN_ENTRY_POINT_GROUP,
    PluginLoadError,
    PluginPermission,
    discover_installed_plugins,
    validate_plugin_config,
)
from voxrigor.provenance import build_provenance
from voxrigor.reporting import write_report


@dataclass(frozen=True)
class _IsolatedBatchRecord:
    """One completed isolated worker attempt in a multi-test CLI invocation."""

    test_id: str
    provenance_path: Path
    provenance: WorkerExecutionProvenance
    description: WorkerDescribeResponse | None = None
    result: WorkerExecuteResponse | None = None
    artifacts: tuple[ValidatedWorkerArtifact, ...] = ()


MAX_ISOLATED_BATCH_TESTS = 16


plugins_app = typer.Typer(
    name="plugins",
    help="Discover installed plugins and validate the explicit plugin allow-list.",
    no_args_is_help=True,
    add_completion=False,
)


def _plugin_cli_error(error: Exception | str) -> NoReturn:
    typer.secho(f"Error: {error}", fg=typer.colors.RED, err=True)
    raise typer.Exit(code=2)


def _is_supported_linux() -> bool:
    """Return whether the current host can run the native rootless-Podman backend."""

    return sys.platform.startswith("linux") and os.name == "posix"


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _build_staged_inputs(
    paths: list[Path],
    *,
    media_kind: str,
) -> tuple[HostStagedInput, ...]:
    """Hash and describe host files; only opaque references enter the worker protocol."""

    if media_kind not in {"audio", "file", "model"}:
        raise ValueError("--input-kind must be one of: audio, file, model")
    if len(paths) > MAX_WORKER_INPUTS:
        raise ValueError(f"At most {MAX_WORKER_INPUTS} input files may be staged")

    staged: list[HostStagedInput] = []
    for index, supplied_path in enumerate(paths, start=1):
        try:
            original_metadata = supplied_path.lstat()
            if stat.S_ISLNK(original_metadata.st_mode):
                raise ValueError(f"Input file must not be a symbolic link: {supplied_path}")
            if not stat.S_ISREG(original_metadata.st_mode):
                raise ValueError(f"Input must be a regular file: {supplied_path}")
            if original_metadata.st_nlink != 1:
                raise ValueError(f"Hard-linked input files are not accepted: {supplied_path}")

            source_path = supplied_path.resolve(strict=True)
            before = source_path.stat()
            if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
                raise ValueError(f"Input changed to an unsupported file type: {supplied_path}")
            if before.st_size > 2_147_483_648:
                raise ValueError(f"Input exceeds the 2 GiB per-file limit: {supplied_path}")

            display_name = source_path.name
            if (
                not display_name
                or len(display_name) > 120
                or any(character in display_name for character in ("/", "\\", ":"))
                or display_name in {".", ".."}
                or any(ord(character) < 32 for character in display_name)
            ):
                raise ValueError(f"Input filename is not a safe display name: {supplied_path}")

            digest = _sha256_file(source_path)
            after = source_path.stat()
            if (
                before.st_dev,
                before.st_ino,
                before.st_size,
                before.st_mtime_ns,
            ) != (
                after.st_dev,
                after.st_ino,
                after.st_size,
                after.st_mtime_ns,
            ):
                raise ValueError(f"Input changed while it was being hashed: {supplied_path}")

            reference = StagedInputReference(
                input_id=f"input-{index:03d}",
                sha256=digest,
                size_bytes=after.st_size,
                media_kind=media_kind,
                display_name=display_name,
            )
            staged.append(HostStagedInput(reference=reference, source_path=source_path))
        except OSError as exc:
            raise ValueError(
                f"Could not read input file {supplied_path} ({type(exc).__name__})"
            ) from exc

    return tuple(staged)


def _worker_result_sha256(result: WorkerExecuteResponse) -> str:
    """Return the same canonical host-side digest stored in worker provenance."""

    try:
        payload = json.dumps(
            result.model_dump(mode="json"),
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise WorkerExecutionError(
            "The validated worker result could not be canonically serialized"
        ) from exc
    return hashlib.sha256(payload).hexdigest()


def _build_isolated_run_report(
    manifest: ProjectManifest,
    description: WorkerDescribeResponse,
    result: WorkerExecuteResponse,
    artifacts: tuple[ValidatedWorkerArtifact, ...],
    worker_provenance: WorkerExecutionProvenance,
    provenance_path: Path,
) -> RunReport:
    """Map a host-validated isolated result into the standard report envelope."""

    if worker_provenance.status != "succeeded" or worker_provenance.finished_at is None:
        raise WorkerExecutionError(
            "A standard report requires completed successful worker provenance"
        )
    computed_result_sha256 = _worker_result_sha256(result)
    if worker_provenance.result_sha256 != computed_result_sha256:
        raise WorkerExecutionError(
            "Worker result digest did not match its host-generated provenance record"
        )
    if (
        worker_provenance.plugin_id != result.plugin_id
        or worker_provenance.test_id != result.test_id
        or worker_provenance.result_status != result.status.value
        or worker_provenance.result_sha256 is None
        or worker_provenance.record_sha256 is None
    ):
        raise WorkerExecutionError(
            "Worker result did not match its host-generated provenance record"
        )

    descriptor = next(
        (item for item in description.tests if item.test_id == result.test_id),
        None,
    )
    if descriptor is None:
        raise WorkerExecutionError("The validated worker description omitted the selected test")

    report_run_id = worker_provenance.run_id
    result_error = None
    if result.status is ResultStatus.EXECUTION_ERROR:
        result_error = TestError(
            error_type="WorkerExecutionError",
            message=(
                "The isolated worker returned execution_error; details are recorded in "
                "the host-generated worker provenance."
            ),
        )

    evidence: list[dict[str, object]] = [
        {
            "type": "worker_execution_provenance",
            "file_name": provenance_path.name,
            "record_sha256": worker_provenance.record_sha256,
            "result_sha256": worker_provenance.result_sha256,
            "backend_id": worker_provenance.backend_id,
            "backend_verified": worker_provenance.backend_verified,
            "enforced_controls": list(worker_provenance.enforced_controls),
        }
    ]
    for artifact in artifacts:
        reference = artifact.reference
        evidence.append(
            {
                "type": "published_artifact",
                "relative_path": reference.relative_path,
                "display_name": reference.display_name,
                "media_type": reference.media_type,
                "size_bytes": reference.size_bytes,
                "sha256": reference.sha256,
            }
        )

    test_result = TestResult(
        run_id=report_run_id,
        test=descriptor,
        status=result.status,
        started_at=worker_provenance.started_at,
        finished_at=worker_provenance.finished_at,
        measurements=result.measurements,
        sample_accounting=SampleAccounting(
            input=result.sample_accounting.input,
            evaluated=result.sample_accounting.evaluated,
            excluded=result.sample_accounting.excluded,
        ),
        evidence=evidence,
        limitations=[
            *result.limitations,
            "Executed through the experimental Linux rootless-Podman worker; this is not a production sandbox guarantee.",
        ],
        error=result_error,
    )

    counts = {status: int(result.status is status) for status in ResultStatus}
    return RunReport(
        run_id=report_run_id,
        project_id=manifest.project_id,
        project_name=manifest.name,
        started_at=worker_provenance.started_at,
        finished_at=worker_provenance.finished_at,
        provenance=build_provenance(manifest),
        summary=RunSummary(
            total=1,
            vulnerable=counts[ResultStatus.VULNERABLE],
            no_issue_observed=counts[ResultStatus.NO_ISSUE_OBSERVED],
            inconclusive=counts[ResultStatus.INCONCLUSIVE],
            unsupported=counts[ResultStatus.UNSUPPORTED],
            execution_error=counts[ResultStatus.EXECUTION_ERROR],
        ),
        results=[test_result],
    )



def _build_isolated_batch_run_report(
    manifest: ProjectManifest,
    records: list[_IsolatedBatchRecord],
) -> RunReport:
    """Build one parent report while preserving each independent worker run identity."""

    if len(records) < 2 or len(records) > MAX_ISOLATED_BATCH_TESTS:
        raise WorkerExecutionError(
            f"An isolated batch must contain between 2 and {MAX_ISOLATED_BATCH_TESTS} tests"
        )

    report_run_id = uuid4()
    selected_plugin_id = records[0].provenance.plugin_id
    test_results: list[TestResult] = []
    seen_tests: set[str] = set()
    seen_provenance_paths: set[Path] = set()

    for record in records:
        if record.test_id in seen_tests:
            raise WorkerExecutionError("An isolated batch cannot contain duplicate test IDs")
        seen_tests.add(record.test_id)

        normalized_path = record.provenance_path.resolve(strict=False)
        if normalized_path in seen_provenance_paths:
            raise WorkerExecutionError("Every isolated test must use a unique provenance path")
        seen_provenance_paths.add(normalized_path)

        worker_provenance = record.provenance
        if (
            worker_provenance.plugin_id != selected_plugin_id
            or worker_provenance.test_id != record.test_id
        ):
            raise WorkerExecutionError(
                "Worker provenance plugin/test identity did not match the batch entry"
            )
        if (
            worker_provenance.finished_at is None
            or worker_provenance.record_sha256 is None
        ):
            raise WorkerExecutionError("Every batch entry requires terminal, integrity-checked provenance")

        if worker_provenance.status == "succeeded":
            if record.description is None or record.result is None:
                raise WorkerExecutionError(
                    "A successful batch entry is missing its validated worker result"
                )
            single_report = _build_isolated_run_report(
                manifest,
                record.description,
                record.result,
                record.artifacts,
                worker_provenance,
                record.provenance_path,
            )
            single_result = single_report.results[0]
            evidence = [dict(item) for item in single_result.evidence]
            evidence[0]["worker_run_id"] = str(worker_provenance.run_id)
            test_results.append(
                TestResult(
                    run_id=report_run_id,
                    test=single_result.test,
                    status=single_result.status,
                    started_at=single_result.started_at,
                    finished_at=single_result.finished_at,
                    measurements=single_result.measurements,
                    sample_accounting=single_result.sample_accounting,
                    evidence=evidence,
                    limitations=single_result.limitations,
                    error=single_result.error,
                )
            )
            continue

        if worker_provenance.status not in {"failed", "cancelled", "timed_out"}:
            raise WorkerExecutionError(
                "A failed batch entry must have failed, cancelled or timed-out worker provenance"
            )

        # The plugin descriptor is untrusted and may never have been returned.
        # This clearly labelled host-created row records the failed attempt without
        # fabricating plugin metadata or claiming that a test result was produced.
        placeholder = TestDescriptor(
            test_id=record.test_id,
            version="0.0.0",
            name="Worker execution failed",
            category="worker_failure",
            description=(
                "Host-created placeholder: the worker did not return a validated test descriptor. "
                "See the linked host-generated provenance record."
            ),
        )
        failure_type = worker_provenance.failure_type or "WorkerExecutionError"
        failure_stage = worker_provenance.failure_stage or "unknown"
        test_results.append(
            TestResult(
                run_id=report_run_id,
                test=placeholder,
                status=ResultStatus.EXECUTION_ERROR,
                started_at=worker_provenance.started_at,
                finished_at=worker_provenance.finished_at,
                measurements={},
                sample_accounting=SampleAccounting(),
                evidence=[
                    {
                        "type": "worker_execution_provenance",
                        "file_name": record.provenance_path.name,
                        "record_sha256": worker_provenance.record_sha256,
                        "worker_run_id": str(worker_provenance.run_id),
                        "backend_id": worker_provenance.backend_id,
                        "backend_verified": worker_provenance.backend_verified,
                        "enforced_controls": list(worker_provenance.enforced_controls),
                        "failure_stage": failure_stage,
                        "failure_type": failure_type,
                    }
                ],
                limitations=[
                    "No validated plugin result was returned; this row records the host-observed worker failure."
                ],
                error=TestError(
                    error_type=failure_type,
                    message=(
                        f"Isolated worker failed during {failure_stage}; "
                        f"details are recorded in {record.provenance_path.name}."
                    ),
                ),
            )
        )

    counts = {status: 0 for status in ResultStatus}
    for item in test_results:
        counts[item.status] += 1

    return RunReport(
        run_id=report_run_id,
        project_id=manifest.project_id,
        project_name=manifest.name,
        started_at=min(record.provenance.started_at for record in records),
        finished_at=max(
            record.provenance.finished_at or record.provenance.started_at
            for record in records
        ),
        provenance=build_provenance(manifest),
        summary=RunSummary(
            total=len(test_results),
            vulnerable=counts[ResultStatus.VULNERABLE],
            no_issue_observed=counts[ResultStatus.NO_ISSUE_OBSERVED],
            inconclusive=counts[ResultStatus.INCONCLUSIVE],
            unsupported=counts[ResultStatus.UNSUPPORTED],
            execution_error=counts[ResultStatus.EXECUTION_ERROR],
        ),
        results=test_results,
    )


@plugins_app.command("list")
def list_plugins() -> None:
    """List installed plugin entry-point metadata without importing plugin code."""

    try:
        installed = discover_installed_plugins()
    except PluginLoadError as exc:
        _plugin_cli_error(exc)

    if not installed:
        typer.echo(f"No installed plugins found in entry-point group {PLUGIN_ENTRY_POINT_GROUP!r}.")
        return

    for plugin in installed:
        typer.echo(f"{plugin.plugin_id}")
        typer.echo(f"  Entry point: {plugin.entry_point}")
        typer.echo(f"  Distribution: {plugin.distribution}")
    typer.echo(f"Total: {len(installed)} installed plugin entry point(s)")
    typer.echo("Discovery reads package metadata only; no plugin code was imported.")


@plugins_app.command("validate")
def validate_plugins(
    config_path: Annotated[Path, typer.Argument(help="Explicit plugin allow-list JSON file.")],
) -> None:
    """Validate enabled plugin IDs and grants without importing plugin code."""

    try:
        config = validate_plugin_config(config_path)
    except PluginLoadError as exc:
        _plugin_cli_error(exc)

    typer.secho("Plugin configuration is valid.", fg=typer.colors.GREEN)
    if not config.enabled_plugins:
        typer.echo("No plugins are enabled.")
    for plugin in config.enabled_plugins:
        grants = ", ".join(item.value for item in plugin.granted_permissions) or "none"
        typer.echo(f"{plugin.plugin_id}: granted permissions = {grants}")
    typer.echo("Validation reads package metadata only; no plugin code was imported.")


@plugins_app.command("run-isolated")
def run_plugin_isolated(
    plugin_config: Annotated[
        Path,
        typer.Option(
            "--plugin-config",
            help="Explicit plugin allow-list; validation does not import plugin code.",
        ),
    ],
    plugin_id: Annotated[str, typer.Option("--plugin-id", help="Enabled plugin identifier.")],
    test_id: Annotated[
        str, typer.Option("--test-id", help="One namespaced plugin test identifier.")
    ],
    provenance_path: Annotated[
        Path,
        typer.Option(
            "--provenance", help="New absolute path for the host-generated provenance record."
        ),
    ],
    manifest_path: Annotated[
        Path,
        typer.Option("--project", help="Project manifest used for the recorded project name."),
    ] = Path("voxrigor.json"),
    report_output: Annotated[
        Path,
        typer.Option(
            "--output", help="Directory in which to write the standard JSON/HTML run report."
        ),
    ] = Path("runs"),
    worker_image: Annotated[
        str | None,
        typer.Option(
            "--worker-image",
            help="Immutable Podman image digest; defaults to VOXRIGOR_PODMAN_WORKER_IMAGE.",
        ),
    ] = None,
    input_files: Annotated[
        list[Path] | None,
        typer.Option("--input-file", help="Approved input file; repeat for multiple files."),
    ] = None,
    input_kind: Annotated[
        str,
        typer.Option(
            "--input-kind", help="Permission class for every supplied input: audio, file or model."
        ),
    ] = "audio",
    artifact_directory: Annotated[
        Path | None,
        typer.Option(
            "--artifact-directory", help="Explicit host destination; requires filesystem.write."
        ),
    ] = None,
    wall_time_seconds: Annotated[int, typer.Option("--wall-time-seconds", min=1, max=3600)] = 300,
    cpu_time_seconds: Annotated[int, typer.Option("--cpu-time-seconds", min=1, max=3600)] = 300,
    memory_mib: Annotated[int, typer.Option("--memory-mib", min=128, max=8192)] = 1024,
    process_count: Annotated[int, typer.Option("--process-count", min=1, max=64)] = 8,
    open_file_count: Annotated[int, typer.Option("--open-file-count", min=16, max=1024)] = 128,
    output_mib: Annotated[int, typer.Option("--output-mib", min=4, max=512)] = 64,
) -> None:
    """Run exactly one enabled plugin test inside the experimental Linux rootless-Podman worker.

    This command never imports third-party plugin code into the VoxRigor CLI process.
    It has no in-process or ordinary-subprocess fallback.
    """

    if not _is_supported_linux():
        _plugin_cli_error(
            "Isolated plugin execution is currently supported only on native Linux with rootless Podman."
        )
    if not provenance_path.is_absolute():
        _plugin_cli_error("--provenance must be an absolute path.")
    if provenance_path.exists() or provenance_path.is_symlink():
        _plugin_cli_error("--provenance must name a new, unused file path.")
    if not test_id.startswith(f"{plugin_id}."):
        _plugin_cli_error(f"--test-id must begin with '{plugin_id}.'.")

    selected_image = worker_image or os.environ.get("VOXRIGOR_PODMAN_WORKER_IMAGE")
    if not selected_image:
        _plugin_cli_error(
            "Supply --worker-image with an immutable image digest or set VOXRIGOR_PODMAN_WORKER_IMAGE."
        )

    try:
        config = validate_plugin_config(plugin_config)
        enabled = next(
            (item for item in config.enabled_plugins if item.plugin_id == plugin_id),
            None,
        )
        if enabled is None:
            raise PluginLoadError(
                f"Plugin {plugin_id!r} is not enabled in the supplied plugin allow-list."
            )

        grants = tuple(enabled.granted_permissions)
        grant_set = set(grants)
        if PluginPermission.NETWORK_LOOPBACK in grant_set:
            raise PodmanBackendError(
                "network.loopback is not supported by the initial rootless-Podman worker."
            )
        if artifact_directory is not None and PluginPermission.FILESYSTEM_WRITE not in grant_set:
            raise PodmanBackendError(
                "--artifact-directory requires the explicit filesystem.write grant."
            )
        if artifact_directory is None and PluginPermission.FILESYSTEM_WRITE in grant_set:
            raise PodmanBackendError(
                "filesystem.write requires --artifact-directory as an explicit host destination."
            )

        supplied_inputs = list(input_files or [])
        staged_inputs = _build_staged_inputs(supplied_inputs, media_kind=input_kind)
        required_input_grant = {
            "audio": PluginPermission.AUDIO_READ,
            "file": PluginPermission.FILESYSTEM_READ,
            "model": PluginPermission.MODEL_LOAD,
        }[input_kind]
        if staged_inputs and required_input_grant not in grant_set:
            raise PodmanBackendError(
                f"--input-kind {input_kind!r} requires the {required_input_grant.value!r} grant."
            )

        manifest = load_manifest(manifest_path)
        policy = IsolationPolicy(
            wall_time_seconds=wall_time_seconds,
            cpu_time_seconds=cpu_time_seconds,
            memory_bytes=memory_mib * 1024 * 1024,
            process_count=process_count,
            open_file_count=open_file_count,
            output_bytes=output_mib * 1024 * 1024,
        )
        backend = RootlessPodmanBackend(worker_image=selected_image)
        spec = WorkerExecutionSpec(
            plugin_id=plugin_id,
            test_id=test_id,
            project_name=manifest.name,
            granted_permissions=grants,
            staged_inputs=staged_inputs,
            policy=policy,
            artifact_directory=artifact_directory,
        )
        description, result, artifacts = execute_isolated_plugin_test(
            backend,
            spec,
            provenance_path=provenance_path,
        )
        worker_provenance = load_worker_execution_provenance(provenance_path)
        run_report = _build_isolated_run_report(
            manifest,
            description,
            result,
            artifacts,
            worker_provenance,
            provenance_path,
        )
        report_directory = write_report(run_report, report_output)
    except (
        ManifestError,
        PluginLoadError,
        PodmanBackendError,
        ReportError,
        WorkerExecutionError,
        WorkerProvenanceError,
        OSError,
        ValueError,
        TimeoutError,
    ) as exc:
        _plugin_cli_error(exc)

    typer.secho("Isolated plugin execution completed.", fg=typer.colors.GREEN)
    typer.echo(f"Plugin: {description.metadata.plugin_id} — {description.metadata.name}")
    typer.echo(f"Test: {result.test_id}")
    typer.echo(f"Status: {result.status.value}")
    typer.echo(
        "Samples: "
        f"input={result.sample_accounting.input}, "
        f"evaluated={result.sample_accounting.evaluated}, "
        f"excluded={result.sample_accounting.excluded}"
    )
    typer.echo("Measurements:")
    typer.echo(result.model_dump_json(indent=2))
    typer.echo(f"Provenance: {provenance_path}")
    typer.echo(f"Report JSON: {report_directory / 'report.json'}")
    typer.echo(f"Report HTML: {report_directory / 'report.html'}")
    for artifact in artifacts:
        typer.echo(f"Artifact: {artifact.path} (sha256={artifact.reference.sha256})")
    typer.echo(
        "Security boundary: experimental Linux rootless Podman only; "
        "no in-process fallback and no production sandbox guarantee."
    )


@plugins_app.command("run-isolated-batch")
def run_plugin_isolated_batch(
    plugin_config: Annotated[
        Path,
        typer.Option(
            "--plugin-config",
            help="Explicit plugin allow-list; validation does not import plugin code.",
        ),
    ],
    plugin_id: Annotated[str, typer.Option("--plugin-id", help="Enabled plugin identifier.")],
    test_ids: Annotated[
        list[str],
        typer.Option(
            "--test-id",
            help="Namespaced test identifier; repeat for each test in the batch (2–16 tests).",
        ),
    ],
    provenance_paths: Annotated[
        list[Path],
        typer.Option(
            "--provenance",
            help="New absolute provenance path; repeat once per --test-id, in the same order.",
        ),
    ],
    manifest_path: Annotated[
        Path,
        typer.Option("--project", help="Project manifest used for the recorded project name."),
    ] = Path("voxrigor.json"),
    report_output: Annotated[
        Path,
        typer.Option(
            "--output", help="Directory in which to write the aggregate JSON/HTML run report."
        ),
    ] = Path("runs"),
    worker_image: Annotated[
        str | None,
        typer.Option(
            "--worker-image",
            help="Immutable Podman image digest; defaults to VOXRIGOR_PODMAN_WORKER_IMAGE.",
        ),
    ] = None,
    input_files: Annotated[
        list[Path] | None,
        typer.Option("--input-file", help="Approved input file; repeat for multiple files."),
    ] = None,
    input_kind: Annotated[
        str,
        typer.Option(
            "--input-kind", help="Permission class for every supplied input: audio, file or model."
        ),
    ] = "audio",
    artifact_directory: Annotated[
        Path | None,
        typer.Option(
            "--artifact-directory", help="Explicit host destination; requires filesystem.write."
        ),
    ] = None,
    wall_time_seconds: Annotated[int, typer.Option("--wall-time-seconds", min=1, max=3600)] = 300,
    cpu_time_seconds: Annotated[int, typer.Option("--cpu-time-seconds", min=1, max=3600)] = 300,
    memory_mib: Annotated[int, typer.Option("--memory-mib", min=128, max=8192)] = 1024,
    process_count: Annotated[int, typer.Option("--process-count", min=1, max=64)] = 8,
    open_file_count: Annotated[int, typer.Option("--open-file-count", min=16, max=1024)] = 128,
    output_mib: Annotated[int, typer.Option("--output-mib", min=4, max=512)] = 64,
) -> None:
    """Run 2–16 selected tests sequentially in fresh experimental Linux rootless-Podman workers.

    Each selected test gets an independent worker, provenance file and artifact
    transaction. A parent report links the individual worker run IDs. The command
    never imports third-party plugin code into the CLI process and has no
    in-process or ordinary-subprocess fallback. Worker failures are recorded as
    host-created execution_error rows and do not prevent later selected tests
    from being attempted.
    """

    if not _is_supported_linux():
        _plugin_cli_error(
            "Isolated plugin execution is currently supported only on native Linux with rootless Podman."
        )
    if not 2 <= len(test_ids) <= MAX_ISOLATED_BATCH_TESTS:
        _plugin_cli_error(
            f"Select between 2 and {MAX_ISOLATED_BATCH_TESTS} test IDs for an isolated batch."
        )
    if len(provenance_paths) != len(test_ids):
        _plugin_cli_error(
            "Supply exactly one --provenance path for each --test-id, in the same order."
        )
    if len(set(test_ids)) != len(test_ids):
        _plugin_cli_error("An isolated batch cannot contain duplicate --test-id values.")
    for selected_test_id in test_ids:
        if not selected_test_id.startswith(f"{plugin_id}."):
            _plugin_cli_error(
                f"Every --test-id must begin with '{plugin_id}.'."
            )

    normalized_provenance_paths: set[Path] = set()
    for provenance_path in provenance_paths:
        if not provenance_path.is_absolute():
            _plugin_cli_error("Every --provenance path must be absolute.")
        if provenance_path.exists() or provenance_path.is_symlink():
            _plugin_cli_error(
                f"Provenance path must be new and unused: {provenance_path}"
            )
        normalized_path = provenance_path.resolve(strict=False)
        if normalized_path in normalized_provenance_paths:
            _plugin_cli_error("Every batch test must use a distinct --provenance path.")
        normalized_provenance_paths.add(normalized_path)

    selected_image = worker_image or os.environ.get("VOXRIGOR_PODMAN_WORKER_IMAGE")
    if not selected_image:
        _plugin_cli_error(
            "Supply --worker-image with an immutable image digest or set VOXRIGOR_PODMAN_WORKER_IMAGE."
        )

    try:
        config = validate_plugin_config(plugin_config)
        enabled = next(
            (item for item in config.enabled_plugins if item.plugin_id == plugin_id),
            None,
        )
        if enabled is None:
            raise PluginLoadError(
                f"Plugin {plugin_id!r} is not enabled in the supplied plugin allow-list."
            )

        grants = tuple(enabled.granted_permissions)
        grant_set = set(grants)
        if PluginPermission.NETWORK_LOOPBACK in grant_set:
            raise PodmanBackendError(
                "network.loopback is not supported by the initial rootless-Podman worker."
            )
        if artifact_directory is not None and PluginPermission.FILESYSTEM_WRITE not in grant_set:
            raise PodmanBackendError(
                "--artifact-directory requires the explicit filesystem.write grant."
            )
        if artifact_directory is None and PluginPermission.FILESYSTEM_WRITE in grant_set:
            raise PodmanBackendError(
                "filesystem.write requires --artifact-directory as an explicit host destination."
            )

        supplied_inputs = list(input_files or [])
        staged_inputs = _build_staged_inputs(supplied_inputs, media_kind=input_kind)
        required_input_grant = {
            "audio": PluginPermission.AUDIO_READ,
            "file": PluginPermission.FILESYSTEM_READ,
            "model": PluginPermission.MODEL_LOAD,
        }[input_kind]
        if staged_inputs and required_input_grant not in grant_set:
            raise PodmanBackendError(
                f"--input-kind {input_kind!r} requires the {required_input_grant.value!r} grant."
            )

        manifest = load_manifest(manifest_path)
        policy = IsolationPolicy(
            wall_time_seconds=wall_time_seconds,
            cpu_time_seconds=cpu_time_seconds,
            memory_bytes=memory_mib * 1024 * 1024,
            process_count=process_count,
            open_file_count=open_file_count,
            output_bytes=output_mib * 1024 * 1024,
        )
        backend = RootlessPodmanBackend(worker_image=selected_image)
        records: list[_IsolatedBatchRecord] = []

        for selected_test_id, selected_provenance_path in zip(
            test_ids,
            provenance_paths,
            strict=True,
        ):
            spec = WorkerExecutionSpec(
                plugin_id=plugin_id,
                test_id=selected_test_id,
                project_name=manifest.name,
                granted_permissions=grants,
                staged_inputs=staged_inputs,
                policy=policy,
                artifact_directory=artifact_directory,
            )
            try:
                description, result, artifacts = execute_isolated_plugin_test(
                    backend,
                    spec,
                    provenance_path=selected_provenance_path,
                )
            except (
                PodmanBackendError,
                WorkerExecutionError,
                OSError,
                ValueError,
                TimeoutError,
            ) as worker_error:
                if selected_provenance_path.is_symlink() or not selected_provenance_path.exists():
                    raise
                failed_provenance = load_worker_execution_provenance(selected_provenance_path)
                if (
                    failed_provenance.plugin_id != plugin_id
                    or failed_provenance.test_id != selected_test_id
                    or failed_provenance.status not in {"failed", "cancelled", "timed_out"}
                ):
                    raise WorkerExecutionError(
                        f"Test {selected_test_id!r} failed without a matching terminal provenance record"
                    ) from worker_error
                records.append(
                    _IsolatedBatchRecord(
                        test_id=selected_test_id,
                        provenance_path=selected_provenance_path,
                        provenance=failed_provenance,
                    )
                )
                continue

            worker_provenance = load_worker_execution_provenance(selected_provenance_path)
            records.append(
                _IsolatedBatchRecord(
                    test_id=selected_test_id,
                    provenance_path=selected_provenance_path,
                    provenance=worker_provenance,
                    description=description,
                    result=result,
                    artifacts=artifacts,
                )
            )

        run_report = _build_isolated_batch_run_report(manifest, records)
        report_directory = write_report(run_report, report_output)
    except (
        ManifestError,
        PluginLoadError,
        PodmanBackendError,
        ReportError,
        WorkerExecutionError,
        WorkerProvenanceError,
        OSError,
        ValueError,
        TimeoutError,
    ) as exc:
        _plugin_cli_error(exc)

    execution_errors = run_report.summary.execution_error
    typer.echo("Isolated plugin batch report created.")
    typer.echo(f"Plugin: {plugin_id}")
    typer.echo(f"Tests attempted: {len(records)}")
    typer.echo(f"Execution-error rows: {execution_errors}")
    for record, result_row in zip(records, run_report.results, strict=True):
        typer.echo(f"Test: {record.test_id} — {result_row.status.value}")
        typer.echo(f"Provenance: {record.provenance_path}")
        for artifact in record.artifacts:
            typer.echo(f"Artifact: {artifact.path} (sha256={artifact.reference.sha256})")
    typer.echo(f"Run ID: {run_report.run_id}")
    typer.echo(f"Report JSON: {report_directory / 'report.json'}")
    typer.echo(f"Report HTML: {report_directory / 'report.html'}")
    typer.echo(
        "Security boundary: experimental Linux rootless Podman only; "
        "each test uses a fresh worker, no in-process fallback, and no production sandbox guarantee."
    )
    if execution_errors:
        typer.secho(
            "One or more isolated worker tests failed; see the aggregate report and per-test provenance.",
            fg=typer.colors.RED,
            err=True,
        )
        raise typer.Exit(code=1)
    typer.secho("All isolated plugin tests completed.", fg=typer.colors.GREEN)
