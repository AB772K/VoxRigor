"""Recompute ASVspoof 2021 LA/PA C012 from organizer-format ASV scores.

The calculation follows the pinned organizer evaluation package. It consumes
operator-supplied ASV protocol and score text files; it never downloads data or
loads pickle-backed NumPy coefficient artifacts.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from voxrigor.benchmarking.asvspoof2021 import _TRACK_COLUMNS, _read_whitespace_records
from voxrigor.benchmarking.asvspoof2021_decomposed import (
    ASVspoofDecomposedC012Provenance,
    ASVspoofC012Cell,
    _Factor,
    _factor_layout,
    expected_c012_pairs,
)
from voxrigor.benchmarking.dataset import ScoreDataset, sha256_file
from voxrigor.benchmarking.errors import MetricError, ScoreFileError
from voxrigor.benchmarking.models import BenchmarkTask, ScoreDirection

ASVSPOOF2021_C012_SOURCE_URL = (
    "https://github.com/asvspoof-challenge/2021/tree/"
    "9b33f5eca887bd3bf629e3fb79428cd9bb7ac972/eval-package"
)


class ASVspoofC012CostModel(BaseModel):
    """Fixed organizer cost model used for ASVspoof 2021 official ranking."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    p_spoof: float = Field(default=0.05, ge=0.0, le=1.0, allow_inf_nan=False)
    p_target: float = Field(default=0.9405, ge=0.0, le=1.0, allow_inf_nan=False)
    p_nontarget: float = Field(default=0.0095, ge=0.0, le=1.0, allow_inf_nan=False)
    c_miss: float = Field(default=1.0, ge=0.0, allow_inf_nan=False)
    c_fa: float = Field(default=10.0, ge=0.0, allow_inf_nan=False)
    c_fa_spoof: float = Field(default=10.0, ge=0.0, allow_inf_nan=False)

    @model_validator(mode="after")
    def validate_priors(self) -> ASVspoofC012CostModel:
        total = self.p_spoof + self.p_target + self.p_nontarget
        if not math.isclose(total, 1.0, rel_tol=0.0, abs_tol=1e-10):
            raise ValueError("ASVspoof priors must sum to one")
        return self


@dataclass(frozen=True, slots=True)
class ASVspoofASVTrial:
    trial_id: str
    label: Literal["target", "nontarget", "spoof"]
    score: float
    subset: str
    conditions: dict[str, str]


@dataclass(frozen=True, slots=True)
class ASVspoofASVDataset:
    track: Literal["LA", "PA"]
    subset: Literal["eval", "progress"]
    score_direction: ScoreDirection
    protocol_file_sha256: str
    score_file_sha256: str
    records: tuple[ASVspoofASVTrial, ...]


class ASVspoofC012GeneratedCell(BaseModel):
    model_config = ConfigDict(extra="forbid")

    row_factor: str = Field(min_length=1, max_length=40)
    column_factor: str = Field(min_length=1, max_length=40)
    target_trials: int = Field(ge=0)
    nontarget_trials: int = Field(ge=0)
    spoof_trials: int = Field(ge=0)
    asv_eer_threshold_normalized_higher_is_genuine: float | None = Field(
        default=None, allow_inf_nan=False
    )
    pfa_asv: float | None = Field(default=None, ge=0.0, le=1.0, allow_inf_nan=False)
    pmiss_asv: float | None = Field(default=None, ge=0.0, le=1.0, allow_inf_nan=False)
    pfa_spoof_asv: float | None = Field(default=None, ge=0.0, le=1.0, allow_inf_nan=False)
    c0: float | None = Field(default=None, ge=0.0, allow_inf_nan=False)
    c1: float | None = Field(default=None, ge=0.0, allow_inf_nan=False)
    c2: float | None = Field(default=None, ge=0.0, allow_inf_nan=False)
    status: Literal["computed", "missing_class", "invalid_coefficients"]
    reason: str | None = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def validate_complete_coefficients(self) -> ASVspoofC012GeneratedCell:
        values = (self.c0, self.c1, self.c2)
        provided = tuple(value is not None for value in values)
        if any(provided) and not all(provided):
            raise ValueError("Generated C012 coefficients must be a complete triple or all null")
        if self.status == "computed" and not all(provided):
            raise ValueError("Computed C012 cells require all coefficient values")
        if self.status != "computed" and any(provided):
            raise ValueError("Unavailable C012 cells must have an all-null coefficient triple")
        return self


