from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

REQUIRED_WORKFLOWS = (
    "CI",
    "Python dependency audit and SBOM",
    "Build and validate Python distributions",
    "Linux rootless Podman worker integration",
    "Optional real-model smoke tests",
)


def read_run_records(path: Path) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(
                f"Invalid JSON in workflow-run evidence line {line_number}: {exc}"
            ) from exc
        if not isinstance(record, dict):
            raise ValueError(f"Workflow-run evidence line {line_number} must be a JSON object.")
        records.append(record)
    return records


def _integer(value: Any, field: str) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Workflow-run field {field!r} must be an integer.") from exc


def _run_order(record: dict[str, Any]) -> tuple[str, int, int]:
    created_at = record.get("created_at")
    if not isinstance(created_at, str):
        created_at = ""
    return (
        created_at,
        _integer(record.get("run_number"), "run_number"),
        _integer(record.get("run_attempt"), "run_attempt"),
    )


def select_required_runs(
    records: list[dict[str, Any]], tag_name: str, tag_sha: str
) -> list[dict[str, Any]]:
    selected: list[dict[str, Any]] = []

    for workflow in sorted(REQUIRED_WORKFLOWS):
        candidates = [
            record
            for record in records
            if record.get("name") == workflow
            and record.get("event") == "push"
            and record.get("head_branch") == tag_name
            and record.get("head_sha") == tag_sha
        ]
        if not candidates:
            raise ValueError(
                f"No tag-specific validation run exists for {workflow} ({tag_name}, {tag_sha})."
            )

        latest = max(candidates, key=_run_order)
        status = latest.get("status")
        conclusion = latest.get("conclusion") or ""
        if status != "completed" or conclusion != "success":
            raise ValueError(
                f"Latest run for {workflow} is {status}/{conclusion}; "
                "refusing to create a draft release."
            )

        run_id = _integer(latest.get("id"), "id")
        if run_id <= 0:
            raise ValueError(f"Latest run for {workflow} has no valid run ID.")
        url = latest.get("html_url")
        if not isinstance(url, str) or not url:
            raise ValueError(f"Latest run for {workflow} has no workflow URL.")

        selected.append(
            {
                "name": workflow,
                "run_id": run_id,
                "url": url,
                "head_sha": tag_sha,
                "created_at": latest.get("created_at"),
                "run_attempt": _integer(latest.get("run_attempt"), "run_attempt"),
            }
        )

    return selected


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Verify successful GitHub Actions runs for one exact immutable release tag."
    )
    parser.add_argument("--tag", required=True, help="Exact version tag, including leading v.")
    parser.add_argument("--sha", required=True, help="Exact 40-character tag commit SHA.")
    parser.add_argument(
        "--runs", type=Path, required=True, help="NDJSON workflow-run evidence file."
    )
    parser.add_argument(
        "--output", type=Path, required=True, help="Path for selected run evidence JSON."
    )
    parser.add_argument(
        "--github-output",
        type=Path,
        required=True,
        help="GitHub Actions GITHUB_OUTPUT file for the dependency-audit run ID.",
    )
    args = parser.parse_args()

    if not args.tag.startswith("v"):
        print("Release tag must begin with 'v'.", file=sys.stderr)
        return 2
    if len(args.sha) != 40 or any(
        character not in "0123456789abcdef" for character in args.sha.lower()
    ):
        print("Release commit SHA must be exactly 40 hexadecimal characters.", file=sys.stderr)
        return 2

    try:
        records = read_run_records(args.runs)
        selected = select_required_runs(records, args.tag, args.sha)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(
            json.dumps(selected, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        supply_run = next(
            item for item in selected if item["name"] == "Python dependency audit and SBOM"
        )
        with args.github_output.open("a", encoding="utf-8") as output:
            output.write(f"supply_run_id={supply_run['run_id']}\n")
    except (OSError, UnicodeError, ValueError) as exc:
        print(f"Release-gate verification failed: {exc}", file=sys.stderr)
        return 1

    for item in selected:
        print(f"Verified latest run: {item['name']} #{item['run_id']}")
    print("All mandatory checks passed for the exact version tag.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
