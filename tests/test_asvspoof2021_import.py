from __future__ import annotations

import json
from pathlib import Path

import pytest

from voxrigor.benchmarking.asvspoof2021 import import_asvspoof2021_cm
from voxrigor.benchmarking.dataset import load_score_dataset
from voxrigor.benchmarking.errors import ScoreFileError
from voxrigor.benchmarking.models import ScoreDirection, ThresholdSource


def _write_inputs(tmp_path: Path, protocol: str, scores: str) -> tuple[Path, Path]:
    protocol_path = tmp_path / "trial_metadata.txt"
    score_path = tmp_path / "score.txt"
    protocol_path.write_text(protocol, encoding="utf-8")
    score_path.write_text(scores, encoding="utf-8")
    return protocol_path, score_path


def test_la_import_joins_by_trial_id_and_preserves_split_provenance(tmp_path: Path) -> None:
    protocol, scores = _write_inputs(
        tmp_path,
        (
            "SPK1 LA_E_01 alaw ita_tx A07 bonafide notrim eval\n"
            "SPK2 LA_E_02 gsm loc_tx A08 spoof notrim eval\n"
            "SPK3 LA_P_01 none loc_tx - bonafide trim progress\n"
            "SPK4 LA_P_02 none loc_tx A10 spoof trim progress\n"
        ),
        ("LA_E_02 -0.5\nLA_P_02 -0.8\nLA_E_01 1.2\nLA_P_01 0.8\n"),
    )

    result = import_asvspoof2021_cm(
        protocol,
        scores,
        tmp_path / "imported",
        score_direction=ScoreDirection.HIGHER_IS_GENUINE,
        track="la",
        subset="eval",
        operating_threshold=0.0,
        threshold_selection_split="progress",
    )
    dataset = load_score_dataset(result.manifest_path)

    assert result.track == "LA"
    assert result.input_trials == 4
    assert result.selected_trials == 2
    assert result.label_counts == {"bonafide": 1, "spoof": 1}
    assert dataset.records[0].trial_id == "LA_E_01"
    assert dataset.records[0].score == 1.2
    assert dataset.records[1].trial_id == "LA_E_02"
    assert dataset.records[1].score == -0.5
    assert dataset.records[1].attack_species == "A08"
    assert "codec=gsm" in dataset.records[1].condition
    assert dataset.manifest.score_direction is ScoreDirection.HIGHER_IS_GENUINE
    assert dataset.manifest.threshold_source is ThresholdSource.DEVELOPMENT_SPLIT
    assert dataset.manifest.threshold_selection_split == "progress"


def test_pa_import_maps_physical_access_conditions(tmp_path: Path) -> None:
    protocol, scores = _write_inputs(
        tmp_path,
        (
            "SPK1 PA_E_01 R3 M3 d4 r1 m1 s4 c4 bonafide notrim eval\n"
            "SPK2 PA_E_02 R3 M3 d4 r1 m1 s4 c4 spoof notrim eval\n"
        ),
        "PA_E_01 0.7\nPA_E_02 -0.2\n",
    )

    result = import_asvspoof2021_cm(
        protocol,
        scores,
        tmp_path / "imported",
        score_direction=ScoreDirection.HIGHER_IS_GENUINE,
        track="PA",
        subset="eval",
        operating_threshold=0.1,
    )
    dataset = load_score_dataset(result.manifest_path)

    assert result.selected_trials == 2
    assert dataset.records[1].attack_species == "replay"
    assert "asv_room=R3" in dataset.records[1].condition
    assert "attacker_device=s4" in dataset.records[1].condition
    assert dataset.manifest.threshold_source is ThresholdSource.EXTERNAL


def test_df_import_preserves_source_and_attack_metadata(tmp_path: Path) -> None:
    protocol, scores = _write_inputs(
        tmp_path,
        (
            "SPK1 DF_E_01 nocodec asvspoof - bonafide notrim eval "
            "bonafide asr teamA male_female en\n"
            "SPK2 DF_E_02 low_mp3 vcc2020 A14 spoof trim eval "
            "neural_vocoder_autoregressive tts teamB male_male en\n"
        ),
        "DF_E_01 0.9\nDF_E_02 -0.4\n",
    )

    result = import_asvspoof2021_cm(
        protocol,
        scores,
        tmp_path / "imported",
        score_direction=ScoreDirection.HIGHER_IS_GENUINE,
        track="DF",
        subset="eval",
        operating_threshold=0.0,
    )
    dataset = load_score_dataset(result.manifest_path)

    assert result.selected_trials == 2
    assert dataset.records[1].source_id == "vcc2020"
    assert dataset.records[1].attack_species == "A14"
    assert "vocoder=neural_vocoder_autoregressive" in dataset.records[1].condition
    assert dataset.records[1].condition.startswith("compression=low_mp3")


