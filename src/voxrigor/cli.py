"""Command-line interface for the VoxRigor Phase 1 core."""

from __future__ import annotations

import json
import os
from datetime import date
from pathlib import Path
from typing import Annotated, NoReturn

import typer
from pydantic import ValidationError

from voxrigor import __version__
from voxrigor.benchmarking.asvspoof5 import evaluate_asvspoof5_track1
from voxrigor.benchmarking.asvspoof2021 import import_asvspoof2021_cm
from voxrigor.benchmarking.asvspoof2021_c012 import (
    ASVspoofC012CostModel,
    build_decomposed_c012_provenance,
    generate_asvspoof2021_decomposed_c012,
    import_asvspoof2021_asv_scores,
    validate_generated_c012_binding,
)
from voxrigor.benchmarking.asvspoof2021_decomposed import (
    ASVspoofDecomposedC012Provenance,
    evaluate_asvspoof2021_decomposed,
)
from voxrigor.benchmarking.asvspoof2021_tdcf import (
    ASVspoofC012Provenance,
    evaluate_asvspoof2021_min_tdcf,
)
from voxrigor.benchmarking.dataset import load_score_dataset, sha256_file
from voxrigor.benchmarking.errors import BenchmarkError, DatasetManifestError, ScoreFileError
from voxrigor.benchmarking.models import (
    BenchmarkTask,
    DatasetManifest,
    ScoreDirection,
    ThresholdSource,
)
from voxrigor.benchmarking.reporting import load_benchmark_report
from voxrigor.benchmarking.runner import run_benchmark
from voxrigor.biometrics.cli import models_app
from voxrigor.biometrics.conditions_cli import audio_app
from voxrigor.errors import ManifestError, ProjectExistsError, ReportError, TestNotFoundError
from voxrigor.manifest import DEFAULT_MANIFEST, create_manifest, load_manifest
from voxrigor.plugins import load_enabled_plugins
from voxrigor.plugins_cli import plugins_app
from voxrigor.protocol.cli import protocol_app
from voxrigor.reporting import load_report, write_report
from voxrigor.research.cli import research_app
from voxrigor.testing import TestRunner, build_default_registry

DEFAULT_PROJECT_PATH = Path(".")
DEFAULT_MANIFEST_PATH = Path(DEFAULT_MANIFEST)
DEFAULT_RUN_OUTPUT = Path("runs")

app = typer.Typer(
    name="voxrigor",
    help="Reproducible security research for voice-authentication systems.",
    no_args_is_help=True,
    add_completion=False,
)
benchmark_app = typer.Typer(
    name="benchmark",
    help="Offline evaluation of precomputed ASV/PAD score-trial files.",
    no_args_is_help=True,
    add_completion=False,
)
app.add_typer(benchmark_app, name="benchmark")
app.add_typer(models_app, name="models")
app.add_typer(audio_app, name="audio")
app.add_typer(protocol_app, name="protocol")
app.add_typer(research_app, name="research")
app.add_typer(plugins_app, name="plugins")


def _handle_error(error: Exception) -> NoReturn:
    typer.secho(f"Error: {error}", fg=typer.colors.RED, err=True)
    raise typer.Exit(code=2) from error


@app.callback()
def main() -> None:
    """VoxRigor core commands. Phase 1 supports offline diagnostics only."""


@app.command()
def version() -> None:
    """Display the installed framework version."""

    typer.echo(f"VoxRigor {__version__}")


@app.command()
def init(
    path: Annotated[
        Path, typer.Argument(help="Directory in which to create the project.")
    ] = DEFAULT_PROJECT_PATH,
    name: Annotated[
        str, typer.Option("--name", help="Human-readable project name.")
    ] = "VoxRigor Research",
    description: Annotated[
        str, typer.Option("--description", help="Optional project description.")
    ] = "",
) -> None:
    """Create a new offline project manifest."""

    manifest_path = path / DEFAULT_MANIFEST
    try:
        manifest = create_manifest(manifest_path, name=name, description=description)
    except (ProjectExistsError, ValidationError, OSError) as exc:
        _handle_error(exc)
    typer.secho(f"Created project manifest: {manifest_path}", fg=typer.colors.GREEN)
    typer.echo(f"Project ID: {manifest.project_id}")
    typer.echo("Mode: offline (network target testing is not available in this version)")