class ASVspoofC012GeneratedArtifact(BaseModel):
    """Auditable output of one condition-decomposed C012 recomputation."""

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["0.1"]
    metric: Literal["asvspoof2021-decomposed-c012-generation"]
    track: Literal["LA", "PA"]
    subset: Literal["eval", "progress"]
    protocol_id: str = Field(min_length=1, max_length=120)
    evaluation_package_commit: Literal["9b33f5eca887bd3bf629e3fb79428cd9bb7ac972"]
    source_url: str = Field(min_length=1, max_length=1000)
    asv_protocol_file_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    asv_score_file_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    score_direction: ScoreDirection
    cost_model: ASVspoofC012CostModel
    cells: list[ASVspoofC012GeneratedCell] = Field(min_length=1, max_length=500)
    limitations: list[str] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_complete_factor_grid(self) -> ASVspoofC012GeneratedArtifact:
        pairs = [(cell.row_factor, cell.column_factor) for cell in self.cells]
        if len(pairs) != len(set(pairs)):
            raise ValueError("Generated C012 factor pairs must be unique")
        if set(pairs) != set(expected_c012_pairs(self.track)):
            raise ValueError("Generated C012 artifact must contain the complete official factor grid")
        return self


def import_asvspoof2021_asv_scores(
    protocol_path: Path,
    score_path: Path,
    *,
    track: str,
    subset: str,
    score_direction: ScoreDirection,
) -> ASVspoofASVDataset:
    """Read and join an ASVspoof 2021 ASV protocol with its three-column score file."""

    normalized_track = track.strip().upper()
    if normalized_track not in {"LA", "PA"}:
        raise ScoreFileError("ASVspoof 2021 C012 generation supports only LA and PA")
    normalized_subset = subset.strip().lower()
    if normalized_subset not in {"eval", "progress"}:
        raise ScoreFileError("ASVspoof 2021 C012 generation supports eval or progress subsets")
    try:
        direction = ScoreDirection(score_direction)
    except (TypeError, ValueError) as exc:
        raise ScoreFileError(
            "ASV score direction must be higher_is_genuine or lower_is_genuine"
        ) from exc

    protocol_rows = _read_whitespace_records(
        protocol_path,
        _TRACK_COLUMNS[normalized_track],
        f"ASVspoof 2021 {normalized_track} ASV protocol",
    )
    score_rows = _read_whitespace_records(
        score_path,
        ("asv_speaker_id", "trial_id", "score"),
        "ASVspoof 2021 ASV score",
    )
    score_by_id: dict[str, float] = {}
    for line_number, row in enumerate(score_rows, start=1):
        trial_id = row["trial_id"]
        if trial_id in score_by_id:
            raise ScoreFileError(f"ASV score file contains duplicate trial ID {trial_id!r}")
        try:
            value = float(row["score"])
        except ValueError as exc:
            raise ScoreFileError(
                f"ASV score record {line_number} has a non-numeric score"
            ) from exc
        if not math.isfinite(value):
            raise ScoreFileError(f"ASV score record {line_number} has a non-finite score")
        score_by_id[trial_id] = value

    protocol_by_id: dict[str, dict[str, str]] = {}
    for row in protocol_rows:
        trial_id = row["trial_id"]
        if trial_id in protocol_by_id:
            raise ScoreFileError(f"ASV protocol contains duplicate trial ID {trial_id!r}")
        if row["label"] not in {"target", "nontarget", "spoof"}:
            raise ScoreFileError(
                f"ASV protocol trial {trial_id!r} has unsupported label {row['label']!r}"
            )
        if not row["subset"]:
            raise ScoreFileError(f"ASV protocol trial {trial_id!r} has no subset")
        protocol_by_id[trial_id] = row

    missing_scores = sorted(set(protocol_by_id) - set(score_by_id))
    unexpected_scores = sorted(set(score_by_id) - set(protocol_by_id))
    if missing_scores or unexpected_scores:
        details: list[str] = []
        if missing_scores:
            details.append(
                f"{len(missing_scores)} protocol trials lack scores "
                f"(first: {', '.join(missing_scores[:3])})"
            )
        if unexpected_scores:
            details.append(
                f"{len(unexpected_scores)} scores lack protocol rows "
                f"(first: {', '.join(unexpected_scores[:3])})"
            )
        raise ScoreFileError("ASV protocol/score trial IDs do not match: " + "; ".join(details))

    available_subsets = {row["subset"] for row in protocol_rows}
    if normalized_subset not in available_subsets:
        raise ScoreFileError(
            f"ASV subset {normalized_subset!r} is absent from the protocol"
        )

    records: list[ASVspoofASVTrial] = []
    for trial_id, row in protocol_by_id.items():
        if row["subset"] != normalized_subset:
            continue
        conditions = {
            name: value
            for name, value in row.items()
            if name not in {"speaker_id", "trial_id", "label", "subset"}
            and value not in {"", "-"}
        }
        records.append(
            ASVspoofASVTrial(
                trial_id=trial_id,
                label=row["label"],  # type: ignore[arg-type]
                score=score_by_id[trial_id],
                subset=normalized_subset,
                conditions=conditions,
            )
        )

    if not records:
        raise ScoreFileError("Selected ASV evaluation subset contains no trials")
    counts = {label: sum(row.label == label for row in records) for label in ("target", "nontarget", "spoof")}
    missing_classes = [label for label, count in counts.items() if not count]
    if missing_classes:
        raise ScoreFileError(
            "Selected ASV subset lacks required classes: " + ", ".join(missing_classes)
        )

    return ASVspoofASVDataset(
        track=normalized_track,  # type: ignore[arg-type]
        subset=normalized_subset,  # type: ignore[arg-type]
        score_direction=direction,
        protocol_file_sha256=sha256_file(protocol_path),
        score_file_sha256=sha256_file(score_path),
        records=tuple(records),
    )


