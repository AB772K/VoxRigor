import math

import pytest

from voxrigor.benchmarking.asvspoof5 import evaluate_asvspoof5_track1
from voxrigor.benchmarking.dataset import ScoreTrial
from voxrigor.benchmarking.errors import MetricError
from voxrigor.benchmarking.models import ScoreDirection


def _records(bonafide: list[float], spoof: list[float]) -> list[ScoreTrial]:
    records = [
        ScoreTrial(f"b{index}", "bonafide", score, "eval", "all", None, None, None)
        for index, score in enumerate(bonafide)
    ]
    records.extend(
        ScoreTrial(f"s{index}", "spoof", score, "eval", "all", None, None, None)
        for index, score in enumerate(spoof)
    )
    return records


def test_perfectly_separated_scores_have_zero_eer_and_min_dcf() -> None:
    result = evaluate_asvspoof5_track1(
        _records([2.0, 3.0], [-2.0, -1.0]),
        ScoreDirection.HIGHER_IS_GENUINE,
    )
    assert result["eer"]["value"] == 0.0
    assert result["min_dcf"]["value"] == 0.0
    assert result["class_counts"] == {"bonafide": 2, "spoof": 2}
    assert result["act_dcf"] is None
    assert result["cllr_bits"] is None


def test_lower_is_genuine_is_equivalent_after_normalization() -> None:
    higher = evaluate_asvspoof5_track1(
        _records([2.0, 3.0, 0.4], [-2.0, -1.0, 0.2]),
        ScoreDirection.HIGHER_IS_GENUINE,
        scores_are_llr=True,
    )
    lower = evaluate_asvspoof5_track1(
        _records([-2.0, -3.0, -0.4], [2.0, 1.0, -0.2]),
        ScoreDirection.LOWER_IS_GENUINE,
        scores_are_llr=True,
    )
    assert lower["eer"]["value"] == higher["eer"]["value"]
    assert lower["min_dcf"]["value"] == higher["min_dcf"]["value"]
    assert lower["act_dcf"]["value"] == higher["act_dcf"]["value"]
    assert lower["cllr_bits"]["value"] == higher["cllr_bits"]["value"]


def test_equal_zero_llr_scores_have_unit_cllr_and_expected_act_dcf() -> None:
    result = evaluate_asvspoof5_track1(
        _records([0.0, 0.0], [0.0, 0.0]),
        ScoreDirection.HIGHER_IS_GENUINE,
        scores_are_llr=True,
    )
    assert result["cllr_bits"]["value"] == pytest.approx(1.0)
    assert result["act_dcf"]["value"] == pytest.approx(1.0)


def test_official_tied_score_order_is_preserved() -> None:
    result = evaluate_asvspoof5_track1(
        _records([0.0, 0.0], [0.0, 0.0]),
        ScoreDirection.HIGHER_IS_GENUINE,
    )
    assert result["eer"]["value"] == pytest.approx(1.0)


def test_track1_rejects_empty_or_single_class_input() -> None:
    with pytest.raises(MetricError, match="at least one evaluation trial"):
        evaluate_asvspoof5_track1([], ScoreDirection.HIGHER_IS_GENUINE)
    with pytest.raises(MetricError, match="bona-fide and spoof"):
        evaluate_asvspoof5_track1(
            _records([0.9], []),
            ScoreDirection.HIGHER_IS_GENUINE,
        )


def test_track1_rejects_non_track1_labels_and_non_finite_scores() -> None:
    bad_label = [ScoreTrial("x", "target", 1.0, "eval", "all", None, None, None)]
    with pytest.raises(MetricError, match="exactly 'bonafide' or 'spoof'"):
        evaluate_asvspoof5_track1(bad_label, ScoreDirection.HIGHER_IS_GENUINE)

    bad_score = [ScoreTrial("x", "bonafide", math.inf, "eval", "all", None, None, None)]
    with pytest.raises(MetricError, match="finite"):
        evaluate_asvspoof5_track1(
            bad_score + _records([], [-1.0]),
            ScoreDirection.HIGHER_IS_GENUINE,
        )