@app.command()
def validate(
    manifest_path: Annotated[
        Path, typer.Argument(help="Path to voxrigor.json.")
    ] = DEFAULT_MANIFEST_PATH,
) -> None:
    """Validate a project manifest."""

    try:
        manifest = load_manifest(manifest_path)
    except ManifestError as exc:
        _handle_error(exc)
    typer.secho("Manifest is valid.", fg=typer.colors.GREEN)
    typer.echo(f"Name: {manifest.name}")
    typer.echo(f"Project ID: {manifest.project_id}")
    typer.echo(f"Schema: {manifest.schema_version}")
    typer.echo(f"Scope: {manifest.scope.mode}")


@app.command("tests")
def list_tests(
    plugin_config: Annotated[
        Path | None,
        typer.Option(
            "--plugin-config",
            help="Explicit allow-list for third-party plugins; loading executes their code in-process.",
        ),
    ] = None,
) -> None:
    """List built-in tests and, optionally, tests from explicitly enabled plugins."""

    registry = build_default_registry()
    try:
        if plugin_config is not None:
            load_enabled_plugins(plugin_config, registry)
    except ValueError as exc:
        _handle_error(exc)
    descriptors = registry.list()
    for descriptor in descriptors:
        typer.echo(f"{descriptor.test_id} [{descriptor.version}] — {descriptor.name}")
        typer.echo(f"  Category: {descriptor.category}")
        typer.echo(f"  {descriptor.description}")
    typer.echo(f"Total: {len(descriptors)} test(s)")
    if plugin_config is not None:
        typer.echo("Third-party plugin code was imported in-process; no sandbox is provided.")


@app.command()
def run(
    manifest_path: Annotated[
        Path, typer.Option("--project", help="Project manifest path.")
    ] = DEFAULT_MANIFEST_PATH,
    output: Annotated[
        Path, typer.Option("--output", help="Directory for local run artifacts.")
    ] = DEFAULT_RUN_OUTPUT,
    test_id: Annotated[
        list[str] | None,
        typer.Option("--test-id", help="Test identifier; repeat to select multiple."),
    ] = None,
    seed: Annotated[
        int | None,
        typer.Option("--seed", min=0, help="Optional experiment seed recorded in provenance."),
    ] = None,
    plugin_config: Annotated[
        Path | None,
        typer.Option(
            "--plugin-config",
            help="Explicit allow-list for third-party plugins; loading executes their code in-process.",
        ),
    ] = None,
) -> None:
    """Execute built-in tests and explicitly enabled plugins, then save a local report."""

    try:
        manifest = load_manifest(manifest_path)
        registry = build_default_registry()
        if plugin_config is not None:
            load_enabled_plugins(plugin_config, registry)
        report = TestRunner(registry).run(
            manifest=manifest,
            test_ids=test_id,
            random_seed=seed,
        )
        run_dir = write_report(report, output)
    except (ManifestError, TestNotFoundError, ReportError, OSError, ValueError) as exc:
        _handle_error(exc)
    typer.secho("Run completed.", fg=typer.colors.GREEN)
    typer.echo(f"Run ID: {report.run_id}")
    typer.echo(f"Results: {report.summary.total}")
    typer.echo(f"Inconclusive: {report.summary.inconclusive}")
    typer.echo(f"Report: {run_dir / 'report.html'}")
    if plugin_config is not None:
        typer.echo("Third-party plugin code ran in-process with the current user's OS permissions.")
        typer.echo("Plugin permission labels are declarations only; no sandbox is provided.")
    typer.echo("Note: the built-in runtime test is diagnostic only, not a security assessment.")


@app.command()
def report(
    report_path: Annotated[Path, typer.Argument(help="Path to a VoxRigor report.json.")],
) -> None:
    """Validate and summarize an existing JSON run report."""

    try:
        loaded = load_report(report_path)
    except ReportError as exc:
        _handle_error(exc)
    typer.echo(f"Run ID: {loaded.run_id}")
    typer.echo(f"Project: {loaded.project_name}")
    typer.echo(f"Tests: {loaded.summary.total}")
    typer.echo(json.dumps(loaded.summary.model_dump(), indent=2))


