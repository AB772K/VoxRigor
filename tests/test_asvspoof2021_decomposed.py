from __future__ import annotations

import hashlib
from dataclasses import replace
from pathlib import Path

import pytest

from voxrigor.benchmarking.asvspoof2021_decomposed import (
    ASVspoofC012Cell,
    ASVspoofDecomposedC012Provenance,
    _condition_values,
    evaluate_asvspoof2021_decomposed,
    expected_c012_pairs,
)
from voxrigor.benchmarking.dataset import ScoreDataset, ScoreTrial
from voxrigor.benchmarking.errors import MetricError
from voxrigor.benchmarking.models import BenchmarkTask, DatasetManifest, ScoreDirection


def _dataset(tmp_path: Path) -> ScoreDataset:
    rows = [
        ("b1", "bonafide", 0.9, "none", None),
        ("b2", "bonafide", 0.8, "none", None),
        ("b3", "bonafide", 0.2, "none", None),
        ("b4", "bonafide", 0.5, "none", None),
        ("s1", "spoof", 0.1, "none", "A07"),
        ("s2", "spoof", 0.3, "none", "A07"),
        ("s3", "spoof", 0.6, "none", "A07"),
        ("s4", "spoof", 0.7, "none", "A07"),
        ("b5", "bonafide", 0.95, "alaw", None),
        ("s5", "spoof", 0.99, "alaw", "A07"),
    ]
    records = tuple(
        ScoreTrial(
            trial_id=trial_id,
            label=label,
            score=score,
            split="eval",
            condition=f"codec={codec};transmission=ita_tx;trim=notrim",
            attack_species=attack,
            speaker_id=None,
            source_id=None,
        )
        for trial_id, label, score, codec, attack in rows
    )
    manifest = DatasetManifest(
        dataset_id="asvspoof2021-la-cm",
        dataset_name="ASVspoof 2021 LA countermeasure score import",
        dataset_version="2021",
        task=BenchmarkTask.PAD,
        protocol_id="asvspoof2021-la-cm-eval",
        score_file="scores.csv",
        score_file_sha256="a" * 64,
        evaluation_split="eval",
        score_direction=ScoreDirection.HIGHER_IS_GENUINE,
        source_url="https://www.asvspoof.org/index2021.html",
        license_name="ASVspoof 2021 terms; operator verified separately",
    )
    return ScoreDataset(
        manifest=manifest,
        manifest_path=tmp_path / "benchmark.json",
        score_path=tmp_path / "scores.csv",
        records=records,
        input_rows=len(records),
        other_split_rows=0,
        split_counts={"eval": len(records)},
        label_counts={"bonafide": 5, "spoof": 5},
        split_label_counts={"eval": {"bonafide": 5, "spoof": 5}},
        condition_counts={"codec=none": 8, "codec=alaw": 2},
        unknown_columns=(),
        group_overlap_counts={},
        score_file_sha256="a" * 64,
        manifest_sha256="b" * 64,
    )


def _provenance(track: str = "LA") -> ASVspoofDecomposedC012Provenance:
    pairs = expected_c012_pairs(track)
    return ASVspoofDecomposedC012Provenance(
        schema_version="0.1",
        metric="asvspoof2021-min-tdcf-decomposed",
        track=track,
        subset="eval",
        protocol_id=f"asvspoof2021-{track.lower()}-cm-eval",
        score_file_sha256="a" * 64,
        cells=[
            ASVspoofC012Cell(
                row_factor=row,
                column_factor=column,
                c0=0.1,
                c1=0.3,
                c2=0.6,
            )
            for row, column in pairs
        ],
        source_kind="operator_supplied",
        evaluation_package_commit="9b33f5eca887bd3bf629e3fb79428cd9bb7ac972",
        source_name="Synthetic test coefficient table",
        source_url="https://example.invalid/coefficients",
        coefficient_artifact_name="C012-test-fixture.npy",
        coefficient_artifact_sha256=hashlib.sha256(b"not an official artifact").hexdigest(),
    )


