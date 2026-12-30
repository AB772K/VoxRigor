"""Condition-decomposed ASVspoof 2021 LA/PA metrics.

The implementation follows the factor layouts in the organizer's pinned
ASVspoof 2021 evaluation package. It accepts a JSON transcription of the
official C012 cells; it never loads pickle-backed NumPy coefficient files.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from voxrigor.benchmarking.asvspoof2021_tdcf import (
    ASVSPOOF2021_EVALUATION_PACKAGE_COMMIT,
    compute_asvspoof2021_min_tdcf,
)
from voxrigor.benchmarking.dataset import ScoreDataset, ScoreTrial
from voxrigor.benchmarking.errors import MetricError
from voxrigor.benchmarking.models import BenchmarkTask, ScoreDirection


@dataclass(frozen=True, slots=True)
class _Factor:
    """One official row/column factor value and its class applicability."""

    value: str
    field: str | None
    applies_to: Literal["both", "bonafide", "spoof"]


@dataclass(frozen=True, slots=True)
class _Layout:
    rows: tuple[_Factor, ...]
    columns: tuple[_Factor, ...]
    description: str


def _factor_layout(track: str) -> _Layout:
    pooled = _Factor("Pooled", None, "both")
    if track == "LA":
        rows = tuple(
            _Factor(f"A{attack:02d}", "attack_species", "spoof") for attack in range(7, 20)
        ) + (pooled,)
        columns = tuple(
            _Factor(codec, "codec", "both")
            for codec in ("none", "alaw", "pstn", "g722", "ulaw", "gsm", "opus")
        ) + (pooled,)
        return _Layout(
            rows,
            columns,
            "Official LA attack-code rows by codec columns; attack filters apply to spoof trials.",
        )

    if track == "PA":
        rows = (
            tuple(_Factor(f"R{number}", "asv_room", "both") for number in range(1, 10))
            + tuple(_Factor(f"M{number}", "asv_mic", "both") for number in range(1, 4))
            + tuple(_Factor(f"D{number}", "distance_to_asv", "bonafide") for number in range(1, 7))
            + (pooled,)
        )
        columns = (
            tuple(_Factor(f"r{number}", "attacker_room", "spoof") for number in range(1, 10))
            + tuple(_Factor(f"m{number}", "attacker_mic", "spoof") for number in range(1, 4))
            + tuple(_Factor(f"c{number}", "attacker_to_talker", "spoof") for number in range(2, 5))
            + tuple(_Factor(f"s{number}", "attacker_device", "spoof") for number in range(2, 5))
            + tuple(_Factor(f"d{number}", "distance_to_asv", "spoof") for number in range(1, 7))
            + (pooled,)
        )
        return _Layout(
            rows,
            columns,
            "Official PA ASV-environment rows by attacker-environment columns; "
            "row and column filters apply to their respective classes.",
        )

    raise MetricError("Condition-decomposed t-DCF supports only ASVspoof 2021 LA and PA")


class ASVspoofC012Cell(BaseModel):
    """C012 values for one official row/column condition pair.

    A null triple explicitly records an official cell for which coefficients
    were unavailable; partial triples are rejected.
    """

    model_config = ConfigDict(extra="forbid")

    row_factor: str = Field(min_length=1, max_length=40)
    column_factor: str = Field(min_length=1, max_length=40)
    c0: float | None = Field(ge=0.0, allow_inf_nan=False)
    c1: float | None = Field(ge=0.0, allow_inf_nan=False)
    c2: float | None = Field(ge=0.0, allow_inf_nan=False)

    @model_validator(mode="after")
    def validate_coefficient_triple(self) -> ASVspoofC012Cell:
        provided = (self.c0 is not None, self.c1 is not None, self.c2 is not None)
        if any(provided) and not all(provided):
            raise ValueError("C0, C1 and C2 must be supplied together or all be null")
        return self


class ASVspoofDecomposedC012Provenance(BaseModel):
    """Hash-bound C012 transcription for the complete official LA/PA table."""

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["0.1"]
    metric: Literal["asvspoof2021-min-tdcf-decomposed"]
    track: Literal["LA", "PA"]
    subset: Literal["eval", "progress"]
    protocol_id: str = Field(min_length=1, max_length=120)
    score_file_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    cells: list[ASVspoofC012Cell] = Field(min_length=1, max_length=500)
    source_kind: Literal[
        "official_precomputed",
        "recomputed_from_official_asv_scores",
        "recomputed_from_asv_scores",
        "operator_supplied",
    ]
    source_name: str = Field(min_length=1, max_length=240)
    source_url: str = Field(min_length=1, max_length=1000)
    evaluation_package_commit: Literal["9b33f5eca887bd3bf629e3fb79428cd9bb7ac972"]
    coefficient_artifact_name: str = Field(min_length=1, max_length=240)
    coefficient_artifact_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")

    @field_validator("source_url")
    @classmethod
    def validate_source_url(cls, value: str) -> str:
        parsed = urlparse(value)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("source_url must be an http or https URL")
        return value

    @model_validator(mode="after")
    def validate_unique_cells(self) -> ASVspoofDecomposedC012Provenance:
        keys = [(cell.row_factor, cell.column_factor) for cell in self.cells]
        if len(keys) != len(set(keys)):
            raise ValueError("C012 cell row/column pairs must be unique")
        expected_protocol = f"asvspoof2021-{self.track.lower()}-cm-{self.subset}"
        if self.protocol_id != expected_protocol:
            raise ValueError(f"protocol_id must be {expected_protocol!r}")
        return self


def expected_c012_pairs(track: str) -> tuple[tuple[str, str], ...]:
    """Return the full row-major coefficient grid required by the official protocol."""

    layout = _factor_layout(track)
    return tuple((row.value, column.value) for row in layout.rows for column in layout.columns)


def _condition_values(condition: str) -> dict[str, str]:
    values: dict[str, str] = {}
    for item in condition.split(";"):
        if not item or "=" not in item:
            continue
        key, value = item.split("=", 1)
        key = key.strip()
        if not key or key in values:
            raise MetricError("Score condition metadata contains an empty or duplicate key")
        values[key] = value.strip()
    return values


def _matches_factor(row: ScoreTrial, factor: _Factor) -> bool:
    if factor.field is None:
        return True
    if factor.applies_to == "bonafide" and row.label != "bonafide":
        return True
    if factor.applies_to == "spoof" and row.label != "spoof":
        return True
    if factor.field == "attack_species":
        actual = row.attack_species
    else:
        actual = _condition_values(row.condition).get(factor.field)
    return actual == factor.value


def _stepwise_eer(
    records: Iterable[ScoreTrial], direction: ScoreDirection
) -> tuple[float | None, float | None]:
    selected = list(records)
    bona_fide = [
        item.score if direction is ScoreDirection.HIGHER_IS_GENUINE else -item.score
        for item in selected
        if item.label == "bonafide"
    ]
    spoof = [
        item.score if direction is ScoreDirection.HIGHER_IS_GENUINE else -item.score
        for item in selected
        if item.label == "spoof"
    ]
    if not bona_fide or not spoof:
        return None, None

    events = [(score, True) for score in bona_fide]
    events.extend((score, False) for score in spoof)
    events.sort(key=lambda item: item[0])

    thresholds = [events[0][0] - 0.001]
    miss_rates = [0.0]
    false_accept_rates = [1.0]
    bona_fide_seen = 0
    spoof_seen = 0
    for score, is_bona_fide in events:
        if is_bona_fide:
            bona_fide_seen += 1
        else:
            spoof_seen += 1
        thresholds.append(score)
        miss_rates.append(bona_fide_seen / len(bona_fide))
        false_accept_rates.append((len(spoof) - spoof_seen) / len(spoof))

    selected_index = min(
        range(len(miss_rates)),
        key=lambda index: abs(miss_rates[index] - false_accept_rates[index]),
    )
    eer = (miss_rates[selected_index] + false_accept_rates[selected_index]) / 2
    return eer, thresholds[selected_index]


def evaluate_asvspoof2021_decomposed(
    dataset: ScoreDataset,
    provenance: ASVspoofDecomposedC012Provenance,
) -> dict[str, object]:
    """Compute official-layout LA/PA condition tables from imported CM scores."""

    track = provenance.track
    layout = _factor_layout(track)
    manifest = dataset.manifest
    expected_dataset_id = f"asvspoof2021-{track.lower()}-cm"
    expected_protocol_id = f"asvspoof2021-{track.lower()}-cm-{provenance.subset}"

    if manifest.task is not BenchmarkTask.PAD:
        raise MetricError("ASVspoof decomposed evaluation requires a PAD score manifest")
    if manifest.dataset_id != expected_dataset_id:
        raise MetricError("C012 track does not match the imported ASVspoof dataset")
    if manifest.evaluation_split != provenance.subset:
        raise MetricError("C012 subset does not match the imported evaluation split")
    if (
        manifest.protocol_id != expected_protocol_id
        or provenance.protocol_id != expected_protocol_id
    ):
        raise MetricError("C012 protocol_id does not match the imported manifest")
    if dataset.score_file_sha256 != provenance.score_file_sha256:
        raise MetricError("C012 provenance is bound to a different score-file SHA-256")

    expected_pairs = set(expected_c012_pairs(track))
    provided_pairs = {(cell.row_factor, cell.column_factor) for cell in provenance.cells}
    missing = expected_pairs - provided_pairs
    extra = provided_pairs - expected_pairs
    if missing or extra:
        raise MetricError(
            "C012 table must contain the complete official factor grid "
            f"({len(expected_pairs)} cells); missing={len(missing)}, extra={len(extra)}"
        )
    coefficients = {
        (cell.row_factor, cell.column_factor): (cell.c0, cell.c1, cell.c2)
        for cell in provenance.cells
    }

    results: list[dict[str, object]] = []
    for row_factor in layout.rows:
        for column_factor in layout.columns:
            selected = [
                trial
                for trial in dataset.records
                if _matches_factor(trial, row_factor) and _matches_factor(trial, column_factor)
            ]
            bona_count = sum(item.label == "bonafide" for item in selected)
            spoof_count = sum(item.label == "spoof" for item in selected)
            eer, eer_threshold = _stepwise_eer(selected, manifest.score_direction)
            cell_coefficients = coefficients[(row_factor.value, column_factor.value)]
            min_tdcf: float | None = None
            tdcf_threshold: float | None = None
            tdcf_status = "coefficients_not_available"
            coefficient_payload: dict[str, float] | None = None

            if cell_coefficients[0] is not None:
                c0, c1, c2 = cell_coefficients
                assert c0 is not None and c1 is not None and c2 is not None
                coefficient_payload = {"c0": c0, "c1": c1, "c2": c2}
                if not bona_count or not spoof_count:
                    tdcf_status = "missing_class"
                else:
                    try:
                        metric = compute_asvspoof2021_min_tdcf(
                            selected,
                            manifest.score_direction,
                            c0=c0,
                            c1=c1,
                            c2=c2,
                        )
                        minimum_value = metric.get("minimum_normalized_tdcf")
                        threshold_value = metric.get("threshold_normalized_higher_is_genuine")
                        if not isinstance(minimum_value, (int, float)) or not isinstance(
                            threshold_value, (int, float)
                        ):
                            raise MetricError("ASVspoof min t-DCF returned invalid numeric values")
                        min_tdcf = float(minimum_value)
                        tdcf_threshold = float(threshold_value)
                        tdcf_status = "computed"
                    except MetricError as exc:
                        tdcf_status = f"unavailable: {exc}"

            results.append(
                {
                    "row_factor": row_factor.value,
                    "column_factor": column_factor.value,
                    "bonafide_trials": bona_count,
                    "spoof_trials": spoof_count,
                    "stepwise_eer": eer,
                    "eer_threshold_normalized_higher_is_genuine": eer_threshold,
                    "minimum_normalized_tdcf": min_tdcf,
                    "tdcf_threshold_normalized_higher_is_genuine": tdcf_threshold,
                    "tdcf_status": tdcf_status,
                    "coefficients": coefficient_payload,
                }
            )

    return {
        "metric": "ASVspoof 2021 condition-decomposed LA/PA metrics",
        "metric_implementation": "voxrigor-asvspoof2021-decomposed-0.1",
        "track": track,
        "subset": provenance.subset,
        "protocol_id": provenance.protocol_id,
        "score_direction": manifest.score_direction.value,
        "score_file_sha256": dataset.score_file_sha256,
        "manifest_sha256": dataset.manifest_sha256,
        "evaluation_package_commit": ASVSPOOF2021_EVALUATION_PACKAGE_COMMIT,
        "condition_grouping": layout.description,
        "row_factors": [factor.value for factor in layout.rows],
        "column_factors": [factor.value for factor in layout.columns],
        "sample_accounting": {
            "input_rows": dataset.input_rows,
            "evaluated_rows": len(dataset.records),
            "bonafide_trials": sum(item.label == "bonafide" for item in dataset.records),
            "spoof_trials": sum(item.label == "spoof" for item in dataset.records),
        },
        "cells": results,
        "coefficient_source": {
            "source_kind": provenance.source_kind,
            "source_name": provenance.source_name,
            "source_url": provenance.source_url,
            "coefficient_artifact_name": provenance.coefficient_artifact_name,
            "coefficient_artifact_sha256": provenance.coefficient_artifact_sha256,
        },
        "limitations": [
            "This command evaluates operator-supplied CM scores; it does not run a model or download challenge data.",
            "C012 cells are copied from a separately obtained artifact and are hash-bound, not authenticated by VoxRigor.",
            "Null C012 triples mean the corresponding coefficient cell was unavailable.",
            "The result is not an official challenge submission or leaderboard result until exact official reference parity is independently demonstrated.",
            "Dataset access, permitted use, participant consent, privacy and redistribution rights are outside this command and must be verified separately.",
        ],
    }
