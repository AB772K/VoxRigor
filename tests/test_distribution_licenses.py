from __future__ import annotations

import csv
import json
from pathlib import Path

from voxrigor.license_material import collect_distribution_license_material


def _write_distribution(
    site_packages: Path,
    name: str,
    version: str,
    files: dict[str, bytes],
    license_expression: str | None = "MIT",
) -> None:
    dist_info = site_packages / f"{name.replace('-', '_')}-{version}.dist-info"
    dist_info.mkdir(parents=True)
    metadata_lines = [f"Name: {name}", f"Version: {version}"]
    if license_expression:
        metadata_lines.append(f"License-Expression: {license_expression}")
    metadata_lines.extend(["Project-URL: Homepage, https://example.invalid/project", ""])
    (dist_info / "METADATA").write_text("\n".join(metadata_lines), encoding="utf-8")

    recorded_paths = [f"{dist_info.name}/METADATA"]
    for relative, content in files.items():
        destination = site_packages / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(content)
        recorded_paths.append(relative)
    with (dist_info / "RECORD").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        for relative in recorded_paths:
            writer.writerow([relative, "", ""])


def test_collects_license_directory_and_named_notice_files(tmp_path: Path) -> None:
    site_packages = tmp_path / "site-packages"
    site_packages.mkdir()
    _write_distribution(
        site_packages,
        "example-lib",
        "1.2.3",
        {
            "example_lib-1.2.3.dist-info/licenses/LICENSE.txt": b"MIT license text",
            "example_lib-1.2.3.dist-info/NOTICE": b"Copyright notice",
            "example_lib/__init__.py": b"VALUE = 1\n",
        },
    )

    output = tmp_path / "capture"
    manifest = collect_distribution_license_material(site_packages, output, "core")
    assert manifest["distribution_count"] == 1
    assert manifest["distributions_with_captured_files"] == 1
    item = manifest["distributions"][0]
    assert item["status"] == "license-material-captured"
    assert len(item["captured_files"]) == 2
    assert all(len(entry["sha256"]) == 64 for entry in item["captured_files"])
    copied = output / "licenses/example-lib/1.2.3/example_lib-1.2.3.dist-info/licenses/LICENSE.txt"
    assert copied.read_bytes() == b"MIT license text"
    assert (output / "index.json").is_file()
    assert json.loads((output / "index.json").read_text(encoding="utf-8"))["profile"] == "core"


def test_records_missing_embedded_license_files_without_claiming_clearance(tmp_path: Path) -> None:
    site_packages = tmp_path / "site-packages"
    site_packages.mkdir()
    _write_distribution(site_packages, "metadata-only", "0.4.0", {})

    manifest = collect_distribution_license_material(site_packages, tmp_path / "capture", "audio")
    item = manifest["distributions"][0]
    assert item["status"] == "metadata-only-no-license-file-captured"
    assert item["captured_files"] == []
    assert manifest["distributions_without_captured_files"] == 1
    assert any("does not grant permission" in note for note in manifest["limitations"])


def test_excludes_first_party_and_requested_distribution_names(tmp_path: Path) -> None:
    site_packages = tmp_path / "site-packages"
    site_packages.mkdir()
    _write_distribution(site_packages, "voxrigor", "0.2.0", {})
    _write_distribution(site_packages, "example-third-party", "2.0", {})
    _write_distribution(site_packages, "excluded-by-argument", "3.0", {})

    manifest = collect_distribution_license_material(
        site_packages,
        tmp_path / "capture",
        "dev",
        exclude_distributions=frozenset({"voxrigor", "excluded-by-argument"}),
    )
    assert [item["normalized_name"] for item in manifest["distributions"]] == [
        "example-third-party"
    ]


def test_does_not_capture_source_code_from_a_package_named_licenses(tmp_path: Path) -> None:
    site_packages = tmp_path / "site-packages"
    site_packages.mkdir()
    _write_distribution(
        site_packages,
        "license-parser",
        "1.0.0",
        {
            "license_parser/licenses/__init__.py": b"PACKAGE_CODE = True\\n",
            "license_parser/licenses/_spdx.py": b"SPDX_DATA = {}\\n",
            "license_parser/licenses/__pycache__/__init__.cpython-311.pyc": b"bytecode",
            "license_parser/LICENSE.txt": b"Actual license notice",
            "license_parser/LICENSE.py": b"Source file with misleading name",
        },
    )

    manifest = collect_distribution_license_material(site_packages, tmp_path / "capture", "core")
    files = manifest["distributions"][0]["captured_files"]
    assert [Path(item["source_path"]).name for item in files] == ["LICENSE.txt"]


def test_captures_declared_style_text_file_below_dist_info_licenses(tmp_path: Path) -> None:
    site_packages = tmp_path / "site-packages"
    site_packages.mkdir()
    _write_distribution(
        site_packages,
        "named-license",
        "1.0.0",
        {
            "named_license-1.0.0.dist-info/licenses/Apache-2.0.txt": b"Apache license text",
            "named_license-1.0.0.dist-info/licenses/helper.py": b"not a notice",
        },
    )

    manifest = collect_distribution_license_material(site_packages, tmp_path / "capture", "core")
    files = manifest["distributions"][0]["captured_files"]
    assert len(files) == 1
    assert files[0]["source_path"].endswith("Apache-2.0.txt")
