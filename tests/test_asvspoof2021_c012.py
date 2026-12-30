from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from voxrigor.benchmarking.asvspoof2021 import import_asvspoof2021_cm
from voxrigor.benchmarking.asvspoof2021_c012 import (
    ASVspoofC012CostModel,
    ASVspoofC012GeneratedArtifact,
    ASVspoofC012GeneratedCell,
    build_decomposed_c012_provenance,
    generate_asvspoof2021_decomposed_c012,
    import_asvspoof2021_asv_scores,
    validate_generated_c012_binding,
)
from voxrigor.benchmarking.asvspoof2021_decomposed import (
    ASVspoofC012Cell,
    ASVspoofDecomposedC012Provenance,
)
from voxrigor.benchmarking.dataset import load_score_dataset
from voxrigor.benchmarking.errors import MetricError, ScoreFileError
from voxrigor.benchmarking.models import ScoreDirection


def _write_la_inputs(tmp_path: Path) -> tuple[Path, Path]:
    protocol = tmp_path / "LA-ASV-protocol.txt"
    scores = tmp_path / "LA-ASV-scores.txt"
    protocol.write_text(
        "\n".join(
            [
                "spk1 t1 none ita_tx - target notrim eval",
                "spk2 t2 none ita_tx - target notrim eval",
                "spk3 n1 none ita_tx - nontarget notrim eval",
                "spk4 n2 none ita_tx - nontarget notrim eval",
                "spk5 s1 none ita_tx A07 spoof notrim eval",
                "spk6 s2 none ita_tx A07 spoof notrim eval",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    scores.write_text(
        "\n".join(
            [
                "asv1 t1 0.9",
                "asv1 t2 0.8",
                "asv1 n1 0.2",
                "asv1 n2 0.1",
                "asv1 s1 0.3",
                "asv1 s2 0.1",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    return protocol, scores


def _build_la(tmp_path: Path, direction: ScoreDirection = ScoreDirection.HIGHER_IS_GENUINE):
    protocol, scores = _write_la_inputs(tmp_path)
    dataset = import_asvspoof2021_asv_scores(
        protocol,
        scores,
        track="LA",
        subset="eval",
        score_direction=direction,
    )
    return dataset, generate_asvspoof2021_decomposed_c012(dataset)


def test_asv_protocol_and_scores_are_joined_by_trial_id(tmp_path: Path) -> None:
    dataset, artifact = _build_la(tmp_path)
    cell = next(
        item
        for item in artifact.cells
        if item.row_factor == "A07" and item.column_factor == "none"
    )
    assert len(dataset.records) == 6
    assert cell.target_trials == 2
    assert cell.nontarget_trials == 2
    assert cell.spoof_trials == 2
    assert cell.status == "computed"
    assert cell.asv_eer_threshold_normalized_higher_is_genuine == pytest.approx(0.2)


def test_generated_c012_matches_organizer_cost_equations(tmp_path: Path) -> None:
    _, artifact = _build_la(tmp_path)
    cell = next(
        item
        for item in artifact.cells
        if item.row_factor == "A07" and item.column_factor == "none"
    )
    assert cell.pfa_asv == pytest.approx(0.5)
    assert cell.pmiss_asv == pytest.approx(0.0)
    assert cell.pfa_spoof_asv == pytest.approx(0.5)
    assert cell.c0 == pytest.approx(0.0475)
    assert cell.c1 == pytest.approx(0.893)
    assert cell.c2 == pytest.approx(0.25)


def test_attack_factor_filters_spoof_trials_only(tmp_path: Path) -> None:
    _, artifact = _build_la(tmp_path)
    attack_cell = next(
        item
        for item in artifact.cells
        if item.row_factor == "A07" and item.column_factor == "none"
    )
    absent_attack_cell = next(
        item
        for item in artifact.cells
        if item.row_factor == "A08" and item.column_factor == "none"
    )
    assert (attack_cell.target_trials, attack_cell.nontarget_trials, attack_cell.spoof_trials) == (
        2,
        2,
        2,
    )
    assert absent_attack_cell.target_trials == 2
    assert absent_attack_cell.nontarget_trials == 2
    assert absent_attack_cell.spoof_trials == 0
    assert absent_attack_cell.status == "missing_class"
    assert absent_attack_cell.c0 is None


def test_lower_is_genuine_scores_are_normalized_consistently(tmp_path: Path) -> None:
    protocol, score_path = _write_la_inputs(tmp_path)
    rows = score_path.read_text(encoding="utf-8").splitlines()
    inverted = [
        f"{parts[0]} {parts[1]} {1.0 - float(parts[2])}"
        for parts in (line.split() for line in rows)
    ]
    score_path.write_text("\n".join(inverted) + "\n", encoding="utf-8")
    dataset = import_asvspoof2021_asv_scores(
        protocol,
        score_path,
        track="LA",
        subset="eval",
        score_direction=ScoreDirection.LOWER_IS_GENUINE,
    )
    artifact = generate_asvspoof2021_decomposed_c012(dataset)
    cell = next(
        item
        for item in artifact.cells
        if item.row_factor == "A07" and item.column_factor == "none"
    )
    assert cell.asv_eer_threshold_normalized_higher_is_genuine == pytest.approx(-0.8)
    assert cell.c0 == pytest.approx(0.0475)
    assert cell.c1 == pytest.approx(0.893)
    assert cell.c2 == pytest.approx(0.25)


def test_organizer_eer_threshold_tie_order_is_stable(tmp_path: Path) -> None:
    protocol, scores = _write_la_inputs(tmp_path)
    records = protocol.read_text(encoding="utf-8").splitlines()
    records[0] = "spk1 t1 none ita_tx - target notrim eval"
    records[1] = "spk2 t2 none ita_tx - target notrim eval"
    protocol.write_text("\n".join(records) + "\n", encoding="utf-8")
    score_rows = [
        "asv1 t1 0.5",
        "asv1 t2 0.9",
        "asv1 n1 0.1",
        "asv1 n2 0.5",
        "asv1 s1 0.7",
        "asv1 s2 0.8",
    ]
    scores.write_text("\n".join(score_rows) + "\n", encoding="utf-8")
    dataset = import_asvspoof2021_asv_scores(
        protocol,
        scores,
        track="LA",
        subset="eval",
        score_direction=ScoreDirection.HIGHER_IS_GENUINE,
    )
    artifact = generate_asvspoof2021_decomposed_c012(dataset)
    cell = next(
        item
        for item in artifact.cells
        if item.row_factor == "A07" and item.column_factor == "none"
    )
    # The first minimum-distance point from the organizer's stable DET curve is 0.5.
    assert cell.asv_eer_threshold_normalized_higher_is_genuine == pytest.approx(0.5)
    assert cell.pfa_asv == pytest.approx(0.5)
    assert cell.pmiss_asv == pytest.approx(0.0)


def test_import_rejects_missing_or_unexpected_score_ids(tmp_path: Path) -> None:
    protocol, scores = _write_la_inputs(tmp_path)
    lines = scores.read_text(encoding="utf-8").splitlines()[:-1]
    scores.write_text("\n".join(lines) + "\n", encoding="utf-8")
    with pytest.raises(ScoreFileError, match="trial IDs do not match"):
        import_asvspoof2021_asv_scores(
            protocol,
            scores,
            track="LA",
            subset="eval",
            score_direction=ScoreDirection.HIGHER_IS_GENUINE,
        )


def test_import_rejects_duplicate_asv_score_ids(tmp_path: Path) -> None:
    protocol, scores = _write_la_inputs(tmp_path)
    scores.write_text(
        scores.read_text(encoding="utf-8") + "asv1 t1 0.4\n",
        encoding="utf-8",
    )
    with pytest.raises(ScoreFileError, match="duplicate trial ID"):
        import_asvspoof2021_asv_scores(
            protocol,
            scores,
            track="LA",
            subset="eval",
            score_direction=ScoreDirection.HIGHER_IS_GENUINE,
        )


def test_cost_model_rejects_inconsistent_prior_probabilities() -> None:
    with pytest.raises(ValueError, match="sum to one"):
        ASVspoofC012CostModel(p_spoof=0.1, p_target=0.8, p_nontarget=0.2)


def test_artifact_requires_complete_official_factor_grid() -> None:
    cell = ASVspoofC012GeneratedCell(
        row_factor="A07",
        column_factor="none",
        target_trials=1,
        nontarget_trials=1,
        spoof_trials=1,
        status="missing_class",
        reason="fixture",
    )
    with pytest.raises(ValueError, match="complete official factor grid"):
        ASVspoofC012GeneratedArtifact(
            schema_version="0.1",
            metric="asvspoof2021-decomposed-c012-generation",
            track="LA",
            subset="eval",
            protocol_id="asvspoof2021-la-asv-eval",
            evaluation_package_commit="9b33f5eca887bd3bf629e3fb79428cd9bb7ac972",
            source_url="https://example.invalid/official",
            asv_protocol_file_sha256="a" * 64,
            asv_score_file_sha256="b" * 64,
            score_direction=ScoreDirection.HIGHER_IS_GENUINE,
            cost_model=ASVspoofC012CostModel(),
            cells=[cell],
            limitations=["synthetic fixture"],
        )


def test_generated_artifact_and_provenance_are_value_bound(tmp_path: Path) -> None:
    _, artifact = _build_la(tmp_path)
    artifact_path = tmp_path / "generated-c012.json"
    artifact_path.write_text(artifact.model_dump_json(indent=2), encoding="utf-8")
    # The CM score dataset is validated elsewhere; this fixture only constructs
    # the hash-bound provenance needed to exercise the generated-artifact check.
    cells = [
        ASVspoofC012Cell(
            row_factor=item.row_factor,
            column_factor=item.column_factor,
            c0=item.c0,
            c1=item.c1,
            c2=item.c2,
        )
        for item in artifact.cells
    ]
    provenance = ASVspoofDecomposedC012Provenance(
        schema_version="0.1",
        metric="asvspoof2021-min-tdcf-decomposed",
        track="LA",
        subset="eval",
        protocol_id="asvspoof2021-la-cm-eval",
        score_file_sha256="c" * 64,
        cells=cells,
        source_kind="recomputed_from_asv_scores",
        source_name="synthetic fixture",
        source_url="https://example.invalid",
        evaluation_package_commit="9b33f5eca887bd3bf629e3fb79428cd9bb7ac972",
        coefficient_artifact_name=artifact_path.name,
        coefficient_artifact_sha256=hashlib.sha256(
            artifact_path.read_bytes()
        ).hexdigest(),
    )
    validate_generated_c012_binding(artifact_path, provenance)

    altered = provenance.model_copy(
        update={
            "cells": [
                cells[0].model_copy(update={"c0": 0.123}),
                *cells[1:],
            ]
        }
    )
    with pytest.raises(MetricError, match="values do not match"):
        validate_generated_c012_binding(artifact_path, altered)



def _write_pa_inputs(tmp_path: Path) -> tuple[Path, Path]:
    protocol = tmp_path / "PA-ASV-protocol.txt"
    scores = tmp_path / "PA-ASV-scores.txt"
    protocol.write_text(
        "\n".join(
            [
                "spk1 t1 R1 M1 d1 r1 m1 s2 c2 target notrim eval",
                "spk2 t2 R2 M2 d2 r1 m1 s2 c2 target notrim eval",
                "spk3 n1 R1 M1 d1 r1 m1 s2 c2 nontarget notrim eval",
                "spk4 n2 R2 M2 d2 r1 m1 s2 c2 nontarget notrim eval",
                "spk5 s1 R1 M1 d1 r1 m1 s2 c2 spoof notrim eval",
                "spk6 s2 R1 M1 d1 r2 m1 s2 c2 spoof notrim eval",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    scores.write_text(
        "\n".join(
            [
                "asv1 t1 0.9",
                "asv1 t2 0.8",
                "asv1 n1 0.2",
                "asv1 n2 0.1",
                "asv1 s1 0.3",
                "asv1 s2 0.1",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    return protocol, scores


def test_pa_factor_applicability_matches_organizer_grouping(tmp_path: Path) -> None:
    protocol, scores = _write_pa_inputs(tmp_path)
    dataset = import_asvspoof2021_asv_scores(
        protocol,
        scores,
        track="PA",
        subset="eval",
        score_direction=ScoreDirection.HIGHER_IS_GENUINE,
    )
    artifact = generate_asvspoof2021_decomposed_c012(dataset)

    asv_room_cell = next(
        cell for cell in artifact.cells if cell.row_factor == "R1" and cell.column_factor == "r1"
    )
    assert (
        asv_room_cell.target_trials,
        asv_room_cell.nontarget_trials,
        asv_room_cell.spoof_trials,
    ) == (1, 1, 1)

    distance_cell = next(
        cell for cell in artifact.cells if cell.row_factor == "D1" and cell.column_factor == "r1"
    )
    # D1 is a bona-fide-only row factor: target and nontarget are filtered by D1.
    # The spoof trials are unaffected by D1 and are filtered by the r1 column.
    assert (
        distance_cell.target_trials,
        distance_cell.nontarget_trials,
        distance_cell.spoof_trials,
    ) == (1, 1, 1)


def test_provenance_builder_requires_exact_artifact_bytes_and_cm_protocol(
    tmp_path: Path,
) -> None:
    _, artifact = _build_la(tmp_path)
    artifact_path = tmp_path / "generated-c012.json"
    artifact_path.write_text(artifact.model_dump_json(indent=2), encoding="utf-8")

    cm_protocol = tmp_path / "LA-CM-protocol.txt"
    cm_scores = tmp_path / "LA-CM-scores.txt"
    cm_protocol.write_text(
        "spk1 cm1 none ita_tx - bonafide notrim eval\n"
        "spk2 cm2 none ita_tx A07 spoof notrim eval\n",
        encoding="utf-8",
    )
    cm_scores.write_text("cm1 0.9\ncm2 0.1\n", encoding="utf-8")
    cm_result = import_asvspoof2021_cm(
        cm_protocol,
        cm_scores,
        tmp_path / "cm-import",
        track="LA",
        subset="eval",
        score_direction=ScoreDirection.HIGHER_IS_GENUINE,
    )
    cm_dataset = load_score_dataset(cm_result.manifest_path)
    provenance = build_decomposed_c012_provenance(artifact_path, cm_dataset, artifact)
    assert provenance.source_kind == "recomputed_from_asv_scores"

    altered = artifact.model_copy(update={"asv_score_file_sha256": "f" * 64})
    with pytest.raises(MetricError, match="does not match the supplied artifact"):
        build_decomposed_c012_provenance(artifact_path, cm_dataset, altered)


def test_generated_c012_validator_rejects_tampered_artifact_bytes(tmp_path: Path) -> None:
    _, artifact = _build_la(tmp_path)
    artifact_path = tmp_path / "generated-c012.json"
    artifact_path.write_text(artifact.model_dump_json(indent=2), encoding="utf-8")

    cm_protocol = tmp_path / "LA-CM-protocol.txt"
    cm_scores = tmp_path / "LA-CM-scores.txt"
    cm_protocol.write_text(
        "spk1 cm1 none ita_tx - bonafide notrim eval\\n"
        "spk2 cm2 none ita_tx A07 spoof notrim eval\\n",
        encoding="utf-8",
    )
    cm_scores.write_text("cm1 0.9\\ncm2 0.1\\n", encoding="utf-8")
    cm_result = import_asvspoof2021_cm(
        cm_protocol,
        cm_scores,
        tmp_path / "cm-import",
        track="LA",
        subset="eval",
        score_direction=ScoreDirection.HIGHER_IS_GENUINE,
    )
    cm_dataset = load_score_dataset(cm_result.manifest_path)
    provenance = build_decomposed_c012_provenance(artifact_path, cm_dataset, artifact)

    tampered = artifact.model_copy(update={"asv_score_file_sha256": "f" * 64})
    artifact_path.write_text(tampered.model_dump_json(indent=2), encoding="utf-8")
    with pytest.raises(MetricError, match="SHA-256 does not match"):
        validate_generated_c012_binding(artifact_path, provenance)
