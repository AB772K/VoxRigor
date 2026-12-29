from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

SCRIPT = Path(__file__).parents[1] / "scripts" / "verify_tag_ruleset.py"
TAG = "v0.3.0rc1"


def _ruleset(**overrides: Any) -> dict[str, Any]:
    value: dict[str, Any] = {
        "id": 42,
        "name": "Protect version tags",
        "target": "tag",
        "enforcement": "active",
        "conditions": {
            "ref_name": {
                "include": ["refs/tags/v*"],
                "exclude": [],
            }
        },
        "rules": [
            {"type": "creation"},
            {"type": "update"},
            {"type": "deletion"},
        ],
    }
    value.update(overrides)
    return value


def _invoke(tmp_path: Path, rulesets: Any, tag: str = TAG) -> subprocess.CompletedProcess[str]:
    rules_path = tmp_path / "rulesets.json"
    rules_path.write_text(json.dumps(rulesets), encoding="utf-8")
    return subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            "--rulesets",
            str(rules_path),
            "--tag",
            tag,
        ],
        check=False,
        capture_output=True,
        text=True,
    )


def test_active_version_tag_ruleset_is_accepted(tmp_path: Path) -> None:
    result = _invoke(tmp_path, [_ruleset()])

    assert result.returncode == 0, result.stderr
    assert "Verified active tag ruleset" in result.stdout
    assert "creation/update/deletion protection" in result.stdout


@pytest.mark.parametrize("enforcement", ["disabled", "evaluate"])
def test_non_active_rulesets_are_rejected(tmp_path: Path, enforcement: str) -> None:
    result = _invoke(tmp_path, [_ruleset(enforcement=enforcement)])

    assert result.returncode == 1
    assert "No active tag ruleset protects" in result.stderr


def test_branch_rulesets_do_not_protect_version_tags(tmp_path: Path) -> None:
    result = _invoke(tmp_path, [_ruleset(target="branch")])

    assert result.returncode == 1


def test_ruleset_must_include_exact_version_tag_pattern(tmp_path: Path) -> None:
    ruleset = _ruleset(
        conditions={"ref_name": {"include": ["refs/tags/*"], "exclude": []}}
    )

    result = _invoke(tmp_path, [ruleset])

    assert result.returncode == 1


def test_excluded_release_tag_is_rejected(tmp_path: Path) -> None:
    ruleset = _ruleset(
        conditions={
            "ref_name": {
                "include": ["refs/tags/v*"],
                "exclude": ["refs/tags/v*"],
            }
        }
    )

    result = _invoke(tmp_path, [ruleset])

    assert result.returncode == 1


@pytest.mark.parametrize("missing_rule", ["creation", "update", "deletion"])
def test_missing_any_immutable_tag_rule_is_rejected(
    tmp_path: Path, missing_rule: str
) -> None:
    ruleset = _ruleset(
        rules=[{"type": rule} for rule in {"creation", "update", "deletion"} - {missing_rule}]
    )

    result = _invoke(tmp_path, [ruleset])

    assert result.returncode == 1


def test_other_tag_rulesets_are_ignored_until_a_matching_one_is_found(
    tmp_path: Path,
) -> None:
    result = _invoke(
        tmp_path,
        [
            _ruleset(enforcement="disabled"),
            _ruleset(target="branch"),
            _ruleset(),
        ],
    )

    assert result.returncode == 0, result.stderr


def test_non_version_tag_is_rejected(tmp_path: Path) -> None:
    result = _invoke(tmp_path, [_ruleset()], tag="release-0.3.0")

    assert result.returncode == 1
    assert "must begin with 'v'" in result.stderr


def test_malformed_ruleset_json_is_rejected(tmp_path: Path) -> None:
    rules_path = tmp_path / "rulesets.json"
    rules_path.write_text("{invalid", encoding="utf-8")
    result = subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            "--rulesets",
            str(rules_path),
            "--tag",
            TAG,
        ],
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 1
    assert "Invalid JSON" in result.stderr


def test_draft_workflow_checks_tag_ruleset_before_tag_workflow_gates() -> None:
    workflow = SCRIPT.parents[1] / ".github" / "workflows" / "draft-release.yml"
    source = workflow.read_text(encoding="utf-8")

    assert "rulesets?includes_parents=true" in source
    assert "scripts/verify_tag_ruleset.py" in source
