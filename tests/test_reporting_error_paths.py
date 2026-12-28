from __future__ import annotations

from pathlib import Path

import pytest

import voxrigor.reporting as reporting
from voxrigor.errors import ReportError
from voxrigor.manifest import create_manifest
from voxrigor.testing import TestRunner, build_default_registry


def make_report(tmp_path: Path):
    manifest = create_manifest(tmp_path / "voxrigor.json", "Coverage Lab")
    return TestRunner(build_default_registry()).run(manifest)


def test_atomic_write_removes_temporary_file_when_replace_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "report.json"

    def fail_replace(_source: str, _destination: Path) -> None:
        raise OSError("simulated replace failure")

    monkeypatch.setattr(reporting.os, "replace", fail_replace)

    with pytest.raises(ReportError, match="Could not write"):
        reporting._atomic_write(target, '{"ok":true}')

    assert not target.exists()
    assert list(tmp_path.iterdir()) == []


def test_write_report_removes_partial_directory_after_render_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    report = make_report(tmp_path)
    output_root = tmp_path / "runs"

    def fail_render(_report: object) -> str:
        raise ReportError("simulated HTML render failure")

    monkeypatch.setattr(reporting, "render_html", fail_render)

    with pytest.raises(ReportError, match="simulated HTML"):
        reporting.write_report(report, output_root)

    assert list(output_root.iterdir()) == []


@pytest.mark.parametrize("contents", [None, "{not-json"])
def test_load_report_wraps_missing_or_invalid_files(
    tmp_path: Path, contents: str | None
) -> None:
    path = tmp_path / "report.json"
    if contents is not None:
        path.write_text(contents, encoding="utf-8")

    with pytest.raises(ReportError, match="Could not load run report"):
        reporting.load_report(path)


def test_render_html_handles_reports_without_test_results(tmp_path: Path) -> None:
    report = make_report(tmp_path).model_copy(update={"results": ()})

    rendered = reporting.render_html(report)

    assert "No tests executed" in rendered
