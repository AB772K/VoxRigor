from pathlib import Path

from typer.testing import CliRunner

from voxrigor.cli import app

runner = CliRunner()


def test_cli_help() -> None:
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    assert "Reproducible security research" in result.stdout


def test_init_validate_list_run_and_report(tmp_path: Path) -> None:
    project_dir = tmp_path / "research"
    init_result = runner.invoke(app, ["init", str(project_dir), "--name", "CLI Lab"])
    assert init_result.exit_code == 0, init_result.stdout

    manifest_path = project_dir / "voxrigor.json"
    validate_result = runner.invoke(app, ["validate", str(manifest_path)])
    assert validate_result.exit_code == 0, validate_result.stdout

    list_result = runner.invoke(app, ["tests"])
    assert list_result.exit_code == 0
    assert "core.runtime-info" in list_result.stdout

    run_result = runner.invoke(
        app,
        ["run", "--project", str(manifest_path), "--output", str(project_dir / "runs")],
    )
    assert run_result.exit_code == 0, run_result.stdout
    report_files = list((project_dir / "runs").glob("*/report.json"))
    assert len(report_files) == 1

    report_result = runner.invoke(app, ["report", str(report_files[0])])
    assert report_result.exit_code == 0, report_result.stdout
    assert "CLI Lab" in report_result.stdout


def test_cli_validation_failure_has_nonzero_exit(tmp_path: Path) -> None:
    result = runner.invoke(app, ["validate", str(tmp_path / "missing.json")])
    assert result.exit_code == 2
    assert "not found" in result.output.lower()


def test_asvspoof2021_import_cli_creates_normalized_manifest(tmp_path: Path) -> None:
    protocol = tmp_path / "trial_metadata.txt"
    scores = tmp_path / "score.txt"
    output_dir = tmp_path / "imported"
    protocol.write_text(
        "SPK1 LA_E_01 alaw ita_tx A07 bonafide notrim eval\n"
        "SPK2 LA_E_02 gsm loc_tx A08 spoof notrim eval\n",
        encoding="utf-8",
    )
    scores.write_text("LA_E_02 -0.4\nLA_E_01 0.9\n", encoding="utf-8")

    result = runner.invoke(
        app,
        [
            "benchmark",
            "import-asvspoof2021-cm",
            str(protocol),
            str(scores),
            "--track",
            "LA",
            "--subset",
            "eval",
            "--threshold",
            "0.0",
            "--score-direction",
            "higher_is_genuine",
            "--output-dir",
            str(output_dir),
            "--access-date",
            "2026-12-30",
        ],
    )

    assert result.exit_code == 0, result.output
    assert "Trials matched: 2" in result.output
    assert "Selected evaluation trials: 2" in result.output
    assert "does not verify dataset access" in result.output
    assert (output_dir / "scores.csv").is_file()
    assert (output_dir / "benchmark.json").is_file()


def test_asvspoof2021_import_cli_requires_score_direction(tmp_path: Path) -> None:
    protocol = tmp_path / "trial_metadata.txt"
    scores = tmp_path / "score.txt"
    protocol.write_text(
        "SPK1 LA_E_01 alaw ita_tx A07 bonafide notrim eval\n"
        "SPK2 LA_E_02 gsm loc_tx A08 spoof notrim eval\n",
        encoding="utf-8",
    )
    scores.write_text("LA_E_01 0.9\nLA_E_02 -0.4\n", encoding="utf-8")

    result = runner.invoke(
        app,
        [
            "benchmark",
            "import-asvspoof2021-cm",
            str(protocol),
            str(scores),
            "--track",
            "LA",
            "--subset",
            "eval",
            "--threshold",
            "0.0",
        ],
    )

    assert result.exit_code != 0
    assert "Missing option" in result.output
    assert "higher_is_genuine" in result.output
    assert "lower_is_genuine" in result.output
    assert not (tmp_path / "asvspoof2021-import" / "benchmark.json").exists()