@benchmark_app.command("init")
def benchmark_init(
    scores_file: Annotated[
        Path, typer.Argument(help="CSV containing trial_id,label,score columns.")
    ],
    manifest_path: Annotated[
        Path | None, typer.Option("--manifest", help="Output dataset manifest JSON path.")
    ] = None,
    task: Annotated[
        BenchmarkTask, typer.Option("--task", help="Benchmark task: asv or pad.")
    ] = BenchmarkTask.ASV,
    dataset_id: Annotated[str, typer.Option("--dataset-id")] = "local-dataset",
    dataset_name: Annotated[str, typer.Option("--dataset-name")] = "Local score dataset",
    dataset_version: Annotated[str, typer.Option("--dataset-version")] = "1.0",
    protocol_id: Annotated[str, typer.Option("--protocol-id")] = "user-defined",
    evaluation_split: Annotated[str, typer.Option("--evaluation-split")] = "all",
    score_direction: Annotated[
        ScoreDirection, typer.Option("--score-direction")
    ] = ScoreDirection.HIGHER_IS_GENUINE,
    threshold: Annotated[
        float | None,
        typer.Option("--threshold", help="Operating threshold in the original score scale."),
    ] = None,
    threshold_source: Annotated[
        ThresholdSource, typer.Option("--threshold-source")
    ] = ThresholdSource.NOT_PROVIDED,
    threshold_selection_split: Annotated[
        str | None, typer.Option("--threshold-selection-split")
    ] = None,
    source_url: Annotated[str | None, typer.Option("--source-url")] = None,
    license_name: Annotated[str, typer.Option("--license")] = "unspecified",
    citation: Annotated[str | None, typer.Option("--citation")] = None,
    access_date: Annotated[
        str | None, typer.Option("--access-date", help="Dataset access date (YYYY-MM-DD).")
    ] = None,
) -> None:
    """Create and validate a dataset manifest for a precomputed score CSV."""

    if not scores_file.is_file():
        _handle_error(ScoreFileError("Score CSV does not exist"))
    if task is BenchmarkTask.PAD and threshold is None:
        _handle_error(
            DatasetManifestError(
                "PAD benchmark init requires a predeclared operating_threshold "
                "(--threshold); use the ASVspoof min-tDCF command for threshold-free "
                "challenge evaluation"
            )
        )
    # Keep the manifest beside its score CSV by default so the relative
    # manifest path works across Windows drive letters as well as POSIX paths.
    manifest_path = manifest_path or scores_file.with_name("benchmark.json")
    if manifest_path.exists():
        _handle_error(DatasetManifestError("Refusing to overwrite an existing dataset manifest"))

    created_manifest = False
    try:
        manifest_path.parent.mkdir(parents=True, exist_ok=True)
        relative_score_path = Path(
            os.path.relpath(scores_file.resolve(), manifest_path.parent.resolve())
        ).as_posix()
        manifest = DatasetManifest(
            dataset_id=dataset_id,
            dataset_name=dataset_name,
            dataset_version=dataset_version,
            task=task,
            protocol_id=protocol_id,
            score_file=relative_score_path,
            score_file_sha256=sha256_file(scores_file.resolve()),
            evaluation_split=evaluation_split,
            score_direction=score_direction,
            operating_threshold=threshold,
            threshold_source=threshold_source,
            threshold_selection_split=threshold_selection_split,
            source_url=source_url,
            license_name=license_name,
            citation=citation,
            access_date=date.fromisoformat(access_date) if access_date else None,
        )
        content = manifest.model_dump_json(indent=2) + "\n"
        with manifest_path.open("x", encoding="utf-8", newline="\n") as handle:
            created_manifest = True
            handle.write(content)
        dataset = load_score_dataset(manifest_path)
    except (BenchmarkError, OSError, ValueError) as exc:
        if created_manifest:
            manifest_path.unlink(missing_ok=True)
        _handle_error(exc)
    typer.secho("Dataset manifest created and score CSV validated.", fg=typer.colors.GREEN)
    typer.echo(f"Manifest: {manifest_path}")
    typer.echo(f"Dataset: {manifest.dataset_name} ({manifest.dataset_id})")
    typer.echo(f"Task: {manifest.task.value.upper()}")
    typer.echo(f"Evaluation trials: {len(dataset.records)} / {dataset.input_rows}")
    typer.echo(f"Labels: {json.dumps(dataset.label_counts, sort_keys=True)}")


