from __future__ import annotations

import sys
from pathlib import Path

from voxrigor.dependency_lock import read_exact_distribution_pins

LOCK_ROOT = Path("requirements/locks/ubuntu-py311")
PROFILES = {"core", "audio", "speaker", "pad-onnx", "dev", "example-plugin"}


def main(argv: list[str]) -> int:
    if len(argv) != 3 or argv[1] not in PROFILES:
        print(
            "Usage: validate_dependency_lock.py "
            "{core|audio|speaker|pad-onnx|dev|example-plugin} audit-requirements.txt",
            file=sys.stderr,
        )
        return 2

    profile = argv[1]
    lock_path = LOCK_ROOT / f"{profile}.txt"
    resolution_path = Path(argv[2])
    try:
        locked = read_exact_distribution_pins(lock_path)
        resolved = read_exact_distribution_pins(resolution_path)
    except (OSError, UnicodeError, ValueError) as exc:
        print(f"Could not validate dependency lock: {exc}", file=sys.stderr)
        return 2

    missing = sorted(set(locked) - set(resolved))
    unexpected = sorted(set(resolved) - set(locked))
    mismatched = sorted(
        key for key in set(locked) & set(resolved) if locked[key][1] != resolved[key][1]
    )
    if missing or unexpected or mismatched:
        print(f"Dependency lock mismatch for profile {profile!r}.")
        for key in missing:
            print(f"  Missing from installed resolution: {locked[key][0]}=={locked[key][1]}")
        for key in unexpected:
            print(f"  Not present in committed lock: {resolved[key][0]}=={resolved[key][1]}")
        for key in mismatched:
            print(
                f"  Version differs for {locked[key][0]}: "
                f"locked {locked[key][1]}, installed {resolved[key][1]}"
            )
        return 1

    print(
        f"Dependency lock matches the exact installed third-party resolution: "
        f"{len(locked)} packages ({profile}, Ubuntu/Python 3.11)."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
