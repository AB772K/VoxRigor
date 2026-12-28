from __future__ import annotations

import re
from pathlib import Path

_NAME_PATTERN = re.compile(r"^([A-Za-z0-9_.-]+)==([^=\s]+)$")


def canonical_distribution_name(name: str) -> str:
    """Normalize a Python distribution name according to separator rules."""

    return re.sub(r"[-_.]+", "-", name).lower()


def read_exact_distribution_pins(path: Path) -> dict[str, tuple[str, str]]:
    """Read a strict name==version lock, keyed by normalized package name."""

    pins: dict[str, tuple[str, str]] = {}
    for line_number, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        match = _NAME_PATTERN.fullmatch(line)
        if match is None:
            raise ValueError(
                f"{path}:{line_number}: expected an exact name==version pin, got {line!r}"
            )
        name, version = match.groups()
        normalized = canonical_distribution_name(name)
        if normalized in pins:
            raise ValueError(f"{path}:{line_number}: duplicate normalized package name {name!r}")
        pins[normalized] = (name, version)
    if not pins:
        raise ValueError(f"{path}: no package pins found")
    return pins
