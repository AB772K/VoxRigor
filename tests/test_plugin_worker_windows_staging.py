from __future__ import annotations

import hashlib
import importlib.metadata
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from voxrigor.plugin_worker.protocol import StagedInputReference
from voxrigor.plugin_worker.windows_staging import (
    WindowsAppContainerAcl,
    WindowsAppContainerStaging,
    WindowsStagingError,
)


class _FakeAcl:
    def __init__(self) -> None:
        self.directories: list[tuple[Path, str, bool]] = []
        self.files: list[Path] = []

    def apply_directory(
        self,
        path: Path,
        access: str,
        *,
        inherit: bool = False,
    ) -> None:
        self.directories.append((Path(path), access, inherit))

    def apply_file_read_execute(self, path: Path) -> None:
        self.files.append(Path(path))


def test_appcontainer_sddl_grants_only_traverse_on_private_root(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    broker = object.__new__(WindowsAppContainerAcl)
    monkeypatch.setattr(broker, "appcontainer_sid_string", lambda: "S-1-15-2-123")

    sddl = broker.security_descriptor_sddl("traverse")

    assert sddl.startswith("D:P")
    assert "(A;;FA;;;SY)" in sddl
    assert "(A;;FA;;;BA)" in sddl
    assert "(A;;FA;;;OW)" in sddl
    assert "(A;;GX;;;S-1-15-2-123)" in sddl
    assert "GRGX" not in sddl
    assert "0x1301bf" not in sddl


def test_appcontainer_sddl_uses_distinct_runtime_input_and_output_rights(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    broker = object.__new__(WindowsAppContainerAcl)
    monkeypatch.setattr(broker, "appcontainer_sid_string", lambda: "S-1-15-2-456")

    runtime = broker.security_descriptor_sddl("read_execute", inherit=True)
    output = broker.security_descriptor_sddl("modify", inherit=True)

    assert "(A;OICI;0x1200a9;;;S-1-15-2-456)" in runtime
    assert "(A;OICI;0x1301bf;;;S-1-15-2-456)" in output
    assert "(A;OICI;FA;;;OW)" in runtime
    assert "(A;OICI;FA;;;OW)" in output


def test_acl_broker_rejects_symlink_and_non_directory_targets(tmp_path: Path) -> None:
    regular_file = tmp_path / "file.txt"
    regular_file.write_text("data", encoding="utf-8")
    with pytest.raises(WindowsStagingError, match="ordinary files/directories"):
        WindowsAppContainerAcl._assert_plain_path(regular_file, directory=True)

    link = tmp_path / "directory-link"
    try:
        link.symlink_to(tmp_path, target_is_directory=True)
    except OSError:
        pytest.skip("Creating a symlink is not permitted by this test runner")
    with pytest.raises(WindowsStagingError, match="ordinary files/directories"):
        WindowsAppContainerAcl._assert_plain_path(link, directory=True)


def test_stage_inputs_copies_only_verified_opaque_files_and_applies_read_acl(
    tmp_path: Path,
) -> None:
    source = tmp_path / "host-input.wav"
    source.write_bytes(b"approved input")
    payload = source.read_bytes()
    reference = StagedInputReference(
        input_id="input_01",
        sha256=hashlib.sha256(payload).hexdigest(),
        size_bytes=len(payload),
        media_kind="audio",
        display_name="voice.wav",
    )
    staging = object.__new__(WindowsAppContainerStaging)
    staging._closed = False
    staging.inputs = tmp_path / "inputs"
    staging.inputs.mkdir()
    staging.acl = _FakeAcl()

    copied = staging.stage_inputs(((reference, source),))

    assert copied == (staging.inputs / "input_01",)
    assert copied[0].read_bytes() == payload
    assert staging.acl.files == [copied[0]]


def test_stage_inputs_rejects_wrong_hash_and_removes_partial_file(tmp_path: Path) -> None:
    source = tmp_path / "host-input.bin"
    source.write_bytes(b"actual bytes")
    reference = StagedInputReference(
        input_id="input_02",
        sha256="0" * 64,
        size_bytes=len(source.read_bytes()),
        media_kind="audio",
        display_name="voice.bin",
    )
    staging = object.__new__(WindowsAppContainerStaging)
    staging._closed = False
    staging.inputs = tmp_path / "inputs"
    staging.inputs.mkdir()
    staging.acl = _FakeAcl()

    with pytest.raises(WindowsStagingError, match="SHA-256"):
        staging.stage_inputs(((reference, source),))

    assert not (staging.inputs / reference.input_id).exists()


def test_runtime_tree_copy_rejects_symlinked_directories(tmp_path: Path) -> None:
    source = tmp_path / "source"
    source.mkdir()
    (source / "safe.py").write_text("VALUE = 1", encoding="utf-8")
    linked = source / "linked"
    try:
        linked.symlink_to(source, target_is_directory=True)
    except OSError:
        pytest.skip("Creating a symlink is not permitted by this test runner")

    with pytest.raises(WindowsStagingError, match="reparse points"):
        WindowsAppContainerStaging._copy_tree_without_links(source, tmp_path / "destination")


def test_stage_python_runtime_copies_selected_plugin_without_importing_it(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    base_prefix = tmp_path / "python"
    (base_prefix / "Lib").mkdir(parents=True)
    (base_prefix / "DLLs").mkdir()
    (base_prefix / "python.exe").write_bytes(b"python executable placeholder")
    (base_prefix / "python312.dll").write_bytes(b"python runtime placeholder")
    (base_prefix / "DLLs" / "_ssl.pyd").write_bytes(b"stdlib extension")
    (base_prefix / "Lib" / "json.py").write_text("VALUE = 1", encoding="utf-8")

    site_packages = base_prefix / "Lib" / "site-packages"
    site_packages.mkdir()
    dist_info = site_packages / "demo_plugin-1.0.dist-info"
    dist_info.mkdir()
    (dist_info / "entry_points.txt").write_text(
        "[voxrigor.plugins]\n"
        "demo.voice = demo_voice.plugin:create_plugin\n"
        "other.plugin = other_plugin:create_plugin\n"
        "[console_scripts]\n"
        "demo-cli = demo_voice.cli:main\n",
        encoding="utf-8",
    )
    (site_packages / "host-editable.pth").write_text(
        str(tmp_path / "host-source"),
        encoding="utf-8",
    )

    plugin_source = tmp_path / "plugin-source"
    package = plugin_source / "demo_voice"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "plugin.py").write_text(
        "def create_plugin():\n    raise RuntimeError('must only run in worker')\n",
        encoding="utf-8",
    )

    core_file = tmp_path / "src" / "voxrigor" / "plugin_worker" / "windows_staging.py"
    core_file.parent.mkdir(parents=True)
    core_file.write_text("# staging source location", encoding="utf-8")

    entry_point = importlib.metadata.EntryPoint(
        name="demo.voice",
        value="demo_voice.plugin:create_plugin",
        group="voxrigor.plugins",
    )
    monkeypatch.setattr(
        importlib.metadata,
        "entry_points",
        lambda **_kwargs: (entry_point,),
    )
    monkeypatch.setattr(sys, "base_prefix", str(base_prefix))
    monkeypatch.setattr(sys, "path", [str(plugin_source)])
    monkeypatch.setattr("voxrigor.plugin_worker.windows_staging.site.getsitepackages", lambda: [str(site_packages)])
    monkeypatch.setattr(
        "voxrigor.plugin_worker.windows_staging.__file__",
        str(core_file),
    )

    runtime = tmp_path / "staged-runtime"
    runtime.mkdir()
    staging = object.__new__(WindowsAppContainerStaging)
    staging._closed = False
    staging.runtime = runtime
    staging.acl = _FakeAcl()

    executable = staging.stage_python_runtime("demo.voice")

    staged_packages = runtime / "Lib" / "site-packages"
    staged_entry_points = (
        staged_packages / "demo_plugin-1.0.dist-info" / "entry_points.txt"
    ).read_text(encoding="utf-8")
    assert executable == runtime / "python.exe"
    assert executable.read_bytes() == b"python executable placeholder"
    assert (runtime / "DLLs" / "_ssl.pyd").is_file()
    assert (staged_packages / "voxrigor" / "plugin_worker" / "windows_staging.py").is_file()
    assert (staged_packages / "demo_voice" / "plugin.py").is_file()
    assert "demo.voice = demo_voice.plugin:create_plugin" in staged_entry_points
    assert "other.plugin" not in staged_entry_points
    assert "demo-cli = demo_voice.cli:main" in staged_entry_points
    assert not (staged_packages / "host-editable.pth").exists()
    assert staging.acl.directories[-2:] == [
        (runtime, "read_execute", True),
        (staged_packages, "read_execute", True),
    ]


def test_staging_close_is_idempotent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    staging = object.__new__(WindowsAppContainerStaging)
    staging.root = tmp_path / "private-root"
    staging.root.mkdir()
    staging._closed = False

    staging.close()
    staging.close()

    assert not staging.root.exists()
    assert staging._closed is True
