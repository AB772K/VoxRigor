from __future__ import annotations

import argparse
import fnmatch
import json
import sys
from pathlib import Path
from typing import Any

TAG_RULESET_PATTERN = "refs/tags/v*"
REQUIRED_RULES = frozenset({"creation", "update", "deletion"})
IMMUTABILITY_RULES = frozenset({"update", "deletion"})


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


def _ruleset_for_ref(
    ruleset: dict[str, Any], ref_name: str
) -> frozenset[str] | None:
    if ruleset.get("target") != "tag" or ruleset.get("enforcement") != "active":
        return None

    conditions = ruleset.get("conditions")
    if not isinstance(conditions, dict):
        return None
    ref_condition = conditions.get("ref_name")
    if not isinstance(ref_condition, dict):
        return None

    include = ref_condition.get("include")
    exclude = ref_condition.get("exclude", [])
    if not isinstance(include, list) or TAG_RULESET_PATTERN not in include:
        return None
    if not isinstance(exclude, list):
        return None
    if not all(isinstance(pattern, str) for pattern in include + exclude):
        return None
    if not any(fnmatch.fnmatchcase(ref_name, pattern) for pattern in include):
        return None
    if any(fnmatch.fnmatchcase(ref_name, pattern) for pattern in exclude):
        return None

    raw_rules = ruleset.get("rules")
    if not isinstance(raw_rules, list):
        return None
    return frozenset(
        rule.get("type")
        for rule in raw_rules
        if isinstance(rule, dict) and isinstance(rule.get("type"), str)
    )


def verify_tag_ruleset(
    rulesets: list[dict[str, Any]], tag_name: str
) -> dict[str, Any]:
    if not tag_name.startswith("v"):
        raise ValueError("Release tag must begin with 'v'.")

    ref_name = f"refs/tags/{tag_name}"
    applicable: list[tuple[dict[str, Any], frozenset[str]]] = []
    for ruleset in rulesets:
        rule_types = _ruleset_for_ref(ruleset, ref_name)
        if rule_types is not None:
            applicable.append((ruleset, rule_types))

    creation_rulesets = [
        ruleset for ruleset, types in applicable if "creation" in types
    ]
    immutability_rulesets = [
        ruleset
        for ruleset, types in applicable
        if IMMUTABILITY_RULES.issubset(types)
    ]

    for creation_ruleset in creation_rulesets:
        for immutable_ruleset in immutability_rulesets:
            if creation_ruleset is immutable_ruleset:
                continue

            visible_creation_bypass = creation_ruleset.get("bypass_actors")
            if isinstance(visible_creation_bypass, list) and not visible_creation_bypass:
                continue

            visible_immutability_bypass = immutable_ruleset.get("bypass_actors")
            if (
                isinstance(visible_immutability_bypass, list)
                and visible_immutability_bypass
            ):
                continue

            return {
                "tag": tag_name,
                "pattern": TAG_RULESET_PATTERN,
                "creation_ruleset": {
                    "id": creation_ruleset.get("id"),
                    "name": creation_ruleset.get("name"),
                },
                "immutability_ruleset": {
                    "id": immutable_ruleset.get("id"),
                    "name": immutable_ruleset.get("name"),
                },
                "required_rules": sorted(REQUIRED_RULES),
                "bypass_actors_visible": (
                    isinstance(visible_creation_bypass, list)
                    and isinstance(visible_immutability_bypass, list)
                ),
            }

    required = ", ".join(sorted(REQUIRED_RULES))
    raise ValueError(
        f"No layered active tag rulesets protect {ref_name}. Configure separate "
        f"target='tag' rulesets with exact include='{TAG_RULESET_PATTERN}': "
        "one with 'creation' and an authorized maintainer bypass, and a distinct "
        "one with 'update' plus 'deletion' and no bypass actors. "
        f"Required rule types: {required}."
    )


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Require layered active protection for a VoxRigor version tag."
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
        f"Verified layered tag protection for {verified['tag']}: "
        f"creation ruleset {verified['creation_ruleset']['name']!r}; "
        f"immutability ruleset {verified['immutability_ruleset']['name']!r}."
    )
    print(
        "Maintainer check required: confirm the creation bypass list contains only "
        "authorized accounts and the immutability ruleset has no bypass actors."
    )
    if not verified["bypass_actors_visible"]:
        print(
            "GitHub did not expose all bypass_actors to this read-only check; "
            "complete the confirmation in repository Settings."
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