@benchmark_app.command("import-asvspoof2021-cm")
def benchmark_import_asvspoof2021_cm(
    protocol_file: Annotated[
        Path, typer.Argument(help="Local ASVspoof 2021 CM trial_metadata.txt file.")
    ],
    score_file: Annotated[Path, typer.Argument(help="Local two-column ASVspoof CM score file.")],
    score_direction: Annotated[
        ScoreDirection,
        typer.Option(
            "--score-direction",
            help="Required score orientation: higher_is_genuine or lower_is_genuine.",
        ),
    ],
    threshold: Annotated[
        float | None,
        typer.Option(
            "--threshold",
            help="Optional predeclared CM threshold; needed only for generic PAD operating-point metrics.",
        ),
    ] = None,
    track: Annotated[
        str, typer.Option("--track", help="ASVspoof 2021 countermeasure track: LA, PA or DF.")
    ] = "LA",
    subset: Annotated[
        str, typer.Option("--subset", help="Protocol subset to evaluate, for example eval.")
    ] = "eval",
    threshold_selection_split: Annotated[
        str | None,
        typer.Option(
            "--threshold-selection-split",
            help="Optional non-evaluation protocol split used to select the threshold.",
        ),
    ] = None,
    output_dir: Annotated[
        Path,
        typer.Option(
            "--output-dir", help="New or empty destination directory for normalized files."
        ),
    ] = Path("asvspoof2021-import"),
    access_date: Annotated[
        date | None,
        typer.Option(
            "--access-date",
            help="Date the operator obtained/accessed these local files (YYYY-MM-DD); not inferred.",
        ),
    ] = None,
) -> None:
    """Import an operator-supplied ASVspoof 2021 CM protocol and score file."""

    try:
        result = import_asvspoof2021_cm(
            protocol_file,
            score_file,
            output_dir,
            track=track,
            subset=subset,
            operating_threshold=threshold,
            score_direction=score_direction,
            threshold_selection_split=threshold_selection_split,
            access_date=access_date,
        )
    except (BenchmarkError, OSError, ValueError) as exc:
        _handle_error(exc)

    typer.secho("ASVspoof 2021 CM import validated.", fg=typer.colors.GREEN)
    typer.echo(f"Track: {result.track}")
    typer.echo(f"Subset: {result.subset}")
    typer.echo(f"Score direction: {result.score_direction.value}")
    typer.echo(
        "Threshold: not supplied (threshold-free min t-DCF path)"
        if threshold is None
        else f"Threshold: {threshold}"
    )
    typer.echo(f"Trials matched: {result.input_trials}")
    typer.echo(f"Selected evaluation trials: {result.selected_trials}")
    typer.echo(f"Labels: {json.dumps(result.label_counts, sort_keys=True)}")
    typer.echo(f"Score SHA-256: {result.score_file_sha256}")
    typer.echo(f"Scores: {result.score_path}")
    typer.echo(f"Manifest: {result.manifest_path}")
    typer.echo(
        "Rights note: this importer does not verify dataset access, use, consent or redistribution terms."
    )


