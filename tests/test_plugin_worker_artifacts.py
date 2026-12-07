from __future__ import annotations

import hashlib
import os
from pathlib import Path

import pytest

from voxrigor.plugin_worker.protocol import WorkerArtifactReference
from voxrigor.plugin_worker.worker_main import WorkerBootstrapError, _artifact_references
from voxrigor.testing import TestArtifact as ArtifactDeclaration


def _declaration(relative_path: str = "evidence/report.json") -> ArtifactDeclaration:
    return ArtifactDeclaration(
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
        r"evidence\report.json",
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


def test_worker_rejects_missing_or_non_directory_output_roots(tmp_path: Path) -> None:
    missing_root = tmp_path / "missing"
    with pytest.raises(WorkerBootstrapError, match="output directory is unavailable"):
        _artifact_references((_declaration(),), missing_root, 4096)

    regular_file = tmp_path / "not-a-directory"
    regular_file.write_text("not a directory", encoding="utf-8")
    with pytest.raises(WorkerBootstrapError, match="not a real directory"):
        _artifact_references((_declaration(),), regular_file, 4096)


def test_worker_rejects_symlinked_output_root(tmp_path: Path) -> None:
    real_root = tmp_path / "real-output"
    real_root.mkdir()
    linked_root = tmp_path / "linked-output"
    try:
        linked_root.symlink_to(real_root, target_is_directory=True)
    except OSError:
        pytest.skip("Symlink creation is unavailable on this platform")

    with pytest.raises(WorkerBootstrapError, match="not a real directory"):
        _artifact_references((_declaration(),), linked_root, 4096)


def test_worker_rejects_more_than_32_artifact_declarations(tmp_path: Path) -> None:
    output_dir = tmp_path / "output"
    output_dir.mkdir()

    with pytest.raises(WorkerBootstrapError, match="too many output artifacts"):
        _artifact_references(tuple(_declaration() for _ in range(33)), output_dir, 4096)


def test_worker_rejects_invalid_artifact_declaration_objects(tmp_path: Path) -> None:
    output_dir = tmp_path / "output"
    output_dir.mkdir()

    with pytest.raises(WorkerBootstrapError, match="invalid artifact declaration"):
        _artifact_references((object(),), output_dir, 4096)  # type: ignore[arg-type]


def test_worker_rejects_missing_and_non_regular_artifact_files(tmp_path: Path) -> None:
    output_dir = tmp_path / "output"
    output_dir.mkdir()

    with pytest.raises(WorkerBootstrapError, match="artifact"):
        _artifact_references((_declaration("missing.json"),), output_dir, 4096)

    directory_artifact = output_dir / "folder"
    directory_artifact.mkdir()
    with pytest.raises(WorkerBootstrapError, match="regular file"):
        _artifact_references((_declaration("folder"),), output_dir, 4096)


def test_worker_rejects_symlinked_parent_directory(tmp_path: Path) -> None:
    output_dir = tmp_path / "output"
    output_dir.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "report.json").write_text("secret", encoding="utf-8")
    try:
        (output_dir / "evidence").symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("Symlink creation is unavailable on this platform")

    with pytest.raises(WorkerBootstrapError, match="Symbolic links"):
        _artifact_references((_declaration("evidence/report.json"),), output_dir, 4096)


def test_worker_rejects_invalid_artifact_display_name_and_media_type(tmp_path: Path) -> None:
    output_dir = tmp_path / "output"
    output_dir.mkdir()
    (output_dir / "report.json").write_text("{}", encoding="utf-8")
    invalid_display = ArtifactDeclaration(
        relative_path="report.json",
        display_name="../report.json",
        media_type="application/json",
    )
    with pytest.raises(WorkerBootstrapError, match="invalid output artifact metadata"):
        _artifact_references((invalid_display,), output_dir, 4096)

    invalid_media_type = ArtifactDeclaration(
        relative_path="report.json",
        display_name="report.json",
        media_type="not a media type",
    )
    with pytest.raises(WorkerBootstrapError, match="invalid output artifact metadata"):
        _artifact_references((invalid_media_type,), output_dir, 4096)


def test_worker_portable_artifact_path_fallback_validates_and_hashes_files(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    output_dir = tmp_path / "output"
    evidence = output_dir / "evidence"
    evidence.mkdir(parents=True)
    payload = b'{"portable":true}\n'
    (evidence / "report.json").write_bytes(payload)

    # Force the portable path walk on Linux, where the secure openat branch
    # would normally be selected. This keeps the fallback covered in Linux CI.
    monkeypatch.setattr(os, "supports_dir_fd", set())
    references = _artifact_references((_declaration(),), output_dir, len(payload))

    assert len(references) == 1
    assert references[0].relative_path == "evidence/report.json"
    assert references[0].size_bytes == len(payload)
    assert references[0].sha256 == hashlib.sha256(payload).hexdigest()


def test_worker_portable_artifact_path_fallback_rejects_symlinks_and_quota_overflow(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setattr(os, "supports_dir_fd", set())
    output_dir = tmp_path / "output"
    output_dir.mkdir()

    secret = tmp_path / "secret.json"
    secret.write_text("secret", encoding="utf-8")
    try:
        (output_dir / "link.json").symlink_to(secret)
    except OSError:
        pytest.skip("Symlink creation is unavailable on this platform")

    with pytest.raises(WorkerBootstrapError, match="Symbolic links"):
        _artifact_references((_declaration("link.json"),), output_dir, 4096)

    (output_dir / "large.json").write_bytes(b"12345")
    with pytest.raises(WorkerBootstrapError, match="byte quota"):
        _artifact_references((_declaration("large.json"),), output_dir, 4)





@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("relative_path", r"evidence\report.json"),
        ("display_name", r"report\json"),
    ],
)
def test_artifact_protocol_rejects_single_backslash_separators(
    field: str,
    value: str,
) -> None:
    metadata: dict[str, object] = {
        "relative_path": "evidence/report.json",
        "display_name": "report.json",
        "media_type": "application/json",
        "size_bytes": 1,
        "sha256": "a" * 64,
    }
    metadata[field] = value
    with pytest.raises(ValueError):
        WorkerArtifactReference(**metadata)


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="FIFO creation is unavailable")
def test_worker_rejects_fifo_without_blocking(tmp_path: Path) -> None:
    output_dir = tmp_path / "output"
    output_dir.mkdir()
    fifo = output_dir / "pipe"
    os.mkfifo(fifo)

    with pytest.raises(WorkerBootstrapError, match="regular file"):
        _artifact_references((_declaration("pipe"),), output_dir, 4096)


def test_worker_rejects_hard_linked_artifacts(tmp_path: Path) -> None:
    output_dir = tmp_path / "output"
    output_dir.mkdir()
    original = output_dir / "original.json"
    original.write_text("{}", encoding="utf-8")
    linked = output_dir / "linked.json"
    try:
        os.link(original, linked)
    except OSError:
        pytest.skip("Hard-link creation is unavailable on this platform")

    with pytest.raises(WorkerBootstrapError, match="Hard-linked"):
        _artifact_references((_declaration("linked.json"),), output_dir, 4096)