def _pa_dataset(tmp_path: Path) -> ScoreDataset:
    rows = [
        ("b1", "bonafide", 0.9, "asv_room=R1;asv_mic=M1;distance_to_asv=D1"),
        ("b2", "bonafide", 0.4, "asv_room=R2;asv_mic=M2;distance_to_asv=D2"),
        (
            "s1",
            "spoof",
            0.2,
            "asv_room=R1;asv_mic=M1;distance_to_asv=d1;"
            "attacker_room=r1;attacker_mic=m1;attacker_to_talker=c2;attacker_device=s2",
        ),
        (
            "s2",
            "spoof",
            0.1,
            "asv_room=R2;asv_mic=M2;distance_to_asv=d2;"
            "attacker_room=r2;attacker_mic=m2;attacker_to_talker=c3;attacker_device=s3",
        ),
    ]
    records = tuple(
        ScoreTrial(
            trial_id=trial_id,
            label=label,
            score=score,
            split="eval",
            condition=condition,
            attack_species="replay" if label == "spoof" else None,
            speaker_id=None,
            source_id=None,
        )
        for trial_id, label, score, condition in rows
    )
    manifest = DatasetManifest(
        dataset_id="asvspoof2021-pa-cm",
        dataset_name="ASVspoof 2021 PA countermeasure score import",
        dataset_version="2021",
        task=BenchmarkTask.PAD,
        protocol_id="asvspoof2021-pa-cm-eval",
        score_file="scores.csv",
        score_file_sha256="a" * 64,
        evaluation_split="eval",
        score_direction=ScoreDirection.HIGHER_IS_GENUINE,
        source_url="https://www.asvspoof.org/index2021.html",
        license_name="ASVspoof 2021 terms; operator verified separately",
    )
    return ScoreDataset(
        manifest=manifest,
        manifest_path=tmp_path / "benchmark.json",
        score_path=tmp_path / "scores.csv",
        records=records,
        input_rows=len(records),
        other_split_rows=0,
        split_counts={"eval": len(records)},
        label_counts={"bonafide": 2, "spoof": 2},
        split_label_counts={"eval": {"bonafide": 2, "spoof": 2}},
        condition_counts={"asv_room=R1": 2, "asv_room=R2": 2},
        unknown_columns=(),
        group_overlap_counts={},
        score_file_sha256="a" * 64,
        manifest_sha256="b" * 64,
    )


def test_la_decomposed_metrics_match_hand_calculated_cell(tmp_path: Path) -> None:
    dataset = _dataset(tmp_path)
    result = evaluate_asvspoof2021_decomposed(dataset, _provenance())

    cell = next(
        item
        for item in result["cells"]
        if item["row_factor"] == "A07" and item["column_factor"] == "none"
    )
    assert cell["bonafide_trials"] == 4
    assert cell["spoof_trials"] == 4
    assert cell["stepwise_eer"] == pytest.approx(0.5)
    assert cell["minimum_normalized_tdcf"] == pytest.approx(0.625)
    assert cell["tdcf_status"] == "computed"

    pooled = next(
        item
        for item in result["cells"]
        if item["row_factor"] == "Pooled" and item["column_factor"] == "Pooled"
    )
    assert pooled["bonafide_trials"] == 5
    assert pooled["spoof_trials"] == 5


def test_la_attack_factor_only_filters_spoof_trials(tmp_path: Path) -> None:
    result = evaluate_asvspoof2021_decomposed(_dataset(tmp_path), _provenance())
    cell = next(
        item
        for item in result["cells"]
        if item["row_factor"] == "A07" and item["column_factor"] == "none"
    )
    # All four bona-fide trials stay in the A07 row; only spoof trials are
    # restricted by attack species, as in the official LA factor definition.
    assert cell["bonafide_trials"] == 4
    assert cell["spoof_trials"] == 4


def test_decomposed_evaluator_requires_complete_coefficient_grid(tmp_path: Path) -> None:
    provenance = _provenance()
    incomplete = provenance.model_copy(update={"cells": provenance.cells[:-1]})
    with pytest.raises(MetricError, match="complete official factor grid"):
        evaluate_asvspoof2021_decomposed(_dataset(tmp_path), incomplete)


def test_decomposed_c012_grid_dimensions_match_pinned_protocol() -> None:
    assert len(expected_c012_pairs("LA")) == 14 * 8
    assert len(expected_c012_pairs("PA")) == 19 * 25