@benchmark_app.command("asvspoof2021-min-tdcf")
def benchmark_asvspoof2021_min_tdcf(
    manifest_path: Annotated[
        Path, typer.Argument(help="Imported ASVspoof LA/PA benchmark.json manifest.")
    ],
    provenance_path: Annotated[
        Path, typer.Argument(help="C012 provenance JSON matching the pinned schema.")
    ],
    coefficient_artifact: Annotated[
        Path, typer.Argument(help="Original coefficient artifact whose SHA-256 is recorded.")
    ],
    output: Annotated[
        Path | None,
        typer.Option("--output", help="Optional JSON report path; omitted writes JSON to stdout."),
    ] = None,
) -> None:
    """Compute pooled ASVspoof 2021 LA/PA normalized min t-DCF from supplied C012 values."""

    try:
        dataset = load_score_dataset(manifest_path)
        provenance = ASVspoofC012Provenance.model_validate_json(
            provenance_path.read_text(encoding="utf-8")
        )
        artifact_sha256 = sha256_file(coefficient_artifact)
        if artifact_sha256 != provenance.coefficient_artifact_sha256:
            raise ScoreFileError(
                "Coefficient artifact SHA-256 does not match its provenance manifest"
            )
        metrics = evaluate_asvspoof2021_min_tdcf(dataset, provenance)
        report = {
            **metrics,
            "dataset": {
                "dataset_id": dataset.manifest.dataset_id,
                "protocol_id": dataset.manifest.protocol_id,
                "evaluation_split": dataset.manifest.evaluation_split,
                "score_direction": dataset.manifest.score_direction.value,
                "score_file_sha256": dataset.score_file_sha256,
                "manifest_sha256": dataset.manifest_sha256,
                "input_rows": dataset.input_rows,
                "evaluated_rows": len(dataset.records),
                "label_counts": dataset.label_counts,
            },
            "provenance": {
                **provenance.model_dump(mode="json"),
                "coefficient_artifact_verified_sha256": artifact_sha256,
                "provenance_file_sha256": sha256_file(provenance_path),
            },
        }
        serialized = json.dumps(report, indent=2, sort_keys=True) + "\n"
        if output is None:
            typer.echo(serialized, nl=False)
        else:
            output.parent.mkdir(parents=True, exist_ok=True)
            with output.open("x", encoding="utf-8", newline="\n") as handle:
                handle.write(serialized)
            typer.secho(
                f"ASVspoof pooled min t-DCF report written: {output}", fg=typer.colors.GREEN
            )
    except (BenchmarkError, OSError, ValueError) as exc:
        _handle_error(exc)


@benchmark_app.command("asvspoof2021-build-c012")
def benchmark_asvspoof2021_build_c012(
    asv_protocol_file: Annotated[
        Path, typer.Argument(help="Local ASVspoof 2021 ASV trial_metadata.txt file.")
    ],
    asv_score_file: Annotated[
        Path,
        typer.Argument(help="Local three-column ASV score file: ASV speaker, trial ID, score."),
    ],
    cm_manifest_path: Annotated[
        Path, typer.Argument(help="Imported CM benchmark.json for the matching track and subset.")
    ],
    score_direction: Annotated[
        ScoreDirection,
        typer.Option(
            "--score-direction",
            help="Required ASV score orientation: higher_is_genuine or lower_is_genuine.",
        ),
    ],
    track: Annotated[
        str, typer.Option("--track", help="ASVspoof 2021 ASV track: LA or PA.")
    ] = "LA",
    subset: Annotated[
        str, typer.Option("--subset", help="ASV protocol subset: eval or progress.")
    ] = "eval",
    output_dir: Annotated[
        Path,
        typer.Option("--output-dir", help="New output folder for C012 artifact and provenance."),
    ] = Path("asvspoof2021-c012"),
) -> None:
    """Recompute condition-specific C012 from ASV scores and bind it to a CM import."""

    artifact_path = output_dir / "asvspoof2021-decomposed-c012.json"
    provenance_path = output_dir / "asvspoof2021-decomposed-c012-provenance.json"
    try:
        cm_dataset = load_score_dataset(cm_manifest_path)
        asv_dataset = import_asvspoof2021_asv_scores(
            asv_protocol_file,
            asv_score_file,
            track=track,
            subset=subset,
            score_direction=score_direction,
        )
        artifact = generate_asvspoof2021_decomposed_c012(
            asv_dataset,
            cost_model=ASVspoofC012CostModel(),
        )
        output_dir.mkdir(parents=True, exist_ok=True)
        if artifact_path.exists() or provenance_path.exists():
            raise ScoreFileError(
                "Refusing to overwrite an existing C012 artifact or provenance file"
            )
        artifact_text = (
            json.dumps(artifact.model_dump(mode="json"), indent=2, sort_keys=True) + "\n"
        )
        try:
            with artifact_path.open("x", encoding="utf-8", newline="\n") as handle:
                handle.write(artifact_text)
            provenance = build_decomposed_c012_provenance(
                artifact_path,
                cm_dataset,
                artifact,
            )
            provenance_text = (
                json.dumps(provenance.model_dump(mode="json"), indent=2, sort_keys=True) + "\n"
            )
            with provenance_path.open("x", encoding="utf-8", newline="\n") as handle:
                handle.write(provenance_text)
        except (BenchmarkError, OSError, ValueError):
            artifact_path.unlink(missing_ok=True)
            provenance_path.unlink(missing_ok=True)
            raise
    except (BenchmarkError, OSError, ValueError) as exc:
        _handle_error(exc)

    computed = sum(cell.status == "computed" for cell in artifact.cells)
    missing = sum(cell.status == "missing_class" for cell in artifact.cells)
    invalid = sum(cell.status == "invalid_coefficients" for cell in artifact.cells)
    typer.secho("ASVspoof 2021 C012 recomputation complete.", fg=typer.colors.GREEN)
    typer.echo(f"Track / subset: {artifact.track} / {artifact.subset}")
    typer.echo(f"ASV protocol SHA-256: {artifact.asv_protocol_file_sha256}")
    typer.echo(f"ASV score SHA-256: {artifact.asv_score_file_sha256}")
    typer.echo(
        f"Coefficient cells: computed={computed}, missing-class={missing}, invalid={invalid}"
    )
    typer.echo(f"C012 artifact: {artifact_path}")
    typer.echo(f"CM-bound provenance: {provenance_path}")
    typer.echo(
        "Validation note: generated coefficients are recomputed from the supplied ASV scores; "
        "official real-data parity and dataset-use rights remain unverified."
    )


