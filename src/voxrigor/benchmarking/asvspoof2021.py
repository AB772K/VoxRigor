"""Strict importer for official-format ASVspoof 2021 CM score files.

The importer consumes operator-supplied local files. It does not download data,
authenticate dataset access rights, or reproduce the complete official ASVspoof evaluation package.
"""

from __future__ import annotations

import csv
import math
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from voxrigor.benchmarking.dataset import load_score_dataset, sha256_file
from voxrigor.benchmarking.errors import ScoreFileError
from voxrigor.benchmarking.models import (
    BenchmarkTask,
    DatasetManifest,
    ScoreDirection,
    ThresholdSource,
)

ASVSPOOF2021_EVAL_PACKAGE_URL = "https://github.com/asvspoof-challenge/2021/tree/main/eval-package"
ASVSPOOF2021_DATASET_URL = "https://www.asvspoof.org/index2021.html"

_TRACK_COLUMNS: dict[str, tuple[str, ...]] = {
    "LA": (
        "speaker_id",
        "trial_id",
        "codec",
        "transmission",
        "attack",
        "label",
        "trim",
        "subset",
    ),
    "PA": (
        "speaker_id",
        "trial_id",
        "asv_room",
        "asv_mic",
        "distance_to_asv",
        "attacker_room",
        "attacker_mic",
        "attacker_device",
        "attacker_to_talker",
        "label",
        "trim",
        "subset",
    ),
    "DF": (
        "speaker_id",
        "trial_id",
        "compression",
        "source_id",
        "attack",
        "label",
        "trim",
        "subset",
        "vocoder",
        "task",
        "team",
        "gender_pair",
        "language",
    ),
}

_SCORE_COLUMNS = (
    "trial_id",
    "label",
    "score",
    "split",
    "condition",
    "attack_species",
    "speaker_id",
    "source_id",
)


@dataclass(frozen=True, slots=True)
class ASVspoofImportResult:
    """Paths and sample accounting produced by one validated import."""

    manifest_path: Path
    score_path: Path
    track: str
    subset: str
    score_direction: ScoreDirection
    input_trials: int
    selected_trials: int
    label_counts: dict[str, int]
    score_file_sha256: str


def _read_whitespace_records(
    path: Path,
    columns: tuple[str, ...],
    record_name: str,
) -> list[dict[str, str]]:
    if not path.is_file():
        raise ScoreFileError(f"{record_name} file does not exist")
    try:
        content = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        raise ScoreFileError(f"{record_name} file is not readable UTF-8 text") from exc

    records: list[dict[str, str]] = []
    for line_number, line in enumerate(content.splitlines(), start=1):
        values = line.split()
        if not values:
            continue
        if len(values) != len(columns):
            raise ScoreFileError(
                f"{record_name} line {line_number} has {len(values)} fields; "
                f"expected {len(columns)} for the selected track"
            )
        records.append(dict(zip(columns, values, strict=True)))

    if not records:
        raise ScoreFileError(f"{record_name} file contains no records")
    return records


def _read_score_map(path: Path) -> dict[str, float]:
    rows = _read_whitespace_records(path, ("trial_id", "score"), "ASVspoof score")
    scores: dict[str, float] = {}
    for row_number, row in enumerate(rows, start=1):
        trial_id = row["trial_id"]
        if trial_id in scores:
            raise ScoreFileError(f"ASVspoof score file contains duplicate trial ID {trial_id!r}")
        try:
            score = float(row["score"])
        except ValueError as exc:
            raise ScoreFileError(
                f"ASVspoof score record {row_number} has a non-numeric score"
            ) from exc
        if not math.isfinite(score):
            raise ScoreFileError(f"ASVspoof score record {row_number} has a non-finite score")
        scores[trial_id] = score
    return scores


def _condition_for_track(track: str, row: dict[str, str]) -> str:
    excluded = {"speaker_id", "trial_id", "label", "subset", "source_id"}
    if track in {"LA", "DF"}:
        excluded.add("attack")
    parts = [
        f"{name}={value}"
        for name, value in row.items()
        if name not in excluded and value not in {"", "-"}
    ]
    return ";".join(parts) or "unspecified"


