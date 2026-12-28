from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

SCRIPT = Path(__file__).parents[1] / "scripts" / "verify_release_gate_runs.py"
TAG = "v0.3.0rc1"
SHA = "a" * 40
WORKFLOWS = (
    "CI",
    "Python dependency audit and SBOM",
    "Build and validate Python distributions",
    "Linux rootless Podman worker integration",
    "Optional real-model smoke tests",
)


def _record(name: str, run_id: int, **overrides: Any) -> dict[str, Any]:
    record: dict[str, Any] = {
        "name": name,
        "event": "push",
        "status": "completed",
        "conclusion": "success",
        "id": run_id,
        "html_url": f"https://github.com/AB772K/VoxRigor/actions/runs/{run_id}",
        "head_sha": SHA,
        "head_branch": TAG,
        "created_at": f"2026-12-29T00:{run_id % 60:02d}:00Z",
        "run_number": run_id,
        "run_attempt": 1,
    }
    record.update(overrides)
    return record


def _invoke(tmp_path: Path, records: list[dict[str, Any]]) -> subprocess.CompletedProcess[str]:
    runs_path = tmp_path / "tag-runs.ndjson"
    output_path = tmp_path / "required-check-runs.json"
    github_output = tmp_path / "github-output.txt"
    runs_path.write_text(
        "".join(json.dumps(record) + "\n" for record in records),
        encoding="utf-8",
    )
    return subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            "--tag",
            TAG,
            "--sha",
            SHA,
            "--runs",
            str(runs_path),
            "--output",
            str(output_path),
            "--github-output",
            str(github_output),
        ],
        check=False,
        capture_output=True,
        text=True,
    )


def _all_successful_runs() -> list[dict[str, Any]]:
    return [_record(name, index + 100) for index, name in enumerate(WORKFLOWS)]


def test_all_required_tag_runs_are_selected_and_written(tmp_path: Path) -> None:
    result = _invoke(tmp_path, _all_successful_runs())

    assert result.returncode == 0, result.stderr
    evidence = json.loads((tmp_path / "required-check-runs.json").read_text(encoding="utf-8"))
    assert {item["name"] for item in evidence} == set(WORKFLOWS)
    assert all(item["head_sha"] == SHA for item in evidence)
    assert "supply_run_id=101" in (tmp_path / "github-output.txt").read_text(encoding="utf-8")
    assert "All mandatory checks passed" in result.stdout


def test_missing_head_branch_is_not_accepted(tmp_path: Path) -> None:
    records = _all_successful_runs()
    records[0].pop("head_branch")

    result = _invoke(tmp_path, records)

    assert result.returncode == 1
    assert "No tag-specific validation run exists for CI" in result.stderr


@pytest.mark.parametrize(
    "overrides",
    [
        {"head_sha": "b" * 40},
        {"head_branch": "v0.3.0rc2"},
        {"event": "pull_request"},
    ],
)
def test_runs_for_another_sha_tag_or_event_are_rejected(
    tmp_path: Path, overrides: dict[str, Any]
) -> None:
    records = _all_successful_runs()
    records[0].update(overrides)

    result = _invoke(tmp_path, records)

    assert result.returncode == 1
    assert "No tag-specific validation run exists for CI" in result.stderr


def test_latest_failed_attempt_overrides_an_earlier_success(tmp_path: Path) -> None:
    records = _all_successful_runs()
    records.extend(
        [
            _record(
                "CI",
                200,
                status="completed",
                conclusion="failure",
                created_at="2026-12-29T01:00:00Z",
                run_number=200,
            )
        ]
    )

    result = _invoke(tmp_path, records)

    assert result.returncode == 1
    assert "Latest run for CI is completed/failure" in result.stderr


def test_malformed_run_evidence_is_rejected(tmp_path: Path) -> None:
    runs_path = tmp_path / "tag-runs.ndjson"
    runs_path.write_text("{not-json}\n", encoding="utf-8")

    result = subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            "--tag",
            TAG,
            "--sha",
            SHA,
            "--runs",
            str(runs_path),
            "--output",
            str(tmp_path / "required-check-runs.json"),
            "--github-output",
            str(tmp_path / "github-output.txt"),
        ],
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 1
    assert "Invalid JSON" in result.stderr


def test_workflow_projects_branch_identity_for_the_verifier() -> None:
    workflow = SCRIPT.parents[1] / ".github" / "workflows" / "draft-release.yml"
    source = workflow.read_text(encoding="utf-8")

    assert "head_branch: .head_branch" in source
    assert "scripts/verify_release_gate_runs.py" in source
