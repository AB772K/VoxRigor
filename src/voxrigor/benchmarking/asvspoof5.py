"""ASVspoof 5 Track 1 metrics, kept separate from ASVspoof 2021 semantics."""

from __future__ import annotations

import math
from collections.abc import Iterable
from typing import cast

from voxrigor.benchmarking.dataset import ScoreTrial
from voxrigor.benchmarking.errors import MetricError
from voxrigor.benchmarking.models import ScoreDirection

ASVSPOOF5_TRACK1_COST_MODEL = {
    "Pspoof": 0.05,
    "Cmiss": 1.0,
    "Cfa": 10.0,
}
ASVSPOOF5_EVALUATION_PACKAGE_COMMIT = "fe23d3053a0889b305d98c9e4cadf418c213d972"


def _normalize(score: float, direction: ScoreDirection) -> float:
    return score if direction is ScoreDirection.HIGHER_IS_GENUINE else -score


def _det_curve(
    bonafide_scores: list[float], spoof_scores: list[float]
) -> tuple[list[float], list[float], list[float]]:
    """Reproduce the organizer's stable, stepwise DET construction.

    Bona-fide scores are concatenated before spoof scores, as in the reference
    package. Python's sort is stable, so exact score ties preserve that order.
    The initial threshold is minimum score minus 0.001, matching the reference.
    """

    if not bonafide_scores or not spoof_scores:
        raise MetricError("ASVspoof 5 Track 1 requires bona-fide and spoof scores")

    events = [(score, 1) for score in bonafide_scores]
    events.extend((score, 0) for score in spoof_scores)
    events.sort(key=lambda item: item[0])

    sentinel = events[0][0] - 0.001
    if not math.isfinite(sentinel):
        raise MetricError("score range cannot represent the ASVspoof 5 DET sentinel threshold")

    thresholds = [sentinel]
    false_rejection = [0.0]
    false_acceptance = [1.0]
    seen_bonafide = 0
    seen_spoof = 0
    for score, is_bonafide in events:
        thresholds.append(score)
        if is_bonafide:
            seen_bonafide += 1
        else:
            seen_spoof += 1
        false_rejection.append(seen_bonafide / len(bonafide_scores))
        false_acceptance.append((len(spoof_scores) - seen_spoof) / len(spoof_scores))

    return thresholds, false_rejection, false_acceptance


def _softplus(value: float) -> float:
    """Stable log(1 + exp(value))."""

    return max(value, 0.0) + math.log1p(math.exp(-abs(value)))


def evaluate_asvspoof5_track1(
    records: Iterable[ScoreTrial],
    score_direction: ScoreDirection,
    *,
    scores_are_llr: bool = False,
) -> dict[str, object]:
    """Evaluate ASVspoof 5 Track 1 scores using the organizer's metric semantics.

    minDCF and EER are computed for arbitrary finite scores. actDCF and Cllr
    are only computed when the caller explicitly asserts that normalized scores
    are log-likelihood ratios. That assertion is recorded, not independently
    verified by this function.
    """

    selected = tuple(records)
    if not selected:
        raise MetricError("ASVspoof 5 Track 1 requires at least one evaluation trial")

    bonafide: list[float] = []
    spoof: list[float] = []
    for record in selected:
        if record.label not in {"bonafide", "spoof"}:
            raise MetricError(
                "ASVspoof 5 Track 1 labels must be exactly 'bonafide' or 'spoof'"
            )
        if not math.isfinite(record.score):
            raise MetricError("ASVspoof 5 Track 1 scores must be finite")
        normalized = _normalize(record.score, score_direction)
        (bonafide if record.label == "bonafide" else spoof).append(normalized)

    thresholds, frr, far = _det_curve(bonafide, spoof)
    eer_index = min(range(len(thresholds)), key=lambda index: abs(frr[index] - far[index]))
    eer = (frr[eer_index] + far[eer_index]) / 2

    prior = ASVSPOOF5_TRACK1_COST_MODEL["Pspoof"]
    miss_cost = ASVSPOOF5_TRACK1_COST_MODEL["Cmiss"]
    false_accept_cost = ASVSPOOF5_TRACK1_COST_MODEL["Cfa"]
    normalization = min(miss_cost * (1 - prior), false_accept_cost * prior)
    costs = [
        miss_cost * miss_rate * (1 - prior) + false_accept_cost * fa_rate * prior
        for miss_rate, fa_rate in zip(frr, far, strict=True)
    ]
    min_index = min(range(len(costs)), key=costs.__getitem__)
    min_cost = costs[min_index]

    def original_scale(value: float) -> float:
        return value if score_direction is ScoreDirection.HIGHER_IS_GENUINE else -value

    result: dict[str, object] = {
        "track": "ASVspoof5-Track1",
        "metric_reference": {
            "evaluation_package_repository": "https://github.com/asvspoof-challenge/asvspoof5",
            "evaluation_package_commit": ASVSPOOF5_EVALUATION_PACKAGE_COMMIT,
            "method": "organizer stepwise DET and Track 1 cost-model implementation",
        },
        "score_direction": score_direction.value,
        "normalized_score_convention": "higher_is_bonafide",
        "score_semantics": {
            "scores_are_llr_asserted_by_operator": scores_are_llr,
            "verification": "not independently verified",
        },
        "class_counts": {"bonafide": len(bonafide), "spoof": len(spoof)},
        "cost_model": dict(ASVSPOOF5_TRACK1_COST_MODEL),
        "eer": {
            "value": eer,
            "threshold_normalized": thresholds[eer_index],
            "threshold_original_scale": original_scale(thresholds[eer_index]),
            "method": "organizer stepwise DET; first threshold minimizing absolute FRR-FAR difference",
        },
        "min_dcf": {
            "value": min_cost / normalization,
            "unnormalized_cost": min_cost,
            "normalization_constant": normalization,
            "threshold_normalized": thresholds[min_index],
            "threshold_original_scale": original_scale(thresholds[min_index]),
        },
        "act_dcf": None,
        "cllr_bits": None,
        "limitations": [
            "Score-only evaluation; no audio decoding, model inference or dataset download.",
            "Synthetic tests validate metric mechanics, not real-data parity with the challenge evaluator.",
        ],
    }

    if scores_are_llr:
        beta = miss_cost * (1 - prior) / (false_accept_cost * prior)
        act_threshold = -math.log(beta)
        miss_rate = sum(score < act_threshold for score in bonafide) / len(bonafide)
        false_accept_rate = sum(score >= act_threshold for score in spoof) / len(spoof)
        act_cost = (
            miss_cost * (1 - prior) * miss_rate
            + false_accept_cost * prior * false_accept_rate
        )
        cllr = (
            sum(_softplus(-score) for score in bonafide) / len(bonafide)
            + sum(_softplus(score) for score in spoof) / len(spoof)
        ) / (2 * math.log(2))
        result["act_dcf"] = {
            "value": act_cost / normalization,
            "unnormalized_cost": act_cost,
            "normalization_constant": normalization,
            "threshold_normalized": act_threshold,
            "threshold_original_scale": original_scale(act_threshold),
            "score_assumption": "normalized scores are log-likelihood ratios",
        }
        result["cllr_bits"] = {
            "value": cllr,
            "score_assumption": "normalized scores are log-likelihood ratios",
        }
    else:
        cast(list[str], result["limitations"]).append(
            "actDCF and Cllr omitted because score values were not explicitly declared as log-likelihood ratios."
        )

    return result
