from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from voxrigor.benchmarking.asvspoof2021_tdcf import (
    ASVSPOOF2021_EVALUATION_PACKAGE_COMMIT,
    ASVspoofC012Provenance,
    compute_asvspoof2021_min_tdcf,
)
from voxrigor.benchmarking.dataset import ScoreTrial
from voxrigor.benchmarking.errors import MetricError
from voxrigor.benchmarking.models import ScoreDirection
from voxrigor.cli import app


def _rows() -> list[ScoreTrial]:
    values = [
        ("b1", "bonafide", 0.9),
        ("b2", "bonafide", 0.8),
        ("b3", "bonafide", 0.2),
        ("b4", "bonafide", 0.5),
        ("s1", "spoof", 0.1),
        ("s2", "spoof", 0.3),
        ("s3", "spoof", 0.6),
        ("s4", "spoof", 0.7),
    ]
    return [
        ScoreTrial(trial, label, score, "eval", "pooled", None, None, None)
        for trial, label, score in values
    ]


def test_pooled_min_tdcf_matches_reference_stepwise_fixture() -> None:
    result = compute_asvspoof2021_min_tdcf(
        _rows(),
        ScoreDirection.HIGHER_IS_GENUINE,
        c0=0.1,
        c1=0.3,
        c2=0.6,
    )

    assert result["minimum_normalized_tdcf"] == pytest.approx(0.625)
    assert result["threshold_normalized_higher_is_genuine"] == pytest.approx(0.7)
    assert result["stepwise_eer"] == pytest.approx(0.5)
    assert result["eer_threshold_normalized_higher_is_genuine"] == pytest.approx(0.5)
    assert result["class_counts"] == {"bonafide": 4, "spoof": 4}


def test_pooled_min_tdcf_is_invariant_to_declared_score_orientation() -> None:
    inverted_rows = [
        ScoreTrial(
            row.trial_id,
            row.label,
            -row.score,
            row.split,
            row.condition,
            row.attack_species,
            row.speaker_id,
            row.source_id,
        )
        for row in _rows()
    ]
    higher = compute_asvspoof2021_min_tdcf(
        _rows(), ScoreDirection.HIGHER_IS_GENUINE, c0=0.1, c1=0.3, c2=0.6
    )
    lower = compute_asvspoof2021_min_tdcf(
        inverted_rows, ScoreDirection.LOWER_IS_GENUINE, c0=0.1, c1=0.3, c2=0.6
    )
    assert lower["minimum_normalized_tdcf"] == higher["minimum_normalized_tdcf"]
    assert (
        lower["threshold_normalized_higher_is_genuine"]
        == higher["threshold_normalized_higher_is_genuine"]
    )


def test_min_tdcf_rejects_invalid_coefficients_and_inadequate_scores() -> None:
    with pytest.raises(MetricError, match="finite, non-negative"):
        compute_asvspoof2021_min_tdcf(
            _rows(), ScoreDirection.HIGHER_IS_GENUINE, c0=-0.1, c1=0.3, c2=0.6
        )
    with pytest.raises(MetricError, match="denominator"):
        compute_asvspoof2021_min_tdcf(
            _rows(), ScoreDirection.HIGHER_IS_GENUINE, c0=0.0, c1=0.0, c2=0.0
        )
    one_class = _rows()[:4]
    with pytest.raises(MetricError, match="both bona-fide and spoof"):
        compute_asvspoof2021_min_tdcf(
            one_class, ScoreDirection.HIGHER_IS_GENUINE, c0=0.1, c1=0.3, c2=0.6
        )


def test_c012_provenance_rejects_df_and_unknown_fields() -> None:
    payload = {
        "track": "DF",
        "subset": "eval",
        "protocol_id": "asvspoof2021-df-cm-eval",
        "score_file_sha256": "a" * 64,
        "c0": 0.1,
        "c1": 0.3,
        "c2": 0.6,
        "source_kind": "operator_supplied",
        "source_name": "fixture",
        "source_url": "https://example.invalid/coefficients",
        "coefficient_artifact_name": "fixture.npy",
        "coefficient_artifact_sha256": "b" * 64,
    }
    with pytest.raises(ValueError):
        ASVspoofC012Provenance.model_validate(payload)
    payload["track"] = "LA"
    payload["unexpected"] = True
    with pytest.raises(ValueError):
        ASVspoofC012Provenance.model_validate(payload)


