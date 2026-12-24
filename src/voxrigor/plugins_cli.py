"""CLI commands for explicit third-party plugin discovery and execution."""

from __future__ import annotations

import hashlib
import os
import stat
import sys
from pathlib import Path
from typing import Annotated, NoReturn

import typer

from voxrigor.errors import ManifestError
from voxrigor.manifest import load_manifest
from voxrigor.plugin_worker.isolation import IsolationPolicy
from voxrigor.plugin_worker.podman import (
    HostStagedInput,
    PodmanBackendError,
    RootlessPodmanBackend,
    WorkerExecutionError,
    WorkerExecutionSpec,
    execute_isolated_plugin_test,
)
from voxrigor.plugin_worker.protocol import MAX_WORKER_INPUTS, StagedInputReference
from voxrigor.plugin_worker.provenance import WorkerProvenanceError
from voxrigor.plugins import (
    PLUGIN_ENTRY_POINT_GROUP,
    PluginLoadError,
    PluginPermission,
    discover_installed_plugins,
    validate_plugin_config,
)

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
    test_id: Annotated[str, typer.Option("--test-id", help="One namespaced plugin test identifier.")],
    provenance_path: Annotated[
        Path,
        typer.Option("--provenance", help="New absolute path for the host-generated provenance record."),
    ],
    manifest_path: Annotated[
        Path,
        typer.Option("--project", help="Project manifest used for the recorded project name."),
    ] = Path("voxrigor.json"),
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
        typer.Option("--input-kind", help="Permission class for every supplied input: audio, file or model."),
    ] = "audio",
    artifact_directory: Annotated[
        Path | None,
        typer.Option("--artifact-directory", help="Explicit host destination; requires filesystem.write."),
    ] = None,
    wall_time_seconds: Annotated[
        int, typer.Option("--wall-time-seconds", min=1, max=3600)
    ] = 300,
    cpu_time_seconds: Annotated[
        int, typer.Option("--cpu-time-seconds", min=1, max=3600)
    ] = 300,
    memory_mib: Annotated[
        int, typer.Option("--memory-mib", min=128, max=8192)
    ] = 1024,
    process_count: Annotated[
        int, typer.Option("--process-count", min=1, max=64)
    ] = 8,
    open_file_count: Annotated[
        int, typer.Option("--open-file-count", min=16, max=1024)
    ] = 128,
    output_mib: Annotated[
        int, typer.Option("--output-mib", min=4, max=512)
    ] = 64,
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
    except (
        ManifestError,
        PluginLoadError,
        PodmanBackendError,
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
    for artifact in artifacts:
        typer.echo(f"Artifact: {artifact.path} (sha256={artifact.reference.sha256})")
    typer.echo(
        "Security boundary: experimental Linux rootless Podman only; "
        "no in-process fallback and no production sandbox guarantee."
    )