@benchmark_app.command("asvspoof2021-decomposed")
def benchmark_asvspoof2021_decomposed(
    manifest_path: Annotated[
        Path, typer.Argument(help="Imported ASVspoof LA/PA benchmark.json manifest.")
    ],
    provenance_path: Annotated[
        Path, typer.Argument(help="Complete C012 condition-grid JSON provenance manifest.")
    ],
    coefficient_artifact: Annotated[
        Path, typer.Argument(help="Original coefficient artifact whose SHA-256 is recorded.")
    ],
    output: Annotated[
        Path | None,
        typer.Option("--output", help="Optional JSON report path; omitted writes JSON to stdout."),
    ] = None,
) -> None:
    """Compute condition-decomposed ASVspoof 2021 LA/PA EER and min t-DCF tables."""

    try:
        dataset = load_score_dataset(manifest_path)
        provenance = ASVspoofDecomposedC012Provenance.model_validate_json(
            provenance_path.read_text(encoding="utf-8")
        )
        artifact_sha256 = sha256_file(coefficient_artifact)
        if artifact_sha256 != provenance.coefficient_artifact_sha256:
            raise ScoreFileError(
                "Coefficient artifact SHA-256 does not match its provenance manifest"
            )
        if provenance.source_kind == "recomputed_from_asv_scores":
            validate_generated_c012_binding(coefficient_artifact, provenance)
        metrics = evaluate_asvspoof2021_decomposed(dataset, provenance)
        report = {
            **metrics,
            "provenance": {
                **provenance.model_dump(mode="json"),
                "coefficient_artifact_verified_sha256": artifact_sha256,
                "provenance_file_sha256": sha256_file(provenance_path),
            },
        }
        serialized = json.dumps(report, indent=2, sort_keys=True) + "\n"
        if output is None:
            typer.echo(serialized, nl=False)
        else:
            output.parent.mkdir(parents=True, exist_ok=True)
            with output.open("x", encoding="utf-8", newline="\n") as handle:
                handle.write(serialized)
            typer.secho(
                f"ASVspoof decomposed metrics report written: {output}",
                fg=typer.colors.GREEN,
            )
    except (BenchmarkError, OSError, ValueError) as exc:
        _handle_error(exc)


