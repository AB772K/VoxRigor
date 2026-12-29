from __future__ import annotations

import argparse
import fnmatch
import json
import sys
from pathlib import Path
from typing import Any

TAG_RULESET_PATTERN = "refs/tags/v*"
REQUIRED_RULES = frozenset({"creation", "update", "deletion"})


def read_rulesets(path: Path) -> list[dict[str, Any]]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid JSON in ruleset evidence: {exc}") from exc

    if not isinstance(payload, list):
        raise ValueError("Ruleset evidence must be a JSON array.")

    rulesets: list[dict[str, Any]] = []
    for index, item in enumerate(payload):
        if not isinstance(item, dict):
            raise ValueError(f"Ruleset entry {index} must be a JSON object.")
        rulesets.append(item)
    return rulesets


def verify_tag_ruleset(
    rulesets: list[dict[str, Any]], tag_name: str
) -> dict[str, Any]:
    if not tag_name.startswith("v"):
        raise ValueError("Release tag must begin with 'v'.")

    ref_name = f"refs/tags/{tag_name}"
    for ruleset in rulesets:
        if ruleset.get("target") != "tag":
            continue
        if ruleset.get("enforcement") != "active":
            continue

        conditions = ruleset.get("conditions")
        if not isinstance(conditions, dict):
            continue
        ref_condition = conditions.get("ref_name")
        if not isinstance(ref_condition, dict):
            continue

        include = ref_condition.get("include")
        exclude = ref_condition.get("exclude", [])
        if not isinstance(include, list) or TAG_RULESET_PATTERN not in include:
            continue
        if not isinstance(exclude, list):
            continue
        if not all(isinstance(pattern, str) for pattern in include + exclude):
            continue
        if not any(fnmatch.fnmatchcase(ref_name, pattern) for pattern in include):
            continue
        if any(fnmatch.fnmatchcase(ref_name, pattern) for pattern in exclude):
            continue

        raw_rules = ruleset.get("rules")
        if not isinstance(raw_rules, list):
            continue
        rule_types = {
            rule.get("type")
            for rule in raw_rules
            if isinstance(rule, dict) and isinstance(rule.get("type"), str)
        }
        missing = REQUIRED_RULES - rule_types
        if missing:
            continue

        return {
            "id": ruleset.get("id"),
            "name": ruleset.get("name"),
            "target": "tag",
            "enforcement": "active",
            "pattern": TAG_RULESET_PATTERN,
            "tag": tag_name,
            "rules": sorted(REQUIRED_RULES),
        }

    required = ", ".join(sorted(REQUIRED_RULES))
    raise ValueError(
        f"No active tag ruleset protects {ref_name}. Expected target='tag', "
        f"enforcement='active', include='{TAG_RULESET_PATTERN}', and rules: {required}."
    )


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Require active protection for the selected VoxRigor version tag."
    )
    parser.add_argument("--rulesets", type=Path, required=True)
    parser.add_argument("--tag", required=True)
    args = parser.parse_args()

    try:
        rulesets = read_rulesets(args.rulesets)
        verified = verify_tag_ruleset(rulesets, args.tag)
    except (OSError, UnicodeError, ValueError) as exc:
        print(f"Tag-protection verification failed: {exc}", file=sys.stderr)
        return 1

    print(
        f"Verified active tag ruleset {verified.get('name')!r} "
        f"for {verified['tag']} with creation/update/deletion protection."
    )
    print(
        "Maintainers must separately confirm in GitHub Settings that the ruleset "
        "bypass list contains only authorized maintainers."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