def _factor_matches_asv(trial: ASVspoofASVTrial, factor: _Factor) -> bool:
    if factor.field is None:
        return True
    if factor.applies_to == "bonafide" and trial.label == "spoof":
        return True
    if factor.applies_to == "spoof" and trial.label != "spoof":
        return True
    field = "attack" if factor.field == "attack_species" else factor.field
    return trial.conditions.get(field) == factor.value


def _official_asv_eer_threshold(
    target_scores: list[float], nontarget_scores: list[float]
) -> float:
    """Mirror the organizer's stable, stepwise EER threshold calculation."""

    events = [(score, True) for score in target_scores]
    events.extend((score, False) for score in nontarget_scores)
    events.sort(key=lambda item: item[0])
    if not events:
        raise MetricError("ASV EER threshold requires target and nontarget scores")

    thresholds = [events[0][0] - 0.001]
    miss_rates = [0.0]
    false_accept_rates = [1.0]
    target_seen = 0
    nontarget_seen = 0
    for score, is_target in events:
        if is_target:
            target_seen += 1
        else:
            nontarget_seen += 1
        thresholds.append(score)
        miss_rates.append(target_seen / len(target_scores))
        false_accept_rates.append((len(nontarget_scores) - nontarget_seen) / len(nontarget_scores))

    index = min(
        range(len(miss_rates)),
        key=lambda position: abs(miss_rates[position] - false_accept_rates[position]),
    )
    return thresholds[index]


