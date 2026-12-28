from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import pytest

from voxrigor.benchmarking.dataset import (
    _resolve_score_path,
    load_dataset_manifest,
    load_score_dataset,
    sha256_file,
)
from voxrigor.benchmarking.errors import DatasetManifestError, ScoreFileError
from voxrigor.benchmarking.models import ScoreProducer


VALID_CSV = (
    "trial_id,label,score,split\n"
    "d1,target,0.9,dev\n"
    "d2,nontarget,0.1,dev\n"
    "t1,target,0.8,test\n"
    "t2,nontarget,0.2,test\n"
)


def write_manifest(
    tmp_path: Path,
    csv_text: str,
    **overrides: Any,
) -> Path:
    score_path = tmp_path / "scores.csv"
    score_path.write_text(csv_text, encoding="utf-8")
    payload: dict[str, Any] = {
        "dataset_id": "coverage-dataset",
        "dataset_name": "Coverage dataset",
        "dataset_version": "1",
        "task": "asv",
        "protocol_id": "coverage-protocol",
        "score_file": "scores.csv",
        "score_file_sha256": hashlib.sha256(score_path.read_bytes()).hexdigest(),
        "evaluation_split": "test",
        "score_direction": "higher_is_genuine",
        "threshold_source": "external",
        "operating_threshold": 0.5,
    }
    payload.update(overrides)
    manifest = tmp_path / "benchmark.json"
    manifest.write_text(json.dumps(payload), encoding="utf-8")
    return manifest


def valid_producer(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "framework_version": "0.2.0",
        "model_id": "example-model",
        "model_revision": "revision-1",
        "backend": "test-backend",
        "score_type": "cosine_similarity",
        "score_direction": "higher_is_genuine",
        "calibrated": False,
        "model_artifact_sha256": ["a" * 64],
        "inference_manifest_sha256": "b" * 64,
        "inference_provenance_file": "inference-provenance.json",
        "inference_provenance_sha256": "c" * 64,
    }
    payload.update(overrides)
    return payload


def test_score_file_hash_reader_wraps_filesystem_errors(tmp_path: Path) -> None:
    with pytest.raises(ScoreFileError, match="Could not read"):
        sha256_file(tmp_path / "missing.csv")


@pytest.mark.parametrize(
    ("path_kind", "contents", "message"),
    [
        ("missing", None, "not found"),
        ("invalid-json", "{not-json", "not readable UTF-8 JSON"),
        ("invalid-schema", "{}", "validation failed"),
    ],
)
def test_manifest_loader_reports_missing_unreadable_and_invalid_files(
    tmp_path: Path, path_kind: str, contents: str | None, message: str
) -> None:
    path = tmp_path / "manifest.json"
    if path_kind != "missing":
        assert contents is not None
        path.write_text(contents, encoding="utf-8")

    with pytest.raises(DatasetManifestError, match=message):
        load_dataset_manifest(path)


def test_score_path_resolver_rejects_escape_and_missing_file(tmp_path: Path) -> None:
    manifest = tmp_path / "benchmark.json"
    manifest.write_text("{}", encoding="utf-8")

    with pytest.raises(ScoreFileError, match="remain within"):
        _resolve_score_path(manifest, "../outside.csv")
    with pytest.raises(ScoreFileError, match="does not exist"):
        _resolve_score_path(manifest, "missing.csv")


@pytest.mark.parametrize(
    ("csv_text", "overrides", "message"),
    [
        ("", {}, "empty or has no header"),
        ("trial_id,trial_id,label,score\nx,x,target,0.9\n", {}, "duplicate column"),
        (
            "trial_id,label,score\nt,target,0.9\nn,nontarget,0.1\n",
            {"group_columns": ["speaker_id"]},
            "Configured group columns are missing",
        ),
        (
            "trial_id,label,score\nt,target,0.9\nn,nontarget,0.1\n",
            {"evaluation_split": "test"},
            "requires a split column",
        ),
        (
            "trial_id,label,score\nt,target,0.9\nn,nontarget,0.1\n",
            {
                "threshold_source": "development_split",
                "threshold_selection_split": "dev",
            },
            "requires a split column",
        ),
        (
            "trial_id,label,score\nt,target,0.9,extra\nn,nontarget,0.1,extra\n",
            {"evaluation_split": "all"},
            "more values than the header",
        ),
        (
            "trial_id,label,score\n,target,0.9\nn,nontarget,0.1\n",
            {"evaluation_split": "all"},
            "empty trial_id",
        ),
        (
            "trial_id,label,score\n" + ("x" * 161) + ",target,0.9\ny,nontarget,0.1\n",
            {"evaluation_split": "all"},
            "exceeds 160 characters",
        ),
        (
            "trial_id,label,score\nt,target,not-a-number\nn,nontarget,0.1\n",
            {"evaluation_split": "all"},
            "non-numeric score",
        ),
        (
            "trial_id,label,score,split\nt,target,0.9,\nn,nontarget,0.1,test\n",
            {"evaluation_split": "all"},
            "empty split",
        ),
    ],
)
def test_score_dataset_loader_rejects_malformed_csv_edges(
    tmp_path: Path,
    csv_text: str,
    overrides: dict[str, Any],
    message: str,
) -> None:
    manifest = write_manifest(tmp_path, csv_text, **overrides)
    with pytest.raises(ScoreFileError, match=message):
        load_score_dataset(manifest)


def test_score_producer_rejects_non_sha256_artifact_hashes() -> None:
    with pytest.raises(ValueError, match="lowercase SHA-256"):
        ScoreProducer.model_validate(valid_producer(model_artifact_sha256=["A" * 64]))


@pytest.mark.parametrize(
    "path",
    [
        "/tmp/private.json",
        "C:\\private\\inference.json",
        "../escape.json",
        "nested/../escape.json",
        "bad\x00path.json",
    ],
)
def test_score_producer_rejects_unsafe_inference_provenance_paths(path: str) -> None:
    with pytest.raises(ValueError, match="must be relative"):
        ScoreProducer.model_validate(valid_producer(inference_provenance_file=path))


@pytest.mark.parametrize(
    "path",
    [
        "/tmp/condition.json",
        "D:\\private\\condition.json",
        "../condition.json",
        "bad\x00condition.json",
    ],
)
def test_score_producer_rejects_unsafe_condition_provenance_paths(path: str) -> None:
    with pytest.raises(ValueError, match="must be relative"):
        ScoreProducer.model_validate(
            valid_producer(
                condition_provenance_file=path,
                condition_provenance_sha256="d" * 64,
            )
        )


def test_score_producer_requires_condition_provenance_file_and_hash_together() -> None:
    with pytest.raises(ValueError, match="must be provided together"):
        ScoreProducer.model_validate(
            valid_producer(condition_provenance_sha256="d" * 64)
        )