def test_protocol_score_join_rejects_missing_and_unexpected_trials(tmp_path: Path) -> None:
    protocol, scores = _write_inputs(
        tmp_path,
        (
            "SPK1 LA_E_01 alaw ita_tx A07 bonafide notrim eval\n"
            "SPK2 LA_E_02 gsm loc_tx A08 spoof notrim eval\n"
        ),
        "LA_E_01 0.2\nLA_UNKNOWN 0.7\n",
    )

    with pytest.raises(ScoreFileError, match="trial IDs do not match"):
        import_asvspoof2021_cm(
            protocol,
            scores,
            tmp_path / "imported",
            score_direction=ScoreDirection.HIGHER_IS_GENUINE,
            track="LA",
            subset="eval",
            operating_threshold=0.0,
        )


def test_duplicate_protocol_trial_ids_are_rejected(tmp_path: Path) -> None:
    protocol, scores = _write_inputs(
        tmp_path,
        (
            "SPK1 LA_E_01 alaw ita_tx A07 bonafide notrim eval\n"
            "SPK2 LA_E_01 gsm loc_tx A08 spoof notrim eval\n"
        ),
        "LA_E_01 0.2\n",
    )

    with pytest.raises(ScoreFileError, match="duplicate trial ID"):
        import_asvspoof2021_cm(
            protocol,
            scores,
            tmp_path / "imported",
            score_direction=ScoreDirection.HIGHER_IS_GENUINE,
            track="LA",
            subset="eval",
            operating_threshold=0.0,
        )


def test_duplicate_score_trial_ids_are_rejected(tmp_path: Path) -> None:
    protocol, scores = _write_inputs(
        tmp_path,
        (
            "SPK1 LA_E_01 alaw ita_tx A07 bonafide notrim eval\n"
            "SPK2 LA_E_02 gsm loc_tx A08 spoof notrim eval\n"
        ),
        "LA_E_01 0.2\nLA_E_01 0.3\n",
    )

    with pytest.raises(ScoreFileError, match="duplicate trial ID"):
        import_asvspoof2021_cm(
            protocol,
            scores,
            tmp_path / "imported",
            score_direction=ScoreDirection.HIGHER_IS_GENUINE,
            track="LA",
            subset="eval",
            operating_threshold=0.0,
        )


@pytest.mark.parametrize("score", ["nan", "inf", "-inf"])
def test_non_finite_scores_are_rejected(tmp_path: Path, score: str) -> None:
    protocol, scores = _write_inputs(
        tmp_path,
        (
            "SPK1 LA_E_01 alaw ita_tx A07 bonafide notrim eval\n"
            "SPK2 LA_E_02 gsm loc_tx A08 spoof notrim eval\n"
        ),
        f"LA_E_01 0.2\nLA_E_02 {score}\n",
    )

    with pytest.raises(ScoreFileError, match="non-finite"):
        import_asvspoof2021_cm(
            protocol,
            scores,
            tmp_path / "imported",
            score_direction=ScoreDirection.HIGHER_IS_GENUINE,
            track="LA",
            subset="eval",
            operating_threshold=0.0,
        )


def test_track_specific_protocol_column_count_is_enforced(tmp_path: Path) -> None:
    protocol, scores = _write_inputs(
        tmp_path,
        (
            "SPK1 LA_E_01 alaw ita_tx A07 bonafide notrim eval\n"
            "SPK2 LA_E_02 gsm loc_tx A08 spoof notrim eval\n"
        ),
        "LA_E_01 0.2\nLA_E_02 -0.1\n",
    )

    with pytest.raises(ScoreFileError, match="expected 12"):
        import_asvspoof2021_cm(
            protocol,
            scores,
            tmp_path / "imported",
            score_direction=ScoreDirection.HIGHER_IS_GENUINE,
            track="PA",
            subset="eval",
            operating_threshold=0.0,
        )