def test_min_tdcf_cli_binds_coefficients_to_exact_imported_scores(tmp_path: Path) -> None:
    runner = CliRunner()
    protocol = tmp_path / "trial_metadata.txt"
    score_file = tmp_path / "score.txt"
    imported_dir = tmp_path / "imported"
    protocol.write_text(
        "SPK1 LA_E_01 alaw ita_tx - bonafide notrim eval\n"
        "SPK2 LA_E_02 alaw ita_tx A07 spoof notrim eval\n"
        "SPK3 LA_E_03 gsm loc_tx - bonafide notrim eval\n"
        "SPK4 LA_E_04 gsm loc_tx A08 spoof notrim eval\n"
        "SPK5 LA_E_05 pstn mad_tx - bonafide notrim eval\n"
        "SPK6 LA_E_06 pstn mad_tx A09 spoof notrim eval\n"
        "SPK7 LA_E_07 opus sin_tx - bonafide notrim eval\n"
        "SPK8 LA_E_08 opus sin_tx A10 spoof notrim eval\n",
        encoding="utf-8",
    )
    score_file.write_text(
        "LA_E_01 0.9\nLA_E_02 0.1\nLA_E_03 0.8\nLA_E_04 0.3\n"
        "LA_E_05 0.2\nLA_E_06 0.6\nLA_E_07 0.5\nLA_E_08 0.7\n",
        encoding="utf-8",
    )

    imported = runner.invoke(
        app,
        [
            "benchmark",
            "import-asvspoof2021-cm",
            str(protocol),
            str(score_file),
            "--track",
            "LA",
            "--subset",
            "eval",
            "--score-direction",
            "higher_is_genuine",
            "--output-dir",
            str(imported_dir),
        ],
    )
    assert imported.exit_code == 0, imported.output
    assert "Threshold: not supplied" in imported.output

    normalized_scores = imported_dir / "scores.csv"
    coefficient_artifact = tmp_path / "C012-fixture.bin"
    coefficient_artifact.write_bytes(b"test-only coefficient artifact")
    provenance_path = tmp_path / "c012-provenance.json"
    provenance = {
        "track": "LA",
        "subset": "eval",
        "protocol_id": "asvspoof2021-la-cm-eval",
        "score_file_sha256": hashlib.sha256(normalized_scores.read_bytes()).hexdigest(),
        "c0": 0.1,
        "c1": 0.3,
        "c2": 0.6,
        "source_kind": "operator_supplied",
        "source_name": "Synthetic test fixture only",
        "source_url": "https://example.invalid/test-fixture",
        "evaluation_package_commit": ASVSPOOF2021_EVALUATION_PACKAGE_COMMIT,
        "coefficient_artifact_name": coefficient_artifact.name,
        "coefficient_artifact_sha256": hashlib.sha256(
            coefficient_artifact.read_bytes()
        ).hexdigest(),
    }
    provenance_path.write_text(json.dumps(provenance), encoding="utf-8")

    report_path = tmp_path / "min-tdcf.json"
    evaluated = runner.invoke(
        app,
        [
            "benchmark",
            "asvspoof2021-min-tdcf",
            str(imported_dir / "benchmark.json"),
            str(provenance_path),
            str(coefficient_artifact),
            "--output",
            str(report_path),
        ],
    )
    assert evaluated.exit_code == 0, evaluated.output
    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report["minimum_normalized_tdcf"] == pytest.approx(0.625)
    assert report["provenance"]["source_kind"] == "operator_supplied"

    provenance["score_file_sha256"] = "0" * 64
    provenance_path.write_text(json.dumps(provenance), encoding="utf-8")
    mismatch = runner.invoke(
        app,
        [
            "benchmark",
            "asvspoof2021-min-tdcf",
            str(imported_dir / "benchmark.json"),
            str(provenance_path),
            str(coefficient_artifact),
        ],
    )
    assert mismatch.exit_code == 2
    assert "different score-file SHA-256" in mismatch.output