def test_c012_cell_rejects_partial_coefficient_triple() -> None:
    with pytest.raises(ValueError, match="supplied together"):
        ASVspoofC012Cell(
            row_factor="A07",
            column_factor="none",
            c0=0.1,
            c1=None,
            c2=0.6,
        )


def test_pa_factor_applicability_and_condition_counts(tmp_path: Path) -> None:
    result = evaluate_asvspoof2021_decomposed(_pa_dataset(tmp_path), _provenance("PA"))

    asv_environment_cell = next(
        item
        for item in result["cells"]
        if item["row_factor"] == "R1" and item["column_factor"] == "r1"
    )
    assert asv_environment_cell["bonafide_trials"] == 1
    assert asv_environment_cell["spoof_trials"] == 1

    bona_fide_distance_cell = next(
        item
        for item in result["cells"]
        if item["row_factor"] == "D1" and item["column_factor"] == "d1"
    )
    assert bona_fide_distance_cell["bonafide_trials"] == 1
    assert bona_fide_distance_cell["spoof_trials"] == 1


def test_null_c012_cell_keeps_eer_and_marks_tdcf_unavailable(tmp_path: Path) -> None:
    provenance = _provenance()
    cells = [
        cell.model_copy(update={"c0": None, "c1": None, "c2": None}) for cell in provenance.cells
    ]
    provenance = provenance.model_copy(update={"cells": cells})
    result = evaluate_asvspoof2021_decomposed(_dataset(tmp_path), provenance)
    pooled = next(
        item
        for item in result["cells"]
        if item["row_factor"] == "Pooled" and item["column_factor"] == "Pooled"
    )
    assert pooled["stepwise_eer"] is not None
    assert pooled["minimum_normalized_tdcf"] is None
    assert pooled["tdcf_status"] == "coefficients_not_available"


def test_decomposed_evaluator_rejects_score_hash_mismatch(tmp_path: Path) -> None:
    provenance = _provenance().model_copy(update={"score_file_sha256": "c" * 64})
    with pytest.raises(MetricError, match="different score-file SHA-256"):
        evaluate_asvspoof2021_decomposed(_dataset(tmp_path), provenance)


def test_decomposed_evaluator_rejects_protocol_mismatch(tmp_path: Path) -> None:
    provenance = _provenance().model_copy(update={"protocol_id": "asvspoof2021-pa-cm-eval"})
    with pytest.raises(MetricError, match="protocol_id"):
        evaluate_asvspoof2021_decomposed(_dataset(tmp_path), provenance)


def test_provenance_rejects_duplicate_condition_cells() -> None:
    provenance = _provenance()
    payload = provenance.model_dump()
    payload["cells"] = [provenance.cells[0].model_dump(), provenance.cells[0].model_dump()]
    with pytest.raises(ValueError, match="must be unique"):
        ASVspoofDecomposedC012Provenance.model_validate(payload)


def test_provenance_requires_explicit_schema_and_coefficient_fields() -> None:
    with pytest.raises(ValueError):
        ASVspoofC012Cell(row_factor="A07", column_factor="none", c0=0.1, c1=0.3)


def test_condition_parser_rejects_duplicate_keys() -> None:
    with pytest.raises(MetricError, match="duplicate key"):
        _condition_values("codec=none;codec=alaw")


def test_condition_parser_preserves_trimmed_values_and_skips_empty_tokens() -> None:
    assert _condition_values("codec = none;;trim= notrim ") == {
        "codec": "none",
        "trim": "notrim",
    }


def test_factor_grid_rejects_unsupported_track() -> None:
    with pytest.raises(MetricError, match="only ASVspoof 2021 LA and PA"):
        expected_c012_pairs("DF")


def test_tdcf_reports_missing_class_for_empty_spoof_partition(tmp_path: Path) -> None:
    dataset = _dataset(tmp_path)
    bona_fide_only = replace(
        dataset, records=tuple(row for row in dataset.records if row.label == "bonafide")
    )
    result = evaluate_asvspoof2021_decomposed(bona_fide_only, _provenance())
    cell = next(
        item
        for item in result["cells"]
        if item["row_factor"] == "A07" and item["column_factor"] == "none"
    )
    assert cell["bonafide_trials"] == 4
    assert cell["spoof_trials"] == 0
    assert cell["stepwise_eer"] is None
    assert cell["minimum_normalized_tdcf"] is None
    assert cell["tdcf_status"] == "missing_class"


