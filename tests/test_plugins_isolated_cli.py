from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from typer.testing import CliRunner

import voxrigor.plugins_cli as plugins_cli
from voxrigor.models import ProjectManifest, ResultStatus, TestDescriptor
from voxrigor.plugin_worker.protocol import WorkerExecuteResponse, WorkerSampleAccounting
from voxrigor.plugins import (
    EnabledPluginConfig,
    PluginConfig,
    PluginPermission,
)
from voxrigor.reporting import load_report

runner = CliRunner()
IMAGE = f"sha256:{'a' * 64}"


def _config(
    *grants: PluginPermission,
    plugin_id: str = "demo.voice",
) -> PluginConfig:
    return PluginConfig(
        enabled_plugins=[
            EnabledPluginConfig(
                plugin_id=plugin_id,
                granted_permissions=list(grants),
            )
        ]
    )


def _install_cli_fakes(
    monkeypatch: pytest.MonkeyPatch,
    *,
    config: PluginConfig | None = None,
) -> dict[str, Any]:
    calls: dict[str, Any] = {}
    monkeypatch.setattr(plugins_cli, "_is_supported_linux", lambda: True)
    monkeypatch.setattr(
        plugins_cli,
        "validate_plugin_config",
        lambda _path: config or _config(PluginPermission.AUDIO_READ),
    )
    manifest = ProjectManifest(name="CLI isolated test project")
    calls["manifest"] = manifest
    monkeypatch.setattr(plugins_cli, "load_manifest", lambda _path: manifest)

    worker_run_id = uuid4()
    worker_started = datetime.now(UTC)
    worker_finished = worker_started + timedelta(seconds=2)
    worker_provenance = SimpleNamespace(
        run_id=worker_run_id,
        started_at=worker_started,
        finished_at=worker_finished,
        status="succeeded",
        plugin_id="demo.voice",
        test_id="demo.voice.diagnostic",
        result_status=ResultStatus.INCONCLUSIVE.value,
        result_sha256="d" * 64,
        record_sha256="c" * 64,
        backend_id="podman-rootless-oci",
        backend_verified=True,
        enforced_controls=("no_network", "memory_limit", "cpu_limit"),
    )
    calls["worker_provenance"] = worker_provenance
    monkeypatch.setattr(
        plugins_cli,
        "load_worker_execution_provenance",
        lambda _path: worker_provenance,
    )

    class FakeBackend:
        def __init__(self, *, worker_image: str) -> None:
            calls["worker_image"] = worker_image

    def fake_execute(backend: object, spec: object, *, provenance_path: Path):
        calls["backend"] = backend
        calls["spec"] = spec
        calls["provenance_path"] = provenance_path
        descriptor = TestDescriptor(
            test_id="demo.voice.diagnostic",
            version="0.1.0",
            name="Demo isolated diagnostic",
            category="plugin_example",
            description="A fake descriptor for isolated CLI report tests.",
        )
        description = SimpleNamespace(
            metadata=SimpleNamespace(plugin_id="demo.voice", name="Demo Voice"),
            tests=(descriptor,),
        )
        result = WorkerExecuteResponse(
            request_id=str(uuid4()),
            plugin_id="demo.voice",
            test_id="demo.voice.diagnostic",
            status=ResultStatus.INCONCLUSIVE,
            measurements={"ok": True},
            limitations=("Fixture result; no real security target was tested.",),
            sample_accounting=WorkerSampleAccounting(input=1, evaluated=1, excluded=0),
        )
        worker_provenance.result_sha256 = plugins_cli._worker_result_sha256(result)
        return description, result, ()

    monkeypatch.setattr(plugins_cli, "RootlessPodmanBackend", FakeBackend)
    monkeypatch.setattr(plugins_cli, "execute_isolated_plugin_test", fake_execute)
    return calls


def _arguments(tmp_path: Path, *, provenance: Path | None = None) -> list[str]:
    return [
        "run-isolated",
        "--plugin-config",
        str(tmp_path / "plugins.json"),
        "--plugin-id",
        "demo.voice",
        "--test-id",
        "demo.voice.diagnostic",
        "--provenance",
        str(provenance or (tmp_path / "provenance.json")),
        "--worker-image",
        IMAGE,
        "--project",
        str(tmp_path / "voxrigor.json"),
    ]


