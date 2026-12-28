from __future__ import annotations

from pathlib import Path

import pytest

from voxrigor.dependency_lock import read_exact_distribution_pins


def test_read_exact_pins_ignores_comments_and_normalizes_package_names(tmp_path: Path) -> None:
    path = tmp_path / "lock.txt"
    path.write_text(
        "# reference lock\n\nPyYAML==6.0.5\ntyping_extensions==4.16.0\n",
        encoding="utf-8",
    )

    pins = read_exact_distribution_pins(path)

    assert pins == {
        "pyyaml": ("PyYAML", "6.0.5"),
        "typing-extensions": ("typing_extensions", "4.16.0"),
    }


@pytest.mark.parametrize(
    "line",
    [
        "numpy>=2.0",
        "requests",
        "foo @ https://example.invalid/foo.whl",
        "torch==2.16.0; platform_system == 'Linux'",
    ],
)
def test_read_exact_pins_rejects_non_exact_requirements(tmp_path: Path, line: str) -> None:
    path = tmp_path / "lock.txt"
    path.write_text(line + "\n", encoding="utf-8")

    with pytest.raises(ValueError, match="exact name==version pin"):
        read_exact_distribution_pins(path)


def test_read_exact_pins_rejects_duplicate_normalized_names(tmp_path: Path) -> None:
    path = tmp_path / "lock.txt"
    path.write_text("typing_extensions==4.16.0\ntyping-extensions==4.16.0\n", encoding="utf-8")

    with pytest.raises(ValueError, match="duplicate normalized package name"):
        read_exact_distribution_pins(path)


def test_read_exact_pins_rejects_empty_lock(tmp_path: Path) -> None:
    path = tmp_path / "lock.txt"
    path.write_text("# empty lock\n", encoding="utf-8")

    with pytest.raises(ValueError, match="no package pins found"):
        read_exact_distribution_pins(path)
