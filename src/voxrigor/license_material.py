from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import sys
import sysconfig
from importlib import metadata
from pathlib import Path, PurePosixPath
from typing import Any

DEFAULT_EXCLUDED_DISTRIBUTIONS = frozenset({"voxrigor", "voxrigor-demo-voice-plugin"})
_LICENSE_PREFIXES = ("license", "licence", "copying", "notice", "patents", "copyright")
_LICENSE_TEXT_SUFFIXES = frozenset({".html", ".htm", ".md", ".pdf", ".rst", ".rtf", ".txt"})


def normalize_distribution_name(value: str) -> str:
    return re.sub(r"[-_.]+", "-", value).lower()


def _is_license_material(path: PurePosixPath) -> bool:
    lowered_parts = tuple(part.lower() for part in path.parts)
    filename = path.name.lower()
    named_notice = (path.suffix.lower() in _LICENSE_TEXT_SUFFIXES or not path.suffix) and any(
        filename == prefix
        or filename.startswith(prefix + ".")
        or filename.startswith(prefix + "-")
        or filename.startswith(prefix + "_")
        for prefix in _LICENSE_PREFIXES
    )
    if named_notice:
        return True

    dist_info_license_dir = any(
        part.endswith(".dist-info")
        and index + 1 < len(lowered_parts)
        and lowered_parts[index + 1] in {"licenses", "license_files"}
        for index, part in enumerate(lowered_parts)
    )
    if not dist_info_license_dir:
        return False

    # PEP 639 stores license documents below *.dist-info/licenses. Restrict this
    # fallback to document formats so code, bytecode and helper modules inside
    # unrelated packages named "licenses" are never copied as legal notices.
    return path.suffix.lower() in _LICENSE_TEXT_SUFFIXES


def _metadata_value(package_metadata: metadata.PackageMetadata, key: str) -> str | None:
    try:
        return package_metadata[key]
    except KeyError:
        return None


def _safe_component(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_.+-]+", "_", value).strip("._")
    return cleaned or "unknown"


def _distribution_record(
    distribution: metadata.Distribution, site_packages: Path, output_dir: Path
) -> dict[str, Any]:
    metadata_map = distribution.metadata
    name = _metadata_value(metadata_map, "Name") or "unknown"
    version = str(distribution.version or "unknown")
    normalized_name = normalize_distribution_name(name)
    record: dict[str, Any] = {
        "name": name,
        "normalized_name": normalized_name,
        "version": version,
        "license_expression": _metadata_value(metadata_map, "License-Expression"),
        "license_metadata": _metadata_value(metadata_map, "License"),
        "license_file_metadata": sorted(metadata_map.get_all("License-File", []) or []),
        "project_urls": sorted(metadata_map.get_all("Project-URL", []) or []),
        "captured_files": [],
        "status": "metadata-only-no-license-file-captured",
    }

    try:
        package_files = distribution.files or []
    except (OSError, ValueError):
        package_files = []

    selected = sorted(
        (
            package_file
            for package_file in package_files
            if _is_license_material(PurePosixPath(str(package_file)))
        ),
        key=lambda item: str(item).casefold(),
    )
    base = site_packages.resolve()
    package_root = (
        output_dir / "licenses" / _safe_component(normalized_name) / _safe_component(version)
    )

    for package_file in selected:
        relative = PurePosixPath(str(package_file))
        if relative.is_absolute() or any(part in {"", ".", ".."} for part in relative.parts):
            continue
        try:
            source = Path(str(distribution.locate_file(package_file))).resolve(strict=True)
            source_relative = source.relative_to(base)
        except (OSError, ValueError):
            continue
        if not source.is_file():
            continue

        destination = package_root.joinpath(*relative.parts)
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, destination)
        file_bytes = destination.read_bytes()
        record["captured_files"].append(
            {
                "source_path": source_relative.as_posix(),
                "archive_path": destination.relative_to(output_dir).as_posix(),
                "size_bytes": len(file_bytes),
                "sha256": hashlib.sha256(file_bytes).hexdigest(),
            }
        )

    if record["captured_files"]:
        record["status"] = "license-material-captured"
    return record