def generate_asvspoof2021_decomposed_c012(
    dataset: ASVspoofASVDataset,
    *,
    cost_model: ASVspoofC012CostModel | None = None,
) -> ASVspoofC012GeneratedArtifact:
    """Generate all official LA/PA C012 cells from imported ASV scores."""

    model = cost_model or ASVspoofC012CostModel()
    layout = _factor_layout(dataset.track)
    generated: list[ASVspoofC012GeneratedCell] = []

    for row_factor in layout.rows:
        for column_factor in layout.columns:
            selected = [
                trial for trial in dataset.records
                if _factor_matches_asv(trial, row_factor)
                and _factor_matches_asv(trial, column_factor)
            ]
            direction_sign = (
                1.0
                if dataset.score_direction is ScoreDirection.HIGHER_IS_GENUINE
                else -1.0
            )
            target_scores = [
                trial.score * direction_sign for trial in selected if trial.label == "target"
            ]
            nontarget_scores = [
                trial.score * direction_sign for trial in selected if trial.label == "nontarget"
            ]
            spoof_scores = [
                trial.score * direction_sign for trial in selected if trial.label == "spoof"
            ]
            if not target_scores or not nontarget_scores or not spoof_scores:
                generated.append(
                    ASVspoofC012GeneratedCell(
                        row_factor=row_factor.value,
                        column_factor=column_factor.value,
                        target_trials=len(target_scores),
                        nontarget_trials=len(nontarget_scores),
                        spoof_trials=len(spoof_scores),
                        status="missing_class",
                        reason="Organizer C012 calculation requires target, nontarget and spoof ASV trials.",
                    )
                )
                continue

            threshold = _official_asv_eer_threshold(target_scores, nontarget_scores)
            pfa_asv = sum(score >= threshold for score in nontarget_scores) / len(nontarget_scores)
            pmiss_asv = sum(score < threshold for score in target_scores) / len(target_scores)
            pfa_spoof_asv = sum(score >= threshold for score in spoof_scores) / len(spoof_scores)

            c0 = (
                model.p_target * model.c_miss * pmiss_asv
                + model.p_nontarget * model.c_fa * pfa_asv
            )
            c1 = model.p_target * model.c_miss - c0
            c2 = model.p_spoof * model.c_fa_spoof * pfa_spoof_asv
            if any(not math.isfinite(value) or value < 0 for value in (c0, c1, c2)):
                generated.append(
                    ASVspoofC012GeneratedCell(
                        row_factor=row_factor.value,
                        column_factor=column_factor.value,
                        target_trials=len(target_scores),
                        nontarget_trials=len(nontarget_scores),
                        spoof_trials=len(spoof_scores),
                        asv_eer_threshold_normalized_higher_is_genuine=threshold,
                        pfa_asv=pfa_asv,
                        pmiss_asv=pmiss_asv,
                        pfa_spoof_asv=pfa_spoof_asv,
                        status="invalid_coefficients",
                        reason="The organizer formula produced a negative or non-finite C012 coefficient.",
                    )
                )
                continue

            generated.append(
                ASVspoofC012GeneratedCell(
                    row_factor=row_factor.value,
                    column_factor=column_factor.value,
                    target_trials=len(target_scores),
                    nontarget_trials=len(nontarget_scores),
                    spoof_trials=len(spoof_scores),
                    asv_eer_threshold_normalized_higher_is_genuine=threshold,
                    pfa_asv=pfa_asv,
                    pmiss_asv=pmiss_asv,
                    pfa_spoof_asv=pfa_spoof_asv,
                    c0=c0,
                    c1=c1,
                    c2=c2,
                    status="computed",
                )
            )

    return ASVspoofC012GeneratedArtifact(
        schema_version="0.1",
        metric="asvspoof2021-decomposed-c012-generation",
        track=dataset.track,
        subset=dataset.subset,
        protocol_id=f"asvspoof2021-{dataset.track.lower()}-asv-{dataset.subset}",
        evaluation_package_commit="9b33f5eca887bd3bf629e3fb79428cd9bb7ac972",
        source_url=ASVSPOOF2021_C012_SOURCE_URL,
        asv_protocol_file_sha256=dataset.protocol_file_sha256,
        asv_score_file_sha256=dataset.score_file_sha256,
        score_direction=dataset.score_direction,
        cost_model=model,
        cells=generated,
        limitations=[
            "This artifact is recomputed from operator-supplied ASV scores; it is not an official organizer coefficient file.",
            "The ASV protocol and score file are hash-bound but their access rights and authenticity are not independently authenticated.",
            "Real-data parity against the organizer's published C012 artifacts remains required.",
            "Only LA and PA are supported; DF is EER-only in the official ASVspoof 2021 package.",
        ],
    )


