"""Pooled ASVspoof 2021 min t-DCF evaluation with bound C012 provenance.

This module deliberately supports only the organizer's pooled LA/PA protocol.
DF is EER-only in the official 2021 evaluation package. Condition-decomposed
tables and C012 generation from ASV score files are not implemented here.
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from typing import Literal
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict, Field, field_validator

from voxrigor.benchmarking.dataset import ScoreDataset, ScoreTrial
from voxrigor.benchmarking.errors import MetricError
from voxrigor.benchmarking.models import BenchmarkTask, ScoreDirection

ASVSPOOF2021_EVALUATION_PACKAGE_COMMIT = "9b33f5eca887bd3bf629e3fb79428cd9bb7ac972"


class ASVspoofC012Provenance(BaseModel):
    """Operator-supplied C012 values tied to one track, split and score file."""

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["0.1"] = "0.1"
    metric: Literal["asvspoof2021-min-tdcf-pooled"] = "asvspoof2021-min-tdcf-pooled"
    track: Literal["LA", "PA"]
    subset: Literal["eval", "progress"]
    condition: Literal["Pooled"] = "Pooled"
    protocol_id: str = Field(min_length=1, max_length=120)
    score_file_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    c0: float = Field(ge=0.0, allow_inf_nan=False)
    c1: float = Field(ge=0.0, allow_inf_nan=False)
    c2: float = Field(ge=0.0, allow_inf_nan=False)
    source_kind: Literal[
        "official_precomputed",
        "recomputed_from_official_asv_scores",
        "operator_supplied",
    ]
    source_name: str = Field(min_length=1, max_length=240)
    source_url: str = Field(min_length=1, max_length=1000)
    evaluation_package_commit: str = Field(
        default=ASVSPOOF2021_EVALUATION_PACKAGE_COMMIT,
        pattern=r"^9b33f5eca887bd3bf629e3fb79428cd9bb7ac972$",
    )
    coefficient_artifact_name: str = Field(min_length=1, max_length=240)
    coefficient_artifact_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")

    @field_validator("source_url")
    @classmethod
    def validate_source_url(cls, value: str) -> str:
        parsed = urlparse(value)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("source_url must be an http or https URL")
        return value


def validate_c012_provenance(dataset: ScoreDataset, provenance: ASVspoofC012Provenance) -> None:
    """Bind coefficients to the imported track, protocol, subset and exact score file."""

    manifest = dataset.manifest
    expected_dataset_id = f"asvspoof2021-{provenance.track.lower()}-cm"
    expected_protocol_id = f"asvspoof2021-{provenance.track.lower()}-cm-{provenance.subset}"
    if manifest.task is not BenchmarkTask.PAD:
        raise MetricError("ASVspoof 2021 min t-DCF requires a PAD score manifest")
    if manifest.dataset_id != expected_dataset_id:
        raise MetricError("C012 track does not match the imported ASVspoof dataset")
    if manifest.evaluation_split != provenance.subset:
        raise MetricError("C012 subset does not match the imported evaluation split")
    if manifest.protocol_id != provenance.protocol_id:
        raise MetricError("C012 protocol_id does not match the imported manifest")
    if provenance.protocol_id != expected_protocol_id:
        raise MetricError("C012 protocol_id is not the expected pooled track protocol")
    if dataset.score_file_sha256 != provenance.score_file_sha256:
        raise MetricError("C012 provenance is bound to a different score-file SHA-256")


def compute_asvspoof2021_min_tdcf(
    records: Iterable[ScoreTrial],
    direction: ScoreDirection,
    *,
    c0: float,
    c1: float,
    c2: float,
) -> dict[str, object]:
    """Compute pooled normalized min t-DCF and stepwise EER using official semantics.

    Events are stably sorted after concatenating bona-fide scores before spoof
    scores. This preserves the organizer reference implementation's tie order.
    The initial operating point uses the reference package's min-score minus
    0.001 sentinel threshold. Larger normalized scores always mean bona fide.
    """

    coefficients = (c0, c1, c2)
    if any(not math.isfinite(value) or value < 0 for value in coefficients):
        raise MetricError("C0, C1 and C2 must be finite, non-negative values")
    normalization_default = c0 + min(c1, c2)
    if normalization_default <= 0:
        raise MetricError("C012 normalization denominator must be greater than zero")

    if not isinstance(direction, ScoreDirection):
        try:
            direction = ScoreDirection(direction)
        except (TypeError, ValueError) as exc:
            raise MetricError("Unsupported score direction") from exc

    selected = list(records)
    bona_fide = [
        row.score if direction is ScoreDirection.HIGHER_IS_GENUINE else -row.score
        for row in selected
        if row.label == "bonafide"
    ]
    spoof = [
        row.score if direction is ScoreDirection.HIGHER_IS_GENUINE else -row.score
        for row in selected
        if row.label == "spoof"
    ]
    if not bona_fide or not spoof:
        raise MetricError("ASVspoof min t-DCF requires both bona-fide and spoof trials")
    if len(set(bona_fide + spoof)) < 3:
        raise MetricError("ASVspoof min t-DCF requires soft scores with at least three values")

    # Python's sort is stable, matching NumPy mergesort used by the official
    # package. Constructing bona-fide entries first mirrors its concatenation.
    events = [(score, True) for score in bona_fide]
    events.extend((score, False) for score in spoof)
    events.sort(key=lambda item: item[0])

    thresholds = [events[0][0] - 0.001]
    false_rejection_rates = [0.0]
    false_acceptance_rates = [1.0]
    bona_fide_seen = 0
    spoof_seen = 0
    for score, is_bona_fide in events:
        if is_bona_fide:
            bona_fide_seen += 1
        else:
            spoof_seen += 1
        thresholds.append(score)
        false_rejection_rates.append(bona_fide_seen / len(bona_fide))
        false_acceptance_rates.append((len(spoof) - spoof_seen) / len(spoof))

    normalized_costs = [
        (c0 + c1 * miss_rate + c2 * false_acceptance_rate) / normalization_default
        for miss_rate, false_acceptance_rate in zip(
            false_rejection_rates, false_acceptance_rates, strict=True
        )
    ]
    min_index = min(range(len(normalized_costs)), key=normalized_costs.__getitem__)
    eer_index = min(
        range(len(false_rejection_rates)),
        key=lambda index: abs(false_rejection_rates[index] - false_acceptance_rates[index]),
    )
    eer = (false_rejection_rates[eer_index] + false_acceptance_rates[eer_index]) / 2

    return {
        "metric": "ASVspoof 2021 pooled normalized min t-DCF",
        "metric_implementation": "voxrigor-asvspoof2021-pooled-min-tdcf-0.1",
        "minimum_normalized_tdcf": normalized_costs[min_index],
        "threshold_normalized_higher_is_genuine": thresholds[min_index],
        "stepwise_eer": eer,
        "eer_threshold_normalized_higher_is_genuine": thresholds[eer_index],
        "eer_method": "organizer stepwise DET curve; nearest miss/false-accept point",
        "score_direction": direction.value,
        "class_counts": {"bonafide": len(bona_fide), "spoof": len(spoof)},
        "coefficients": {"c0": c0, "c1": c1, "c2": c2},
        "normalization_default": normalization_default,
        "condition": "Pooled",
        "limitations": [
            "Only pooled LA and PA are supported; DF is EER-only in the official 2021 package.",
            "This pooled command reports one pooled result; use the decomposed command for per-condition tables.",
            "C012 values must be exact for the selected track, subset and official ASV setup.",
            "VoxRigor verifies file hashes and declared metadata, not the authenticity or correctness of externally supplied C012 values.",
        ],
    }


def evaluate_asvspoof2021_min_tdcf(
    dataset: ScoreDataset, provenance: ASVspoofC012Provenance
) -> dict[str, object]:
    """Validate the coefficient binding and evaluate one imported score dataset."""

    validate_c012_provenance(dataset, provenance)
    return compute_asvspoof2021_min_tdcf(
        dataset.records,
        dataset.manifest.score_direction,
        c0=provenance.c0,
        c1=provenance.c1,
        c2=provenance.c2,
    )
