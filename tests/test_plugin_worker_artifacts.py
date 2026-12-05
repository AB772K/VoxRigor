from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from voxrigor.plugin_worker.worker_main import WorkerBootstrapError, _artifact_references
from voxrigor.testing import TestArtifact


def _declaration(relative_path: str = "evidence/report.json") -> TestArtifact:
    return TestArtifact(
        relative_path=relative_path,
        display_name="report.json",
        media_type="application/json",
    )


def test_worker_builds_a_bounded_hash_manifest_for_declared_regular_files(
    tmp_path: Path,
) -> None:
    output_dir = tmp_path / "output"
    evidence_dir = output_dir / "evidence"
    evidence_dir.mkdir(parents=True)
    payload = b'{"evidence":true}\n'
    (evidence_dir / "report.json").write_bytes(payload)

    references = _artifact_references((_declaration(),), output_dir, len(payload))

    assert len(references) == 1
    assert references[0].relative_path == "evidence/report.json"
    assert references[0].size_bytes == len(payload)
    assert references[0].sha256 == hashlib.sha256(payload).hexdigest()


def test_worker_rejects_artifacts_without_the_write_capability(tmp_path: Path) -> None:
    with pytest.raises(WorkerBootstrapError, match="without the filesystem.write"):
        _artifact_references((_declaration(),), None, 4096)


@pytest.mark.parametrize(
    "relative_path",
    [
        "../secret.txt",
        "/absolute.txt",
        "evidence/../secret.txt",
        "evidence//report.json",
        r"evidence\\report.json",
        "C:/temp/report.json",
    ],
)
def test_worker_rejects_artifact_paths_outside_the_output_directory(
    tmp_path: Path,
    relative_path: str,
) -> None:
    output_dir = tmp_path / "output"
    output_dir.mkdir()
    with pytest.raises(WorkerBootstrapError, match="normalized path"):
        _artifact_references((_declaration(relative_path),), output_dir, 4096)


def test_worker_rejects_artifact_byte_quota_exhaustion(tmp_path: Path) -> None:
    output_dir = tmp_path / "output"
    output_dir.mkdir()
    (output_dir / "report.json").write_bytes(b"12345")

    with pytest.raises(WorkerBootstrapError, match="byte quota"):
        _artifact_references((_declaration("report.json"),), output_dir, 4)


def test_worker_rejects_duplicate_artifact_declarations(tmp_path: Path) -> None:
    output_dir = tmp_path / "output"
    output_dir.mkdir()
    (output_dir / "report.json").write_bytes(b"x")

    with pytest.raises(WorkerBootstrapError, match="duplicate artifact"):
        _artifact_references(
            (_declaration("report.json"), _declaration("report.json")),
            output_dir,
            4096,
        )


def test_worker_rejects_symlinked_artifact_files(tmp_path: Path) -> None:
    output_dir = tmp_path / "output"
    output_dir.mkdir()
    outside = tmp_path / "outside.json"
    outside.write_text("secret", encoding="utf-8")
    try:
        (output_dir / "link.json").symlink_to(outside)
    except OSError:
        pytest.skip("Symlink creation is unavailable on this platform")

    with pytest.raises(WorkerBootstrapError, match="Symbolic links"):
        _artifact_references((_declaration("link.json"),), output_dir, 4096)