def build_decomposed_c012_provenance(
    artifact_path: Path,
    cm_dataset: ScoreDataset,
    artifact: ASVspoofC012GeneratedArtifact,
) -> ASVspoofDecomposedC012Provenance:
    """Bind generated ASV coefficients to the exact CM score file and artifact bytes."""

    expected_cm_protocol = f"asvspoof2021-{artifact.track.lower()}-cm-{artifact.subset}"
    if cm_dataset.manifest.task is not BenchmarkTask.PAD:
        raise MetricError("C012 build requires an imported PAD/CM score manifest")
    if cm_dataset.manifest.dataset_id != f"asvspoof2021-{artifact.track.lower()}-cm":
        raise MetricError("C012 build track does not match the CM score manifest")
    if cm_dataset.manifest.evaluation_split != artifact.subset:
        raise MetricError("C012 build subset does not match the CM score manifest")
    if cm_dataset.manifest.protocol_id != expected_cm_protocol:
        raise MetricError("C012 build track/subset does not match the CM score manifest")

    try:
        stored_artifact = ASVspoofC012GeneratedArtifact.model_validate_json(
            artifact_path.read_text(encoding="utf-8")
        )
    except (OSError, ValueError) as exc:
        raise ScoreFileError("Generated C012 artifact is missing or invalid JSON") from exc
    if stored_artifact.model_dump(mode="json") != artifact.model_dump(mode="json"):
        raise MetricError("On-disk generated C012 artifact does not match the supplied artifact")

    cells = [
        ASVspoofC012Cell(
            row_factor=cell.row_factor,
            column_factor=cell.column_factor,
            c0=cell.c0,
            c1=cell.c1,
            c2=cell.c2,
        )
        for cell in artifact.cells
    ]
    return ASVspoofDecomposedC012Provenance(
        schema_version="0.1",
        metric="asvspoof2021-min-tdcf-decomposed",
        track=artifact.track,
        subset=artifact.subset,
        protocol_id=expected_cm_protocol,
        score_file_sha256=cm_dataset.score_file_sha256,
        cells=cells,
        source_kind="recomputed_from_asv_scores",
        source_name="VoxRigor C012 recomputation from operator-supplied ASV scores",
        source_url=ASVSPOOF2021_C012_SOURCE_URL,
        evaluation_package_commit="9b33f5eca887bd3bf629e3fb79428cd9bb7ac972",
        coefficient_artifact_name=artifact_path.name,
        coefficient_artifact_sha256=sha256_file(artifact_path),
    )
def validate_generated_c012_binding(
    artifact_path: Path, provenance: ASVspoofDecomposedC012Provenance
) -> None:
    """Verify that a recomputed C012 artifact contains the values in its sidecar."""

    if provenance.source_kind != "recomputed_from_asv_scores":
        raise MetricError("Generated C012 verification requires recomputed_asv_scores provenance")
    if sha256_file(artifact_path) != provenance.coefficient_artifact_sha256:
        raise MetricError("Generated C012 artifact SHA-256 does not match its provenance")
    try:
        artifact = ASVspoofC012GeneratedArtifact.model_validate_json(
            artifact_path.read_text(encoding="utf-8")
        )
    except (OSError, ValueError) as exc:
        raise ScoreFileError("Generated C012 artifact is not valid VoxRigor JSON") from exc
    if artifact.track != provenance.track or artifact.subset != provenance.subset:
        raise MetricError("Generated C012 artifact track/subset does not match its provenance")
    if artifact.protocol_id != (
        f"asvspoof2021-{provenance.track.lower()}-asv-{provenance.subset}"
    ):
        raise MetricError("Generated C012 artifact ASV protocol does not match its provenance")
    artifact_cells = {
        (cell.row_factor, cell.column_factor): (cell.c0, cell.c1, cell.c2)
        for cell in artifact.cells
    }
    provenance_cells = {
        (cell.row_factor, cell.column_factor): (cell.c0, cell.c1, cell.c2)
        for cell in provenance.cells
    }
    if artifact_cells != provenance_cells:
        raise MetricError("Generated C012 artifact coefficient values do not match provenance")