def _attack_species(track: str, row: dict[str, str]) -> str | None:
    if row["label"] == "bonafide":
        return None
    if track == "PA":
        # PA is the physical replay-attack track; capture conditions remain in metadata.
        return "replay"
    attack = row.get("attack", "").strip()
    return attack if attack and attack != "-" else "unknown"


def import_asvspoof2021_cm(
    protocol_path: Path,
    score_path: Path,
    output_dir: Path,
    *,
    track: str,
    subset: str,
    operating_threshold: float | None = None,
    score_direction: ScoreDirection,
    threshold_selection_split: str | None = None,
    access_date: date | None = None,
) -> ASVspoofImportResult:
    """Convert an ASVspoof 2021 CM protocol and score file to VoxRigor format.

    The protocol and score records are joined by exact trial ID, not line order.
    All protocol rows must have exactly one matching score and vice versa.
    A threshold is optional; generic PAD operating-point metrics require one,
    while the pooled ASVspoof min t-DCF command does not.
    """

    normalized_track = track.strip().upper()
    if normalized_track not in _TRACK_COLUMNS:
        raise ScoreFileError("ASVspoof 2021 track must be LA, PA or DF")
    normalized_subset = subset.strip()
    try:
        normalized_score_direction = ScoreDirection(score_direction)
    except (TypeError, ValueError) as exc:
        raise ScoreFileError(
            "Score direction must be higher_is_genuine or lower_is_genuine"
        ) from exc
    if not normalized_subset:
        raise ScoreFileError("ASVspoof evaluation subset must not be blank")
    if operating_threshold is not None and not math.isfinite(operating_threshold):
        raise ScoreFileError("The operating threshold must be finite")
    if threshold_selection_split is not None and operating_threshold is None:
        raise ScoreFileError("A threshold-selection split requires an operating threshold")
    if threshold_selection_split is not None:
        threshold_selection_split = threshold_selection_split.strip()
        if not threshold_selection_split:
            raise ScoreFileError("Threshold-selection split must not be blank")
        if threshold_selection_split == normalized_subset:
            raise ScoreFileError(
                "The threshold-selection split must differ from the evaluation subset"
            )

    protocol_rows = _read_whitespace_records(
        protocol_path,
        _TRACK_COLUMNS[normalized_track],
        f"ASVspoof 2021 {normalized_track} CM protocol",
    )
    scores = _read_score_map(score_path)

    protocol_by_id: dict[str, dict[str, str]] = {}
    for row in protocol_rows:
        trial_id = row["trial_id"]
        if trial_id in protocol_by_id:
            raise ScoreFileError(f"ASVspoof protocol contains duplicate trial ID {trial_id!r}")
        if row["label"] not in {"bonafide", "spoof"}:
            raise ScoreFileError(
                f"ASVspoof protocol trial {trial_id!r} has unsupported label "
                f"{row['label']!r}; expected bonafide or spoof"
            )
        if not row["subset"]:
            raise ScoreFileError(f"ASVspoof protocol trial {trial_id!r} has no subset")
        protocol_by_id[trial_id] = row

    protocol_ids = set(protocol_by_id)
    score_ids = set(scores)
    missing_scores = sorted(protocol_ids - score_ids)
    unexpected_scores = sorted(score_ids - protocol_ids)
    if missing_scores or unexpected_scores:
        details: list[str] = []
        if missing_scores:
            details.append(
                f"{len(missing_scores)} protocol trials have no score "
                f"(first: {', '.join(missing_scores[:3])})"
            )
        if unexpected_scores:
            details.append(
                f"{len(unexpected_scores)} scores have no protocol trial "
                f"(first: {', '.join(unexpected_scores[:3])})"
            )
        raise ScoreFileError("Protocol/score trial IDs do not match: " + "; ".join(details))

    available_subsets = {row["subset"] for row in protocol_rows}
    if normalized_subset not in available_subsets:
        choices = ", ".join(sorted(available_subsets))
        raise ScoreFileError(
            f"Subset {normalized_subset!r} is absent from the protocol; available: {choices}"
        )
    if threshold_selection_split is not None and threshold_selection_split not in available_subsets:
        choices = ", ".join(sorted(available_subsets))
        raise ScoreFileError(
            "Threshold-selection split "
            f"{threshold_selection_split!r} is absent from the protocol; available: {choices}"
        )

    output_dir.mkdir(parents=True, exist_ok=True)
    resolved_output_dir = output_dir.resolve()
    normalized_score_path = resolved_output_dir / "scores.csv"
    manifest_path = resolved_output_dir / "benchmark.json"
    if normalized_score_path.exists() or manifest_path.exists():
        raise ScoreFileError(
            "Refusing to overwrite scores.csv or benchmark.json in the output directory"
        )

    temporary_score_path = resolved_output_dir / ".scores.csv.tmp"
    temporary_manifest_path = resolved_output_dir / ".benchmark.json.tmp"
    if temporary_score_path.exists() or temporary_manifest_path.exists():
        raise ScoreFileError("Temporary import output already exists; inspect it before retrying")

    score_rows: list[dict[str, str | float | None]] = []
    for row in protocol_rows:
        trial_id = row["trial_id"]
        label = row["label"]
        score_rows.append(
            {
                "trial_id": trial_id,
                "label": label,
                "score": scores[trial_id],
                "split": row["subset"],
                "condition": _condition_for_track(normalized_track, row),
                "attack_species": _attack_species(normalized_track, row),
                "speaker_id": row["speaker_id"] if row["speaker_id"] != "-" else None,
                "source_id": row.get("source_id"),
            }
        )

    try:
        with temporary_score_path.open("x", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=_SCORE_COLUMNS, lineterminator="\n")
            writer.writeheader()
            writer.writerows(score_rows)

        score_hash = sha256_file(temporary_score_path)
        threshold_source = (
            ThresholdSource.NOT_PROVIDED
            if operating_threshold is None
            else (
                ThresholdSource.DEVELOPMENT_SPLIT
                if threshold_selection_split is not None
                else ThresholdSource.EXTERNAL
            )
        )
        manifest = DatasetManifest(
            dataset_id=f"asvspoof2021-{normalized_track.lower()}-cm",
            dataset_name=(f"ASVspoof 2021 {normalized_track} countermeasure score import"),
            dataset_version="2021",
            task=BenchmarkTask.PAD,
            protocol_id=(f"asvspoof2021-{normalized_track.lower()}-cm-{normalized_subset.lower()}"),
            score_file="scores.csv",
            score_file_sha256=score_hash,
            evaluation_split=normalized_subset,
            score_direction=normalized_score_direction,
            operating_threshold=operating_threshold,
            threshold_source=threshold_source,
            threshold_selection_split=threshold_selection_split,
            source_url=ASVSPOOF2021_DATASET_URL,
            license_name=(
                "ASVspoof 2021 dataset terms; operator must verify access and use rights"
            ),
            citation=(
                "ASVspoof 2021 challenge dataset; cite the official challenge and "
                "dataset according to its terms."
            ),
            access_date=access_date,
        )
        with temporary_manifest_path.open("x", encoding="utf-8", newline="\n") as handle:
            handle.write(manifest.model_dump_json(indent=2) + "\n")

        temporary_score_path.replace(normalized_score_path)
        temporary_manifest_path.replace(manifest_path)
        dataset = load_score_dataset(manifest_path)
        return ASVspoofImportResult(
            manifest_path=manifest_path,
            score_path=normalized_score_path,
            track=normalized_track,
            subset=normalized_subset,
            score_direction=normalized_score_direction,
            input_trials=dataset.input_rows,
            selected_trials=len(dataset.records),
            label_counts=dataset.label_counts,
            score_file_sha256=dataset.score_file_sha256,
        )
    except Exception:
        temporary_score_path.unlink(missing_ok=True)
        temporary_manifest_path.unlink(missing_ok=True)
        normalized_score_path.unlink(missing_ok=True)
        manifest_path.unlink(missing_ok=True)
        raise