def collect_distribution_license_material(
    site_packages: Path,
    output_dir: Path,
    profile: str,
    exclude_distributions: frozenset[str] = DEFAULT_EXCLUDED_DISTRIBUTIONS,
) -> dict[str, Any]:
    site_packages = site_packages.resolve(strict=True)
    output_dir.mkdir(parents=True, exist_ok=True)
    distributions = list(metadata.distributions(path=[str(site_packages)]))
    distributions.sort(
        key=lambda item: (
            normalize_distribution_name(_metadata_value(item.metadata, "Name") or "unknown"),
            str(item.version or "unknown"),
        )
    )

    records: list[dict[str, Any]] = []
    for distribution in distributions:
        name = _metadata_value(distribution.metadata, "Name") or "unknown"
        if normalize_distribution_name(name) in exclude_distributions:
            continue
        records.append(_distribution_record(distribution, site_packages, output_dir))
    if not records:
        raise ValueError(
            "No third-party distributions were found in the selected site-packages directory."
        )

    captured = sum(bool(record["captured_files"]) for record in records)
    manifest: dict[str, Any] = {
        "schema_version": "1.0",
        "profile": profile,
        "scope": "license-like files embedded in the installed Python distributions",
        "site_packages_relative_to_runner": site_packages.name,
        "distribution_count": len(records),
        "distributions_with_captured_files": captured,
        "distributions_without_captured_files": len(records) - captured,
        "distributions": records,
        "limitations": [
            "This is a mechanical capture of license-like files present in the installed distributions.",
            "Absence of a captured file does not mean that a distribution is unlicensed or that no notice is required.",
            "A wheel may bundle native components whose notices are not discoverable by this filename/path heuristic.",
            "This archive does not replace review of exact upstream license texts, native-library contents, source distributions, models, datasets, or container operating-system packages.",
            "The capture does not grant permission to redistribute any component.",
        ],
    }
    (output_dir / "index.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    (output_dir / "README.md").write_text(
        "# Captured third-party license materials\n\n"
        f"Profile: {profile}.\n\n"
        "This directory contains license-like files found inside the installed Python distributions, "
        "plus index.json with each distribution's version, license metadata, captured file paths "
        "and SHA-256 hashes. The capture is evidence for human review, not a legal determination. "
        "Files not found by the collector, native-library notices, source-distribution differences, "
        "model/checkpoint terms, datasets, plugins and worker-image operating-system notices require "
        "separate review. No redistribution permission is implied.\n",
        encoding="utf-8",
    )
    return manifest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Capture license-like files embedded in the active Python environment."
    )
    parser.add_argument("--profile", required=True, help="Canonical dependency profile name.")
    parser.add_argument(
        "--site-packages",
        type=Path,
        default=Path(sysconfig.get_paths()["purelib"]),
        help="Installed environment site-packages directory (defaults to the active interpreter).",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        required=True,
        help="Directory where captured files and the manifest will be written.",
    )
    parser.add_argument(
        "--exclude-distribution",
        action="append",
        default=[],
        help="First-party distribution name to exclude; may be supplied more than once.",
    )
    args = parser.parse_args(argv)

    excluded = set(DEFAULT_EXCLUDED_DISTRIBUTIONS)
    excluded.update(normalize_distribution_name(item) for item in args.exclude_distribution)
    try:
        manifest = collect_distribution_license_material(
            site_packages=args.site_packages,
            output_dir=args.output_dir,
            profile=args.profile,
            exclude_distributions=frozenset(excluded),
        )
    except (OSError, UnicodeError, ValueError) as exc:
        print(f"Could not capture distribution license materials: {exc}", file=sys.stderr)
        return 1

    print(
        "Captured license materials for "
        f"{manifest['distributions_with_captured_files']}/"
        f"{manifest['distribution_count']} third-party distributions ({args.profile})."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