@benchmark_app.command("asvspoof5-track1")
def benchmark_asvspoof5_track1(
    manifest_path: Annotated[
        Path, typer.Argument(help="PAD score-dataset manifest with bonafide/spoof labels.")
    ],
    scores_are_llr: Annotated[
        bool,
        typer.Option(
            "--scores-are-llr",
            help="Assert normalized scores are log-likelihood ratios; enables actDCF and Cllr.",
        ),
    ] = False,
    output: Annotated[
        Path | None,
        typer.Option("--output", help="Optional JSON output path; omitted writes JSON to stdout."),
    ] = None,
) -> None:
    """Evaluate score-only ASVspoof 5 Track 1 metrics on an imported PAD score dataset."""

    try:
        dataset = load_score_dataset(manifest_path)
        if dataset.manifest.task is not BenchmarkTask.PAD:
            raise ScoreFileError("ASVspoof 5 Track 1 requires a PAD score-dataset manifest")
        metrics = evaluate_asvspoof5_track1(
            dataset.records,
            dataset.manifest.score_direction,
            scores_are_llr=scores_are_llr,
        )
        report = {
            "dataset": {
                "dataset_id": dataset.manifest.dataset_id,
                "dataset_name": dataset.manifest.dataset_name,
                "dataset_version": dataset.manifest.dataset_version,
                "protocol_id": dataset.manifest.protocol_id,
                "evaluation_split": dataset.manifest.evaluation_split,
                "source_url": dataset.manifest.source_url,
                "score_direction": dataset.manifest.score_direction.value,
                "score_file_sha256": dataset.score_file_sha256,
                "manifest_sha256": dataset.manifest_sha256,
                "input_rows": dataset.input_rows,
                "evaluated_rows": len(dataset.records),
                "label_counts": dataset.label_counts,
            },
            "metrics": metrics,
            "scope_note": (
                "Score-only evaluation. This result is not an official challenge submission "
                "or real-data parity claim; dataset/model rights and score provenance are "
                "operator responsibilities."
            ),
        }
        serialized = json.dumps(report, indent=2, sort_keys=True) + "\n"
        if output is None:
            typer.echo(serialized, nl=False)
        else:
            output.parent.mkdir(parents=True, exist_ok=True)
            with output.open("x", encoding="utf-8", newline="\n") as handle:
                handle.write(serialized)
            typer.secho(
                f"ASVspoof 5 Track 1 report written: {output}", fg=typer.colors.GREEN
            )
    except (BenchmarkError, OSError, ValueError) as exc:
        _handle_error(exc)


@benchmark_app.command("validate")
def benchmark_validate(
    manifest_path: Annotated[Path, typer.Argument(help="Dataset manifest JSON path.")],
) -> None:
    """Validate dataset metadata, score-file integrity and selected-split records."""

    try:
        dataset = load_score_dataset(manifest_path)
    except BenchmarkError as exc:
        _handle_error(exc)
    typer.secho("Dataset manifest and score file are valid.", fg=typer.colors.GREEN)
    typer.echo(f"Dataset: {dataset.manifest.dataset_name}")
    typer.echo(f"Protocol: {dataset.manifest.protocol_id}")
    typer.echo(f"Task: {dataset.manifest.task.value.upper()}")
    typer.echo(f"Split counts: {json.dumps(dataset.split_counts, sort_keys=True)}")
    typer.echo(f"Evaluation label counts: {json.dumps(dataset.label_counts, sort_keys=True)}")
    typer.echo(f"Score SHA-256: {dataset.score_file_sha256}")
    typer.echo(f"Unmapped columns: {json.dumps(dataset.unknown_columns)}")


@benchmark_app.command("run")
def benchmark_run(
    manifest_path: Annotated[Path, typer.Argument(help="Dataset manifest JSON path.")],
    output: Annotated[
        Path, typer.Option("--output", help="Directory for local benchmark runs.")
    ] = Path("runs/benchmarks"),
) -> None:
    """Evaluate a declared score-trial split and write JSON/HTML/CSV outputs."""

    try:
        run_dir = run_benchmark(manifest_path, output)
        report = load_benchmark_report(run_dir / "report.json")
    except BenchmarkError as exc:
        _handle_error(exc)
    typer.secho("Offline benchmark completed.", fg=typer.colors.GREEN)
    typer.echo(f"Run ID: {report.run_id}")
    typer.echo(f"Dataset: {report.dataset['dataset_name']}")
    typer.echo(f"Task: {report.dataset['task']}")
    typer.echo(f"Evaluated rows: {report.sample_accounting['evaluated_rows']}")
    typer.echo(f"Report: {run_dir / 'report.html'}")
    typer.echo("Note: results apply only to the supplied scores and declared protocol.")


if __name__ == "__main__":
    app()