def test_subset_must_exist_and_threshold_must_not_use_evaluation_subset(tmp_path: Path) -> None:
    protocol, scores = _write_inputs(
        tmp_path,
        (
            "SPK1 LA_E_01 alaw ita_tx A07 bonafide notrim eval\n"
            "SPK2 LA_E_02 gsm loc_tx A08 spoof notrim eval\n"
        ),
        "LA_E_01 0.2\nLA_E_02 -0.1\n",
    )

    with pytest.raises(ScoreFileError, match="absent from the protocol"):
        import_asvspoof2021_cm(
            protocol,
            scores,
            tmp_path / "missing",
            score_direction=ScoreDirection.HIGHER_IS_GENUINE,
            track="LA",
            subset="hidden",
            operating_threshold=0.0,
        )
    with pytest.raises(ScoreFileError, match="must differ"):
        import_asvspoof2021_cm(
            protocol,
            scores,
            tmp_path / "same-split",
            score_direction=ScoreDirection.HIGHER_IS_GENUINE,
            track="LA",
            subset="eval",
            operating_threshold=0.0,
            threshold_selection_split="eval",
        )


def test_import_refuses_to_overwrite_existing_output(tmp_path: Path) -> None:
    protocol, scores = _write_inputs(
        tmp_path,
        (
            "SPK1 LA_E_01 alaw ita_tx A07 bonafide notrim eval\n"
            "SPK2 LA_E_02 gsm loc_tx A08 spoof notrim eval\n"
        ),
        "LA_E_01 0.2\nLA_E_02 -0.1\n",
    )
    output_dir = tmp_path / "imported"
    output_dir.mkdir()
    (output_dir / "scores.csv").write_text("preserve me\n", encoding="utf-8")

    with pytest.raises(ScoreFileError, match="Refusing to overwrite"):
        import_asvspoof2021_cm(
            protocol,
            scores,
            output_dir,
            score_direction=ScoreDirection.HIGHER_IS_GENUINE,
            track="LA",
            subset="eval",
            operating_threshold=0.0,
        )
    assert (output_dir / "scores.csv").read_text(encoding="utf-8") == "preserve me\n"


def test_output_manifest_is_explicit_about_unverified_dataset_terms(tmp_path: Path) -> None:
    protocol, scores = _write_inputs(
        tmp_path,
        (
            "SPK1 LA_E_01 alaw ita_tx A07 bonafide notrim eval\n"
            "SPK2 LA_E_02 gsm loc_tx A08 spoof notrim eval\n"
        ),
        "LA_E_01 0.2\nLA_E_02 -0.1\n",
    )

    result = import_asvspoof2021_cm(
        protocol,
        scores,
        tmp_path / "imported",
        score_direction=ScoreDirection.HIGHER_IS_GENUINE,
        track="LA",
        subset="eval",
        operating_threshold=0.0,
    )
    manifest = json.loads(result.manifest_path.read_text(encoding="utf-8"))

    assert "operator must verify" in manifest["license_name"]
    assert manifest["source_url"].startswith("https://")
    assert manifest["score_file_sha256"] == result.score_file_sha256


def test_score_direction_is_explicit_and_preserved_in_manifest(tmp_path: Path) -> None:
    protocol, scores = _write_inputs(
        tmp_path,
        (
            "SPK1 LA_E_01 alaw ita_tx A07 bonafide notrim eval\n"
            "SPK2 LA_E_02 gsm loc_tx A08 spoof notrim eval\n"
        ),
        "LA_E_01 -0.2\nLA_E_02 0.8\n",
    )

    result = import_asvspoof2021_cm(
        protocol,
        scores,
        tmp_path / "lower-is-genuine",
        track="LA",
        subset="eval",
        operating_threshold=0.0,
        score_direction=ScoreDirection.LOWER_IS_GENUINE,
    )
    dataset = load_score_dataset(result.manifest_path)

    assert result.score_direction is ScoreDirection.LOWER_IS_GENUINE
    assert dataset.manifest.score_direction is ScoreDirection.LOWER_IS_GENUINE