def test_decomposed_evaluator_rejects_wrong_task(tmp_path: Path) -> None:
    dataset = _dataset(tmp_path)
    manifest = dataset.manifest.model_copy(update={"task": BenchmarkTask.ASV})
    with pytest.raises(MetricError, match="requires a PAD score manifest"):
        evaluate_asvspoof2021_decomposed(replace(dataset, manifest=manifest), _provenance())


def test_decomposed_evaluator_rejects_wrong_dataset_id(tmp_path: Path) -> None:
    dataset = _dataset(tmp_path)
    manifest = dataset.manifest.model_copy(update={"dataset_id": "other-dataset"})
    with pytest.raises(MetricError, match="track does not match"):
        evaluate_asvspoof2021_decomposed(replace(dataset, manifest=manifest), _provenance())


def test_decomposed_evaluator_rejects_wrong_split(tmp_path: Path) -> None:
    dataset = _dataset(tmp_path)
    manifest = dataset.manifest.model_copy(update={"evaluation_split": "progress"})
    with pytest.raises(MetricError, match="subset does not match"):
        evaluate_asvspoof2021_decomposed(replace(dataset, manifest=manifest), _provenance())


def test_provenance_rejects_invalid_url_and_wrong_reference_revision() -> None:
    payload = _provenance().model_dump()
    payload["source_url"] = "not-a-url"
    with pytest.raises(ValueError, match="source_url"):
        ASVspoofDecomposedC012Provenance.model_validate(payload)

    payload = _provenance().model_dump()
    payload["evaluation_package_commit"] = "0" * 40
    with pytest.raises(ValueError):
        ASVspoofDecomposedC012Provenance.model_validate(payload)


def test_provenance_requires_all_c012_values_to_be_explicit() -> None:
    payload = _provenance().model_dump()
    payload["cells"][0].pop("c2")
    with pytest.raises(ValueError):
        ASVspoofDecomposedC012Provenance.model_validate(payload)


def test_decomposed_evaluator_normalizes_lower_is_genuine_scores(tmp_path: Path) -> None:
    dataset = _dataset(tmp_path)
    # Invert the underlying score values as well as the declared direction so
    # the normalized higher-is-genuine scores are identical to the first fixture.
    inverted_records = tuple(replace(row, score=1.0 - row.score) for row in dataset.records)
    manifest = dataset.manifest.model_copy(
        update={"score_direction": ScoreDirection.LOWER_IS_GENUINE}
    )
    result = evaluate_asvspoof2021_decomposed(
        replace(dataset, records=inverted_records, manifest=manifest),
        _provenance(),
    )
    cell = next(
        item
        for item in result["cells"]
        if item["row_factor"] == "A07" and item["column_factor"] == "none"
    )
    assert cell["stepwise_eer"] == pytest.approx(0.5)
    assert cell["minimum_normalized_tdcf"] == pytest.approx(0.625)
    assert cell["eer_threshold_normalized_higher_is_genuine"] < 0


def test_provenance_requires_schema_version_and_metric_identifier() -> None:
    payload = _provenance().model_dump()
    payload.pop("schema_version")
    with pytest.raises(ValueError):
        ASVspoofDecomposedC012Provenance.model_validate(payload)

    payload = _provenance().model_dump()
    payload.pop("metric")
    with pytest.raises(ValueError):
        ASVspoofDecomposedC012Provenance.model_validate(payload)


def test_decomposed_evaluator_rejects_invalid_tdcf_result_payload(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import voxrigor.benchmarking.asvspoof2021_decomposed as decomposed

    monkeypatch.setattr(
        decomposed,
        "compute_asvspoof2021_min_tdcf",
        lambda *args, **kwargs: {
            "minimum_normalized_tdcf": "not-a-number",
            "threshold_normalized_higher_is_genuine": 0.5,
        },
    )
    result = evaluate_asvspoof2021_decomposed(_dataset(tmp_path), _provenance())
    cell = next(
        item
        for item in result["cells"]
        if item["row_factor"] == "A07" and item["column_factor"] == "none"
    )
    assert cell["minimum_normalized_tdcf"] is None
    assert cell["tdcf_status"] == "unavailable: ASVspoof min t-DCF returned invalid numeric values"
