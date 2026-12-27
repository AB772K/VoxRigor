from __future__ import annotations

import argparse
import difflib
import re
import sys
from pathlib import Path

PROFILES = ("core", "audio", "speaker", "pad-onnx", "dev", "example-plugin")
PIN_PATTERN = re.compile(r"^([A-Za-z0-9_.-]+)==([^=\s]+)$")


def read_pins(path: Path) -> list[str]:
    if not path.is_file():
        raise SystemExit(f"Resolution file does not exist: {path}")

    pins = [
        line.strip()
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]
    if not pins:
        raise SystemExit(f"Resolution file is empty: {path}")

    seen: set[str] = set()
    for pin in pins:
        match = PIN_PATTERN.fullmatch(pin)
        if match is None:
            raise SystemExit(
                f"Non-exact requirement in {path}: {pin!r}. "
                "Only exact package==version pins are allowed."
            )
        normalized = re.sub(r"[-_.]+", "-", match.group(1)).lower()
        if normalized in seen:
            raise SystemExit(f"Duplicate normalized package name in {path}: {match.group(1)}")
        seen.add(normalized)
    return pins


def check_resolution(expected_path: Path, actual_path: Path) -> bool:
    expected = read_pins(expected_path)
    actual = read_pins(actual_path)
    if expected == actual:
        print(f"Resolution matches committed snapshot: {expected_path}")
        print(f"Verified {len(expected)} exact third-party package versions.")
        return True

    diff = difflib.unified_diff(
        expected,
        actual,
        fromfile=str(expected_path),
        tofile=str(actual_path),
        lineterm="",
    )
    print(
        "The resolved environment differs from the committed Linux/Python 3.11 "
        "snapshot. Review the changes, re-run the vulnerability/license checks, "
        "and update the snapshot deliberately.",
        file=sys.stderr,
    )
    print("\n".join(diff), file=sys.stderr)
    return False


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Compare an installed dependency resolution with a committed profile snapshot."
    )
    parser.add_argument("--profile", choices=PROFILES, required=True)
    parser.add_argument("--actual", type=Path, required=True)
    parser.add_argument(
        "--repository-root",
        type=Path,
        default=Path(__file__).resolve().parents[1],
    )
    args = parser.parse_args()

    expected = (
        args.repository_root
        / "requirements"
        / "resolutions"
        / "linux-py311"
        / f"{args.profile}.txt"
    )
    return 0 if check_resolution(expected, args.actual) else 1


if __name__ == "__main__":
    raise SystemExit(main())
