from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

SCRIPT = Path(__file__).parents[1] / "scripts" / "verify_tag_ruleset.py"
TAG = "v0.3.0rc1"


def _ruleset(
    name: str, rules: list[str], **overrides: Any
) -> dict[str, Any]:
    value: dict[str, Any] = {
        "id": 42,
        "name": name,
        "target": "tag",
        "enforcement": "active",
        "conditions": {
            "ref_name": {
                "include": ["refs/tags/v*"],
                "exclude": [],
            }
        },
        "rules": [{"type": rule} for rule in rules],
    }
    value.update(overrides)
    return value


def _valid_rulesets() -> list[dict[str, Any]]:
    return [
        _ruleset(
            "Authorized version-tag creation",
            ["creation"],
            bypass_actors=[{"actor_type": "User", "actor_id": 114858530}],
        ),
        _ruleset(
            "Immutable version tags",
            ["update", "deletion"],
            bypass_actors=[],
        ),
    ]


def _invoke(
    tmp_path: Path, rulesets: Any, tag: str = TAG
) -> subprocess.CompletedProcess[str]:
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


def test_layered_active_version_tag_rulesets_are_accepted(tmp_path: Path) -> None:
    result = _invoke(tmp_path, _valid_rulesets())

    assert result.returncode == 0, result.stderr
    assert "Verified layered tag protection" in result.stdout
    assert "Maintainer check required" in result.stdout


def test_single_ruleset_cannot_combine_creation_bypass_and_immutability(
    tmp_path: Path,
) -> None:
    ruleset = _ruleset(
        "Single ruleset",
        ["creation", "update", "deletion"],
        bypass_actors=[{"actor_type": "User", "actor_id": 114858530}],
    )

    result = _invoke(tmp_path, [ruleset])

    assert result.returncode == 1
    assert "separate target='tag' rulesets" in result.stderr


def test_creation_ruleset_is_required(tmp_path: Path) -> None:
    rulesets = _valid_rulesets()[1:]

    result = _invoke(tmp_path, rulesets)

    assert result.returncode == 1


@pytest.mark.parametrize("missing_rule", ["update", "deletion"])
def test_immutability_ruleset_requires_update_and_deletion(
    tmp_path: Path, missing_rule: str
) -> None:
    rulesets = [
        _valid_rulesets()[0],
        _ruleset(
            "Incomplete immutability ruleset",
            sorted({"update", "deletion"} - {missing_rule}),
            bypass_actors=[],
        ),
    ]

    result = _invoke(tmp_path, rulesets)

    assert result.returncode == 1


def test_immutability_ruleset_must_not_expose_bypass_actors(
    tmp_path: Path,
) -> None:
    rulesets = _valid_rulesets()
    rulesets[1]["bypass_actors"] = [{"actor_type": "User", "actor_id": 114858530}]

    result = _invoke(tmp_path, rulesets)

    assert result.returncode == 1


def test_creation_ruleset_must_allow_an_authorized_creator_when_visible(
    tmp_path: Path,
) -> None:
    rulesets = _valid_rulesets()
    rulesets[0]["bypass_actors"] = []

    result = _invoke(tmp_path, rulesets)

    assert result.returncode == 1


@pytest.mark.parametrize("enforcement", ["disabled", "evaluate"])
def test_non_active_rulesets_are_rejected(tmp_path: Path, enforcement: str) -> None:
    rulesets = _valid_rulesets()
    rulesets[0]["enforcement"] = enforcement

    result = _invoke(tmp_path, rulesets)

    assert result.returncode == 1


def test_branch_rulesets_do_not_protect_version_tags(tmp_path: Path) -> None:
    rulesets = _valid_rulesets()
    rulesets[0]["target"] = "branch"
    rulesets[1]["target"] = "branch"

    result = _invoke(tmp_path, rulesets)

    assert result.returncode == 1


def test_rulesets_must_include_exact_version_tag_pattern(tmp_path: Path) -> None:
    rulesets = _valid_rulesets()
    for ruleset in rulesets:
        ruleset["conditions"]["ref_name"]["include"] = ["refs/tags/*"]

    result = _invoke(tmp_path, rulesets)

    assert result.returncode == 1


def test_excluded_release_tag_is_rejected(tmp_path: Path) -> None:
    rulesets = _valid_rulesets()
    for ruleset in rulesets:
        ruleset["conditions"]["ref_name"]["exclude"] = ["refs/tags/v*"]

    result = _invoke(tmp_path, rulesets)

    assert result.returncode == 1


def test_rulesets_without_visible_bypass_lists_are_accepted_with_warning(
    tmp_path: Path,
) -> None:
    rulesets = _valid_rulesets()
    rulesets[0].pop("bypass_actors")
    rulesets[1].pop("bypass_actors")

    result = _invoke(tmp_path, rulesets)

    assert result.returncode == 0, result.stderr
    assert "Maintainer check required" in result.stdout
    assert "GitHub did not expose all bypass_actors" in result.stdout


def test_non_version_tag_is_rejected(tmp_path: Path) -> None:
    result = _invoke(tmp_path, _valid_rulesets(), tag="release-0.3.0")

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


def test_draft_workflow_checks_layered_tag_rulesets_before_tag_workflow_gates() -> None:
    workflow = SCRIPT.parents[1] / ".github" / "workflows" / "draft-release.yml"
    source = workflow.read_text(encoding="utf-8")

    assert "rulesets?includes_parents=true" in source
    assert "scripts/verify_tag_ruleset.py" in source
    assert source.index("Verify active version-tag protection ruleset") < source.index(
        "Verify tag format and record exact commit"
    )
