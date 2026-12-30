from __future__ import annotations

import json
from pathlib import Path

from typer.testing import CliRunner

from voxrigor.cli import app

runner = CliRunner()


def _write_asvspoof_inputs(tmp_path: Path) -> tuple[Path, Path, Path, Path]:
    asv_protocol = tmp_path / "LA-ASV-protocol.txt"
    asv_scores = tmp_path / "LA-ASV-scores.txt"
    cm_protocol = tmp_path / "LA-CM-protocol.txt"
    cm_scores = tmp_path / "LA-CM-scores.txt"

    asv_protocol.write_text(
        "spk1 t1 none ita_tx - target notrim eval\n"
        "spk2 t2 none ita_tx - target notrim eval\n"
        "spk3 n1 none ita_tx - nontarget notrim eval\n"
        "spk4 n2 none ita_tx - nontarget notrim eval\n"
        "spk5 s1 none ita_tx A07 spoof notrim eval\n"
        "spk6 s2 none ita_tx A07 spoof notrim eval\n",
        encoding="utf-8",
    )
    asv_scores.write_text(
        "asv1 t1 0.9\n"
        "asv1 t2 0.8\n"
        "asv1 n1 0.2\n"
        "asv1 n2 0.1\n"
        "asv1 s1 0.3\n"
        "asv1 s2 0.1\n",
        encoding="utf-8",
    )
    cm_protocol.write_text(
        "spk1 cm1 none ita_tx - bonafide notrim eval\n"
        "spk2 cm2 none ita_tx A07 spoof notrim eval\n",
        encoding="utf-8",
    )
    cm_scores.write_text("cm1 0.9\ncm2 0.1\n", encoding="utf-8")
    return asv_protocol, asv_scores, cm_protocol, cm_scores


def test_build_c012_cli_and_decomposed_cli_end_to_end(tmp_path: Path) -> None:
    asv_protocol, asv_scores, cm_protocol, cm_scores = _write_asvspoof_inputs(tmp_path)
    cm_import_dir = tmp_path / "cm-import"
    imported = runner.invoke(
        app,
        [
            "benchmark",
            "import-asvspoof2021-cm",
            str(cm_protocol),
            str(cm_scores),
            "--score-direction",
            "higher_is_genuine",
            "--track",
            "LA",
            "--subset",
            "eval",
            "--output-dir",
            str(cm_import_dir),
        ],
    )
    assert imported.exit_code == 0, imported.output
    cm_manifest = cm_import_dir / "benchmark.json"

    c012_dir = tmp_path / "c012-output"
    built = runner.invoke(
        app,
        [
            "benchmark",
            "asvspoof2021-build-c012",
            str(asv_protocol),
            str(asv_scores),
            str(cm_manifest),
            "--score-direction",
            "higher_is_genuine",
            "--track",
            "LA",
            "--subset",
            "eval",
            "--output-dir",
            str(c012_dir),
        ],
    )
    assert built.exit_code == 0, built.output

    artifact_path = c012_dir / "asvspoof2021-decomposed-c012.json"
    provenance_path = c012_dir / "asvspoof2021-decomposed-c012-provenance.json"
    assert artifact_path.is_file()
    assert provenance_path.is_file()
    artifact = json.loads(artifact_path.read_text(encoding="utf-8"))
    provenance = json.loads(provenance_path.read_text(encoding="utf-8"))
    assert len(artifact["cells"]) == 112
    assert artifact["metric"] == "asvspoof2021-decomposed-c012-generation"
    assert provenance["source_kind"] == "recomputed_from_asv_scores"
    assert provenance["coefficient_artifact_sha256"]

    evaluated = runner.invoke(
        app,
        [
            "benchmark",
            "asvspoof2021-decomposed",
            str(cm_manifest),
            str(provenance_path),
            str(artifact_path),
        ],
    )
    assert evaluated.exit_code == 0, evaluated.output
    report = json.loads(evaluated.output)
    assert report["track"] == "LA"
    assert report["subset"] == "eval"
    assert report["coefficient_source"]["source_kind"] == "recomputed_from_asv_scores"


def test_build_c012_cli_refuses_to_overwrite_output(tmp_path: Path) -> None:
    asv_protocol, asv_scores, cm_protocol, cm_scores = _write_asvspoof_inputs(tmp_path)
    cm_import_dir = tmp_path / "cm-import"
    imported = runner.invoke(
        app,
        [
            "benchmark",
            "import-asvspoof2021-cm",
            str(cm_protocol),
            str(cm_scores),
            "--score-direction",
            "higher_is_genuine",
            "--track",
            "LA",
            "--subset",
            "eval",
            "--output-dir",
            str(cm_import_dir),
        ],
    )
    assert imported.exit_code == 0, imported.output

    output_dir = tmp_path / "c012-output"
    output_dir.mkdir()
    existing = output_dir / "asvspoof2021-decomposed-c012.json"
    existing.write_text("preserve me", encoding="utf-8")
    built = runner.invoke(
        app,
        [
            "benchmark",
            "asvspoof2021-build-c012",
            str(asv_protocol),
            str(asv_scores),
            str(cm_import_dir / "benchmark.json"),
            "--score-direction",
            "higher_is_genuine",
            "--track",
            "LA",
            "--subset",
            "eval",
            "--output-dir",
            str(output_dir),
        ],
    )
    assert built.exit_code != 0
    assert existing.read_text(encoding="utf-8") == "preserve me"
