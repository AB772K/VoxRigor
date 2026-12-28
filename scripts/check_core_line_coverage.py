#!/usr/bin/env python3
"""Enforce the documented core-business-logic line-coverage target.

CLI entry points are integration shells rather than core business logic. The
unregistered Windows isolation modules are deferred prototypes that fail
closed and are outside the currently supported isolated-worker backend. They
remain in the normal project-wide coverage report, but are excluded from this
specific 90% core-logic metric.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path, PurePosixPath
from typing import Any

MINIMUM_PERCENT = 90.0


def normalized_source_path(raw_path: str) -> str | None:
    """Return a repository-relative VoxRigor source path, if applicable."""

    normalized = raw_path.replace("\\", "/")
    marker = "src/voxrigor/"
    marker_index = normalized.find(marker)
    if marker_index < 0:
        return None
    return normalized[marker_index:]


def is_core_business_module(source_path: str) -> bool:
    """Exclude presentation wrappers and unregistered Windows prototypes."""

    path = PurePosixPath(source_path)
    filename = path.name
    if filename == "__main__.py" or filename == "cli.py" or filename.endswith("_cli.py"):
        return False
    return not ("plugin_worker" in path.parts and filename.startswith("windows_"))


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("Usage: check_core_line_coverage.py coverage.json", file=sys.stderr)
        return 2

    try:
        report: dict[str, Any] = json.loads(Path(argv[1]).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"Could not read coverage JSON: {exc}", file=sys.stderr)
        return 2

    files = report.get("files")
    if not isinstance(files, dict):
        print("Coverage JSON does not contain a per-file 'files' object.", file=sys.stderr)
        return 2

    selected: list[tuple[str, int, int]] = []
    for raw_path, details in files.items():
        if not isinstance(raw_path, str) or not isinstance(details, dict):
            continue
        source_path = normalized_source_path(raw_path)
        if source_path is None or not is_core_business_module(source_path):
            continue
        summary = details.get("summary")
        if not isinstance(summary, dict):
            continue
        statements = summary.get("num_statements")
        covered = summary.get("covered_lines")
        if isinstance(statements, int) and isinstance(covered, int) and statements > 0:
            selected.append((source_path, statements, covered))

    total_statements = sum(item[1] for item in selected)
    covered_statements = sum(item[2] for item in selected)
    if total_statements == 0:
        print(
            "No core business-logic source files were found in the coverage report.",
            file=sys.stderr,
        )
        return 2

    percent = covered_statements * 100.0 / total_statements
    print(
        f"Core business-logic line coverage: {percent:.2f}% "
        f"({covered_statements}/{total_statements} executable lines); "
        f"required: {MINIMUM_PERCENT:.2f}% across {len(selected)} modules."
    )
    if percent < MINIMUM_PERCENT:
        print("Modules below 90% line coverage:")
        for source_path, statements, covered in sorted(selected):
            module_percent = covered * 100.0 / statements
            if module_percent < MINIMUM_PERCENT:
                missing = statements - covered
                print(f"  {source_path}: {module_percent:.2f}% ({missing} uncovered)")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