def test_run_isolated_stages_hashed_audio_and_uses_explicit_limits(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = _install_cli_fakes(monkeypatch)
    audio = tmp_path / "voice sample.wav"
    payload = b"authorized test audio bytes"
    audio.write_bytes(payload)
    args = _arguments(tmp_path) + [
        "--output",
        str(tmp_path / "runs"),
        "--input-file",
        str(audio),
        "--input-kind",
        "audio",
        "--wall-time-seconds",
        "120",
        "--cpu-time-seconds",
        "90",
        "--memory-mib",
        "512",
        "--process-count",
        "4",
        "--open-file-count",
        "64",
        "--output-mib",
        "16",
    ]

    result = runner.invoke(plugins_cli.plugins_app, args)

    assert result.exit_code == 0, result.output
    assert "Isolated plugin execution completed." in result.output
    assert "no in-process fallback" in result.output
    spec = calls["spec"]
    assert calls["worker_image"] == IMAGE
    assert spec.plugin_id == "demo.voice"
    assert spec.test_id == "demo.voice.diagnostic"
    assert spec.project_name == "CLI isolated test project"
    assert spec.granted_permissions == (PluginPermission.AUDIO_READ,)
    assert spec.policy.wall_time_seconds == 120
    assert spec.policy.cpu_time_seconds == 90
    assert spec.policy.memory_bytes == 512 * 1024 * 1024
    assert spec.policy.process_count == 4
    assert spec.policy.open_file_count == 64
    assert spec.policy.output_bytes == 16 * 1024 * 1024
    assert len(spec.staged_inputs) == 1
    staged = spec.staged_inputs[0]
    assert staged.source_path == audio.resolve()
    assert staged.reference.input_id == "input-001"
    assert staged.reference.display_name == audio.name
    assert staged.reference.media_kind == "audio"
    assert staged.reference.size_bytes == len(payload)
    assert staged.reference.sha256 == hashlib.sha256(payload).hexdigest()
    assert calls["provenance_path"] == (tmp_path / "provenance.json")

    report_files = list((tmp_path / "runs").glob("*/report.json"))
    assert len(report_files) == 1
    loaded_report = load_report(report_files[0])
    assert loaded_report.run_id == calls["worker_provenance"].run_id
    assert loaded_report.project_id == calls["manifest"].project_id
    assert loaded_report.project_name == "CLI isolated test project"
    assert loaded_report.summary.total == 1
    assert loaded_report.summary.inconclusive == 1
    assert loaded_report.results[0].test.test_id == "demo.voice.diagnostic"
    assert loaded_report.results[0].measurements == {"ok": True}
    assert loaded_report.results[0].sample_accounting.input == 1
    assert loaded_report.results[0].evidence[0]["type"] == "worker_execution_provenance"
    assert loaded_report.results[0].evidence[0]["record_sha256"] == "c" * 64
    assert (report_files[0].parent / "report.html").is_file()
    assert "Report JSON:" in result.output
    assert "Report HTML:" in result.output


def test_run_isolated_refuses_plugin_not_in_allow_list(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = _install_cli_fakes(
        monkeypatch, config=_config(PluginPermission.AUDIO_READ, plugin_id="other.voice")
    )

    result = runner.invoke(plugins_cli.plugins_app, _arguments(tmp_path))

    assert result.exit_code == 2
    assert "not enabled" in result.output
    assert "worker_image" not in calls


def test_run_isolated_requires_media_permission_for_staged_inputs(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = _install_cli_fakes(monkeypatch, config=_config(PluginPermission.FILESYSTEM_READ))
    input_file = tmp_path / "sample.wav"
    input_file.write_bytes(b"audio")

    result = runner.invoke(
        plugins_cli.plugins_app,
        _arguments(tmp_path) + ["--input-file", str(input_file), "--input-kind", "audio"],
    )

    assert result.exit_code == 2
    assert "requires the 'audio.read' grant" in result.output
    assert "worker_image" not in calls


def test_run_isolated_requires_artifact_destination_for_write_grant(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = _install_cli_fakes(monkeypatch, config=_config(PluginPermission.FILESYSTEM_WRITE))

    result = runner.invoke(plugins_cli.plugins_app, _arguments(tmp_path))

    assert result.exit_code == 2
    assert "requires --artifact-directory" in result.output
    assert "worker_image" not in calls


def test_run_isolated_rejects_non_linux_and_relative_provenance_paths(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_cli_fakes(monkeypatch)
    monkeypatch.setattr(plugins_cli, "_is_supported_linux", lambda: False)

    unsupported = runner.invoke(plugins_cli.plugins_app, _arguments(tmp_path))
    assert unsupported.exit_code == 2
    assert "native Linux" in unsupported.output

    monkeypatch.setattr(plugins_cli, "_is_supported_linux", lambda: True)
    relative = runner.invoke(
        plugins_cli.plugins_app,
        _arguments(tmp_path, provenance=Path("relative-provenance.json")),
    )
    assert relative.exit_code == 2
    assert "--provenance must be an absolute path" in relative.output


def test_build_staged_inputs_rejects_symlinks_and_hard_links(tmp_path: Path) -> None:
    source = tmp_path / "source.wav"
    source.write_bytes(b"audio")
    symlink = tmp_path / "symlink.wav"
    hardlink = tmp_path / "hardlink.wav"

    try:
        symlink.symlink_to(source)
    except (NotImplementedError, OSError):
        pytest.skip("Symbolic links are unavailable on this runner")
    with pytest.raises(ValueError, match="symbolic link"):
        plugins_cli._build_staged_inputs([symlink], media_kind="audio")

    try:
        hardlink.hardlink_to(source)
    except (NotImplementedError, OSError):
        pytest.skip("Hard links are unavailable on this runner")
    with pytest.raises(ValueError, match="Hard-linked"):
        plugins_cli._build_staged_inputs([hardlink], media_kind="audio")
