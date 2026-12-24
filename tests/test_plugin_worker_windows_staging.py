from __future__ import annotations

import csv
import ctypes
import hashlib
import os
import shutil
import socket
import sys
import time
import uuid
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from voxrigor.plugin_worker import windows_staging
from voxrigor.plugin_worker.isolation import IsolationPolicy
from voxrigor.plugin_worker.protocol import StagedInputReference
from voxrigor.plugin_worker.windows_appcontainer import WindowsAppContainerProfile
from voxrigor.plugin_worker.windows_process import WindowsAppContainerProcess
from voxrigor.plugin_worker.windows_staging import (
    WindowsAppContainerAcl,
    WindowsAppContainerStaging,
    WindowsStagingError,
)


class _TokenOwnerInfo(ctypes.Structure):
    _fields_ = [("Owner", ctypes.c_void_p)]


def _native_sid_to_string(advapi32: Any, kernel32: Any, sid: int) -> str:
    sid_text = ctypes.c_void_p()
    if not advapi32.ConvertSidToStringSidW(ctypes.c_void_p(sid), ctypes.byref(sid_text)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.wstring_at(sid_text.value)
    finally:
        kernel32.LocalFree(sid_text)


def _native_file_owner_sid(path: Path) -> str:
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi32.GetNamedSecurityInfoW.argtypes = [
        ctypes.c_wchar_p,
        ctypes.c_int,
        ctypes.c_uint32,
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_void_p),
    ]
    advapi32.GetNamedSecurityInfoW.restype = ctypes.c_uint32
    advapi32.ConvertSidToStringSidW.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_void_p),
    ]
    advapi32.ConvertSidToStringSidW.restype = ctypes.c_int
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    owner_sid = ctypes.c_void_p()
    security_descriptor = ctypes.c_void_p()
    status = int(
        advapi32.GetNamedSecurityInfoW(
            str(path),
            1,
            0x00000001,
            ctypes.byref(owner_sid),
            None,
            None,
            None,
            ctypes.byref(security_descriptor),
        )
    )
    if status != 0:
        raise OSError(status, "GetNamedSecurityInfoW failed")
    try:
        return _native_sid_to_string(advapi32, kernel32, int(owner_sid.value or 0))
    finally:
        if security_descriptor.value:
            kernel32.LocalFree(security_descriptor)


class _SidAndAttributes(ctypes.Structure):
    _fields_ = [("Sid", ctypes.c_void_p), ("Attributes", ctypes.c_uint32)]


class _TokenGroupsInfo(ctypes.Structure):
    _fields_ = [("GroupCount", ctypes.c_uint32), ("Groups", _SidAndAttributes * 1)]


def _native_process_group_attributes(process_handle: int, package_sid: int) -> int | None:
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    advapi32.OpenProcessToken.argtypes = [
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.POINTER(ctypes.c_void_p),
    ]
    advapi32.OpenProcessToken.restype = ctypes.c_int
    advapi32.GetTokenInformation.argtypes = [
        ctypes.c_void_p,
        ctypes.c_int,
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.POINTER(ctypes.c_uint32),
    ]
    advapi32.GetTokenInformation.restype = ctypes.c_int
    advapi32.EqualSid.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    advapi32.EqualSid.restype = ctypes.c_int
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    kernel32.CloseHandle.restype = ctypes.c_int

    token = ctypes.c_void_p()
    if not advapi32.OpenProcessToken(ctypes.c_void_p(process_handle), 0x0008, ctypes.byref(token)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        required = ctypes.c_uint32()
        success = advapi32.GetTokenInformation(token, 2, None, 0, ctypes.byref(required))
        if (
            success
            or ctypes.get_last_error() != 122
            or required.value < ctypes.sizeof(_TokenGroupsInfo)
        ):
            raise ctypes.WinError(ctypes.get_last_error())
        buffer = ctypes.create_string_buffer(required.value)
        if not advapi32.GetTokenInformation(
            token,
            2,
            buffer,
            required.value,
            ctypes.byref(required),
        ):
            raise ctypes.WinError(ctypes.get_last_error())
        groups_info = ctypes.cast(buffer, ctypes.POINTER(_TokenGroupsInfo)).contents
        groups_type = _SidAndAttributes * groups_info.GroupCount
        groups = ctypes.cast(
            ctypes.addressof(buffer) + _TokenGroupsInfo.Groups.offset,
            ctypes.POINTER(groups_type),
        ).contents
        for group in groups:
            if group.Sid and advapi32.EqualSid(
                group.Sid,
                ctypes.c_void_p(package_sid),
            ):
                return int(group.Attributes)
        return None
    finally:
        if not kernel32.CloseHandle(token):
            raise ctypes.WinError(ctypes.get_last_error())


def _native_current_token_owner_sid() -> str:
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi32.OpenProcessToken.argtypes = [
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.POINTER(ctypes.c_void_p),
    ]
    advapi32.OpenProcessToken.restype = ctypes.c_int
    advapi32.GetTokenInformation.argtypes = [
        ctypes.c_void_p,
        ctypes.c_int,
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.POINTER(ctypes.c_uint32),
    ]
    advapi32.GetTokenInformation.restype = ctypes.c_int
    advapi32.ConvertSidToStringSidW.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_void_p),
    ]
    advapi32.ConvertSidToStringSidW.restype = ctypes.c_int
    kernel32.GetCurrentProcess.restype = ctypes.c_void_p
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    kernel32.CloseHandle.restype = ctypes.c_int
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p

    token = ctypes.c_void_p()
    if not advapi32.OpenProcessToken(kernel32.GetCurrentProcess(), 0x0008, ctypes.byref(token)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        required = ctypes.c_uint32()
        success = advapi32.GetTokenInformation(token, 4, None, 0, ctypes.byref(required))
        if success or ctypes.get_last_error() != 122 or required.value == 0:
            raise ctypes.WinError(ctypes.get_last_error())
        buffer = ctypes.create_string_buffer(required.value)
        if not advapi32.GetTokenInformation(
            token,
            4,
            buffer,
            required.value,
            ctypes.byref(required),
        ):
            raise ctypes.WinError(ctypes.get_last_error())
        owner = ctypes.cast(buffer, ctypes.POINTER(_TokenOwnerInfo)).contents.Owner
        if not owner:
            raise RuntimeError("The host token did not return a default owner SID")
        return _native_sid_to_string(advapi32, kernel32, int(owner))
    finally:
        if not kernel32.CloseHandle(token):
            raise ctypes.WinError(ctypes.get_last_error())


def _write_test_distribution(
    site_packages: Path,
    name: str,
    version: str,
    *,
    files: dict[str, str] | None = None,
    requirements: tuple[str, ...] = (),
    entry_points: str | None = None,
    direct_url: str | None = None,
    extras: tuple[str, ...] = (),
) -> Path:
    normalized_name = name.replace("-", "_").replace(".", "_")
    dist_info = site_packages / f"{normalized_name}-{version}.dist-info"
    dist_info.mkdir(parents=True)
    metadata_lines = [
        "Metadata-Version: 2.1",
        f"Name: {name}",
        f"Version: {version}",
        *(f"Provides-Extra: {extra}" for extra in extras),
        *(f"Requires-Dist: {requirement}" for requirement in requirements),
        "",
    ]
    metadata_path = dist_info / "METADATA"
    metadata_path.write_text("\n".join(metadata_lines), encoding="utf-8")
    recorded_paths = [metadata_path.relative_to(site_packages).as_posix()]

    for relative_path, contents in (files or {}).items():
        destination = site_packages / relative_path
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(contents, encoding="utf-8")
        recorded_paths.append(destination.relative_to(site_packages).as_posix())

    if entry_points is not None:
        entry_points_path = dist_info / "entry_points.txt"
        entry_points_path.write_text(entry_points, encoding="utf-8")
        recorded_paths.append(entry_points_path.relative_to(site_packages).as_posix())

    if direct_url is not None:
        direct_url_path = dist_info / "direct_url.json"
        direct_url_path.write_text(direct_url, encoding="utf-8")
        recorded_paths.append(direct_url_path.relative_to(site_packages).as_posix())

    record_path = dist_info / "RECORD"
    record_relative = record_path.relative_to(site_packages).as_posix()
    with record_path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        for recorded_path in sorted(recorded_paths):
            writer.writerow((recorded_path, "", ""))
        writer.writerow((record_relative, "", ""))
    return dist_info


def _write_core_test_distributions(site_packages: Path) -> None:
    _write_test_distribution(
        site_packages,
        "voxrigor",
        "0.2.0",
        requirements=(
            "pydantic>=2.7,<3",
            "typer>=0.12,<1",
            "packaging>=23,<27",
        ),
    )
    _write_test_distribution(
        site_packages,
        "pydantic",
        "2.10.0",
        requirements=("pydantic-core>=2.27,<3",),
    )
    _write_test_distribution(site_packages, "pydantic-core", "2.27.0")
    _write_test_distribution(
        site_packages,
        "typer",
        "0.13.1",
        requirements=("click>=7.1.1,<9",),
    )
    _write_test_distribution(site_packages, "click", "8.1.7")
    _write_test_distribution(site_packages, "packaging", "24.2")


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


def test_runtime_tree_copy_rejects_conflicting_distribution_files(tmp_path: Path) -> None:
    source = tmp_path / "source"
    destination = tmp_path / "destination"
    source.mkdir()
    destination.mkdir()
    (source / "shared.py").write_text("VALUE = 'source'", encoding="utf-8")
    (destination / "shared.py").write_text("VALUE = 'destination'", encoding="utf-8")

    with pytest.raises(WindowsStagingError, match="conflicting files"):
        WindowsAppContainerStaging._copy_tree_without_links(source, destination)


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


def test_stage_inputs_removes_copy_when_acl_application_fails(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    source = tmp_path / "host-input.bin"
    source.write_bytes(b"approved bytes")
    payload = source.read_bytes()
    reference = StagedInputReference(
        input_id="input_acl_failure",
        sha256=hashlib.sha256(payload).hexdigest(),
        size_bytes=len(payload),
        media_kind="audio",
        display_name="voice.bin",
    )
    staging = object.__new__(WindowsAppContainerStaging)
    staging._closed = False
    staging.inputs = tmp_path / "inputs"
    staging.inputs.mkdir()
    staging.acl = _FakeAcl()

    def fail_acl(_path: Path) -> None:
        raise WindowsStagingError("simulated ACL application failure")

    monkeypatch.setattr(staging.acl, "apply_file_read_execute", fail_acl)
    with pytest.raises(WindowsStagingError, match="ACL application failure"):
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


def test_stage_python_runtime_copies_only_selected_plugin_dependency_closure(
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
    _write_core_test_distributions(site_packages)
    _write_test_distribution(
        site_packages,
        "demo-plugin",
        "1.0.0",
        requirements=(
            "helper-lib>=2.0",
            'optional-lib>=1.0; extra == "analysis"',
            'gpu-lib>=1.0; extra == "gpu"',
        ),
        extras=("analysis", "gpu"),
        entry_points=(
            "[voxrigor.plugins]\n"
            "demo.voice = demo_voice.plugin:create_plugin [analysis]\n"
            "other.plugin = other_plugin:create_plugin\n"
            "[console_scripts]\n"
            "demo-cli = demo_voice.cli:main\n"
        ),
        files={
            "demo_voice/__init__.py": "",
            "demo_voice/plugin.py": "def create_plugin():\n    raise RuntimeError('must only run in worker')\n",
            "host-editable.pth": str(tmp_path / "host-source"),
            "__editable___demo_plugin_finder.py": "HOST_SOURCE = 'host-path'",
        },
        direct_url='{"url": "file:///host/source"}',
    )
    _write_test_distribution(
        site_packages,
        "helper-lib",
        "2.1.0",
        requirements=("leaf-lib>=1.0",),
        files={"helper_lib/__init__.py": "VALUE = 'helper'"},
    )
    _write_test_distribution(
        site_packages,
        "leaf-lib",
        "1.2.0",
        files={"leaf_lib/__init__.py": "VALUE = 'leaf'"},
    )
    _write_test_distribution(
        site_packages,
        "optional-lib",
        "1.0.1",
        files={"optional_lib/__init__.py": "VALUE = 'optional'"},
    )
    _write_test_distribution(
        site_packages,
        "gpu-lib",
        "1.2.3",
        files={"gpu_lib/__init__.py": "VALUE = 'not selected'"},
    )
    _write_test_distribution(
        site_packages,
        "unused-plugin",
        "9.0.0",
        entry_points="[voxrigor.plugins]\nunrelated.plugin = unrelated.plugin:create_plugin\n",
        files={"unrelated/__init__.py": ""},
    )

    core_file = tmp_path / "src" / "voxrigor" / "plugin_worker" / "windows_staging.py"
    core_file.parent.mkdir(parents=True)
    (core_file.parents[1] / "__init__.py").write_text("__version__ = '0.2.0'\n", encoding="utf-8")
    (core_file.parent / "__init__.py").write_text("", encoding="utf-8")
    (core_file.parent / "worker_main.py").write_text("# worker entry point", encoding="utf-8")
    core_file.write_text("# staging source location", encoding="utf-8")

    monkeypatch.setattr(sys, "base_prefix", str(base_prefix))
    monkeypatch.setattr(sys, "path", [str(site_packages)])
    windows_root = tmp_path / "Windows"
    windows_root.mkdir()
    monkeypatch.setenv("SYSTEMROOT", str(windows_root))
    monkeypatch.setattr(
        "voxrigor.plugin_worker.windows_staging.site.getsitepackages",
        lambda: [str(site_packages)],
    )
    monkeypatch.setattr(
        "voxrigor.plugin_worker.windows_staging.__file__",
        str(core_file),
    )

    runtime = tmp_path / "staged-runtime"
    runtime.mkdir()
    staging = object.__new__(WindowsAppContainerStaging)
    staging._closed = False
    staging.root = tmp_path / "staging-root"
    staging.root.mkdir()
    staging.runtime = runtime
    staging.inputs = staging.root / "inputs"
    staging.output = staging.root / "output"
    staging.inputs.mkdir()
    staging.output.mkdir()
    staging.acl = _FakeAcl()

    executable = staging.stage_python_runtime("demo.voice")

    staged_packages = runtime / "Lib" / "site-packages"
    plugin_dist_info = staged_packages / "demo_plugin-1.0.0.dist-info"
    staged_entry_points = (plugin_dist_info / "entry_points.txt").read_text(encoding="utf-8")
    assert executable == runtime / "python.exe"
    assert executable.read_bytes() == b"python executable placeholder"
    assert (runtime / "DLLs" / "_ssl.pyd").is_file()
    assert (staged_packages / "voxrigor" / "plugin_worker" / "windows_staging.py").is_file()
    assert (staged_packages / "demo_voice" / "plugin.py").is_file()
    assert (staged_packages / "helper_lib" / "__init__.py").is_file()
    assert (staged_packages / "leaf_lib" / "__init__.py").is_file()
    assert (staged_packages / "optional_lib" / "__init__.py").is_file()
    assert (staged_packages / "pydantic-2.10.0.dist-info" / "METADATA").is_file()
    assert (staged_packages / "pydantic_core-2.27.0.dist-info" / "METADATA").is_file()
    assert (staged_packages / "typer-0.13.1.dist-info" / "METADATA").is_file()
    assert (staged_packages / "click-8.1.7.dist-info" / "METADATA").is_file()
    assert (staged_packages / "packaging-24.2.dist-info" / "METADATA").is_file()
    assert (staged_packages / "gpu_lib").exists() is False
    assert (staged_packages / "gpu_lib-1.2.3.dist-info").exists() is False
    assert (staged_packages / "unused_plugin-9.0.0.dist-info").exists() is False
    assert "demo.voice = demo_voice.plugin:create_plugin [analysis]" in staged_entry_points
    assert "other.plugin" not in staged_entry_points
    assert "unrelated.plugin" not in staged_entry_points
    assert "demo-cli = demo_voice.cli:main" in staged_entry_points
    assert not (staged_packages / "host-editable.pth").exists()
    assert not (staged_packages / "__editable___demo_plugin_finder.py").exists()
    assert not (plugin_dist_info / "direct_url.json").exists()

    with (plugin_dist_info / "RECORD").open("r", encoding="utf-8", newline="") as stream:
        record_rows = list(csv.reader(stream))
    record_paths = {row[0] for row in record_rows}
    assert "demo_voice/plugin.py" in record_paths
    assert "host-editable.pth" not in record_paths
    assert "demo_plugin-1.0.0.dist-info/direct_url.json" not in record_paths
    assert staging.acl.directories[-2:] == [
        (runtime, "read_execute", True),
        (staged_packages, "read_execute", True),
    ]
    worker_environment = staging.layout.worker_environment()
    assert worker_environment["PYTHONHOME"] == str(runtime)
    assert worker_environment["PYTHONNOUSERSITE"] == "1"
    assert worker_environment["VOXRIGOR_WORKER_INPUTS_DIR"] == str(staging.inputs)
    assert worker_environment["VOXRIGOR_WORKER_OUTPUT_DIR"] == str(staging.output)
    assert worker_environment["SystemRoot"] == str(windows_root)


@pytest.mark.parametrize(
    ("requirement", "installed_version", "expected_error"),
    [
        ("missing-lib>=1.0", None, "found 0"),
        ("direct-lib @ https://example.invalid/direct-lib.whl", None, "Direct-URL dependency"),
        ("helper-lib>=2.0", "1.5.0", "does not satisfy"),
    ],
)
def test_distribution_closure_rejects_unavailable_or_untrusted_dependencies(
    tmp_path: Path,
    requirement: str,
    installed_version: str | None,
    expected_error: str,
) -> None:
    site_packages = tmp_path / "site-packages"
    site_packages.mkdir()
    _write_test_distribution(site_packages, "voxrigor", "0.2.0")
    _write_test_distribution(
        site_packages,
        "demo-plugin",
        "1.0.0",
        requirements=(requirement,),
        entry_points="[voxrigor.plugins]\ndemo.voice = demo_voice.plugin:create_plugin\n",
        files={"demo_voice/plugin.py": "def create_plugin(): pass\n"},
    )
    if installed_version is not None:
        _write_test_distribution(site_packages, "helper-lib", installed_version)

    with pytest.raises(WindowsStagingError, match=expected_error):
        WindowsAppContainerStaging._resolve_distribution_closure(
            "demo.voice",
            (site_packages,),
        )


def test_distribution_closure_rejects_ambiguous_installed_versions(
    tmp_path: Path,
) -> None:
    site_packages = tmp_path / "site-packages"
    site_packages.mkdir()
    _write_test_distribution(site_packages, "voxrigor", "0.2.0")
    _write_test_distribution(
        site_packages,
        "demo-plugin",
        "1.0.0",
        requirements=("helper-lib>=1.0",),
        entry_points="[voxrigor.plugins]\ndemo.voice = demo_voice.plugin:create_plugin\n",
        files={"demo_voice/plugin.py": "def create_plugin(): pass\n"},
    )
    _write_test_distribution(site_packages, "helper-lib", "1.0.0")
    _write_test_distribution(site_packages, "helper-lib", "2.0.0")

    with pytest.raises(WindowsStagingError, match="found 2"):
        WindowsAppContainerStaging._resolve_distribution_closure(
            "demo.voice",
            (site_packages,),
        )


def test_distribution_metadata_errors_fail_closed(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    with pytest.raises(WindowsStagingError, match="no valid Name"):
        WindowsAppContainerStaging._distribution_name(SimpleNamespace(metadata={}))

    def fail_discovery(**_kwargs: object) -> None:
        raise OSError("metadata directory is unavailable")

    monkeypatch.setattr(
        windows_staging.importlib.metadata,
        "distributions",
        fail_discovery,
    )
    with pytest.raises(WindowsStagingError, match="Could not enumerate"):
        WindowsAppContainerStaging._installed_distribution_index((tmp_path,))


def test_distribution_closure_rejects_invalid_requirement_and_version(
    tmp_path: Path,
) -> None:
    for name, version, requirements, expected in (
        ("invalid-requirement-plugin", "1.0.0", ("not a valid requirement !!!",), "invalid Requires-Dist"),
        ("invalid-version-plugin", "not-a-version", (), "invalid installed version"),
    ):
        site_packages = tmp_path / name
        site_packages.mkdir()
        _write_test_distribution(site_packages, "voxrigor", "0.2.0")
        _write_test_distribution(site_packages, name, version, requirements=requirements)
        with pytest.raises(WindowsStagingError, match=expected):
            WindowsAppContainerStaging._resolve_distribution_closure(
                "demo.voice",
                (site_packages,),
            )


def test_copy_distribution_files_rejects_missing_manifests_unsafe_paths_and_missing_files(
    tmp_path: Path,
) -> None:
    site_packages = tmp_path / "site-packages"
    destination = tmp_path / "staged"
    site_packages.mkdir()
    destination.mkdir()

    no_manifest = SimpleNamespace(metadata={"Name": "empty-dist"}, files=None)
    with pytest.raises(WindowsStagingError, match="no installed file manifest"):
        WindowsAppContainerStaging._copy_distribution_files(
            no_manifest,
            destination,
            (site_packages,),
        )

    unsafe = SimpleNamespace(
        metadata={"Name": "unsafe-dist"},
        files=(Path("../escape.py"),),
        locate_file=lambda item: site_packages / item,
    )
    with pytest.raises(WindowsStagingError, match="unsafe installed file path"):
        WindowsAppContainerStaging._copy_distribution_files(
            unsafe,
            destination,
            (site_packages,),
        )

    missing = SimpleNamespace(
        metadata={"Name": "missing-dist"},
        files=(Path("missing.py"),),
        locate_file=lambda item: site_packages / item,
    )
    with pytest.raises(WindowsStagingError, match="file listed by distribution"):
        WindowsAppContainerStaging._copy_distribution_files(
            missing,
            destination,
            (site_packages,),
        )


def test_copy_distribution_files_rejects_links_and_only_skips_approved_external_core_files(
    tmp_path: Path,
) -> None:
    site_packages = tmp_path / "site-packages"
    destination = tmp_path / "staged"
    external_root = tmp_path / "editable-source"
    site_packages.mkdir()
    destination.mkdir()
    external_root.mkdir()
    external_file = external_root / "external.py"
    external_file.write_text("VALUE = 1", encoding="utf-8")

    outside = SimpleNamespace(
        metadata={"Name": "voxrigor"},
        files=(Path("voxrigor/external.py"),),
        locate_file=lambda _item: external_file,
    )
    copied = WindowsAppContainerStaging._copy_distribution_files(
        outside,
        destination,
        (site_packages,),
        allow_external_files=True,
    )
    assert copied == 0
    with pytest.raises(WindowsStagingError, match="outside managed site-packages"):
        WindowsAppContainerStaging._copy_distribution_files(
            outside,
            destination,
            (site_packages,),
        )

    target = site_packages / "package.py"
    target.write_text("VALUE = 1", encoding="utf-8")
    link = site_packages / "linked.py"
    try:
        link.symlink_to(target)
    except OSError:
        pytest.skip("Creating a symlink is not permitted by this test runner")
    linked = SimpleNamespace(
        metadata={"Name": "linked-dist"},
        files=(Path("linked.py"),),
        locate_file=lambda item: site_packages / item,
    )
    with pytest.raises(WindowsStagingError, match="non-regular or reparse-point"):
        WindowsAppContainerStaging._copy_distribution_files(
            linked,
            destination,
            (site_packages,),
        )


def test_copy_distribution_files_rejects_duplicate_destination_paths(tmp_path: Path) -> None:
    site_packages = tmp_path / "site-packages"
    destination = tmp_path / "staged"
    site_packages.mkdir()
    destination.mkdir()
    (site_packages / "shared.py").write_text("VALUE = 1", encoding="utf-8")
    (destination / "shared.py").write_text("VALUE = 2", encoding="utf-8")
    distribution = SimpleNamespace(
        metadata={"Name": "conflicting-dist"},
        files=(Path("shared.py"),),
        locate_file=lambda item: site_packages / item,
    )

    with pytest.raises(WindowsStagingError, match="Could not copy a runtime/input file"):
        WindowsAppContainerStaging._copy_distribution_files(
            distribution,
            destination,
            (site_packages,),
        )


def test_rewrite_distribution_record_rejects_missing_and_unsafe_records(
    tmp_path: Path,
) -> None:
    destination = tmp_path / "staged"
    site_packages = tmp_path / "site-packages"
    destination.mkdir()
    site_packages.mkdir()

    missing = SimpleNamespace(metadata={"Name": "missing-record"}, files=())
    with pytest.raises(WindowsStagingError, match="no staged RECORD"):
        WindowsAppContainerStaging._rewrite_distribution_record(
            missing,
            destination,
            (site_packages,),
        )

    relative_record = Path("unsafe_dist-1.0.dist-info") / "RECORD"
    source_record = site_packages / relative_record
    source_record.parent.mkdir()
    source_record.write_text("../escape.py,,\\n", encoding="utf-8")
    staged_record = destination / relative_record
    staged_record.parent.mkdir()
    staged_record.write_bytes(source_record.read_bytes())
    unsafe = SimpleNamespace(
        metadata={"Name": "unsafe-dist"},
        files=(relative_record,),
        locate_file=lambda _item: source_record,
    )
    with pytest.raises(WindowsStagingError, match="unsafe path in RECORD"):
        WindowsAppContainerStaging._rewrite_distribution_record(
            unsafe,
            destination,
            (site_packages,),
        )


def test_staged_module_detection_rejects_invalid_and_missing_modules(tmp_path: Path) -> None:
    assert not WindowsAppContainerStaging._module_is_staged("bad-name.module", tmp_path)
    assert not WindowsAppContainerStaging._module_is_staged("missing.module", tmp_path)
    package = tmp_path / "namespace" / "package"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("", encoding="utf-8")
    assert WindowsAppContainerStaging._module_is_staged("namespace.package", tmp_path)


def test_copy_tree_accepts_identical_distribution_files(tmp_path: Path) -> None:
    source = tmp_path / "source"
    destination = tmp_path / "destination"
    source.mkdir()
    destination.mkdir()
    (source / "shared.py").write_text("VALUE = 1", encoding="utf-8")
    (destination / "shared.py").write_text("VALUE = 1", encoding="utf-8")

    WindowsAppContainerStaging._copy_tree_without_links(source, destination)

    assert (destination / "shared.py").read_text(encoding="utf-8") == "VALUE = 1"


def test_stage_python_runtime_rejects_missing_interpreter_and_site_packages(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    base_prefix = tmp_path / "python"
    (base_prefix / "Lib").mkdir(parents=True)
    (base_prefix / "DLLs").mkdir()
    staging = object.__new__(WindowsAppContainerStaging)
    staging._closed = False
    staging.runtime = tmp_path / "runtime"
    staging.runtime.mkdir()
    monkeypatch.setattr(sys, "base_prefix", str(base_prefix))
    monkeypatch.setattr(
        "voxrigor.plugin_worker.windows_staging.site.getsitepackages",
        lambda: [str(base_prefix / "Lib" / "site-packages")],
    )
    with pytest.raises(WindowsStagingError, match="no python.exe"):
        staging.stage_python_runtime("demo.voice")

    (base_prefix / "python.exe").write_bytes(b"python")
    with pytest.raises(WindowsStagingError, match="No managed Python site-packages"):
        staging.stage_python_runtime("demo.voice")


def test_staging_close_is_idempotent(tmp_path: Path) -> None:
    staging = object.__new__(WindowsAppContainerStaging)
    staging.root = tmp_path / "private-root"
    staging.root.mkdir()
    staging._closed = False

    staging.close()
    staging.close()

    assert not staging.root.exists()
    assert staging._closed is True


@pytest.mark.skipif(os.name != "nt", reason="Native AppContainer ACL probe requires Windows")
def test_native_appcontainer_acl_allows_only_staged_inputs_and_output(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    metadata_root = tmp_path / "site-packages"
    metadata_root.mkdir()
    _write_core_test_distributions(metadata_root)
    _write_test_distribution(
        metadata_root,
        "demo-voice-plugin",
        "1.0.0",
        entry_points="[voxrigor.plugins]\ndemo.voice = demo_voice.plugin:create_plugin\n",
        files={
            "demo_voice/__init__.py": "",
            "demo_voice/plugin.py": "PLUGIN_RUNTIME_MARKER = 'acl-probe'\n",
        },
    )
    monkeypatch.setattr(sys, "path", [str(metadata_root)])
    monkeypatch.setattr(
        "voxrigor.plugin_worker.windows_staging.site.getsitepackages",
        lambda: [str(metadata_root)],
    )

    system_root = os.environ["SYSTEMROOT"]
    system32 = Path(system_root) / "System32"
    environment: dict[str, str]
    profile = WindowsAppContainerProfile(f"VoxRigor-ACL-{uuid.uuid4().hex[:12]}")
    staging: WindowsAppContainerStaging | None = None
    try:
        staging = WindowsAppContainerStaging(profile)
        python_executable = staging.stage_python_runtime("demo.voice")
        environment = staging.layout.worker_environment()

        runtime_marker = staging.runtime / "runtime-marker.txt"
        runtime_marker.write_text("runtime-readable", encoding="utf-8")
        host_input = tmp_path / "host-input.txt"
        host_input.write_text("input-readable", encoding="utf-8")
        input_bytes = host_input.read_bytes()
        input_reference = StagedInputReference(
            input_id="input_native",
            sha256=hashlib.sha256(input_bytes).hexdigest(),
            size_bytes=len(input_bytes),
            media_kind="text",
            display_name="input.txt",
        )
        staged_input = staging.stage_inputs(((input_reference, host_input),))[0]
        host_only_sentinel = staging.root / "host-only-secret.txt"
        host_only_sentinel.write_text("host-secret-value", encoding="utf-8")
        output_file = staging.output / "approved-output.txt"

        probe_code = (
            "from pathlib import Path\n"
            f"runtime = Path({str(runtime_marker)!r})\n"
            f"input_file = Path({str(staged_input)!r})\n"
            f"output_file = Path({str(output_file)!r})\n"
            f"host_only = Path({str(host_only_sentinel)!r})\n"
            "print(runtime.read_text(encoding='utf-8'))\n"
            "print(input_file.read_text(encoding='utf-8'))\n"
            "output_file.write_text('output-approved', encoding='utf-8')\n"
            "print('output-write-ok')\n"
            "for path, label in ((runtime, 'runtime'), (input_file, 'input')):\n"
            "    try:\n"
            "        path.write_text('modified', encoding='utf-8')\n"
            "    except PermissionError:\n"
            "        print(label + '-write-denied')\n"
            "    else:\n"
            "        print(label + '-write-allowed')\n"
            "try:\n"
            "    secret = host_only.read_text(encoding='utf-8')\n"
            "except PermissionError:\n"
            "    print('host-read-denied')\n"
            "else:\n"
            "    print('host-read-allowed:' + secret)\n"
        )
        with WindowsAppContainerProcess(
            profile,
            (str(python_executable), "-c", probe_code),
            cwd=str(staging.runtime),
            environment=environment,
            policy=IsolationPolicy(
                wall_time_seconds=30,
                cpu_time_seconds=20,
                memory_bytes=536_870_912,
                process_count=4,
            ),
        ) as process:
            exit_code = process.wait(timeout_seconds=20)
            assert process.stdout is not None
            assert process.stderr is not None
            stdout = process.stdout.read().decode("utf-8", errors="replace")
            stderr = process.stderr.read().decode("utf-8", errors="replace")
            assert process._process_handle is not None
            package_group_attributes = _native_process_group_attributes(
                process._process_handle,
                profile.sid,
            )

        assert exit_code == 0, f"ACL probe exited {exit_code}; stdout={stdout!r}; stderr={stderr!r}"
        assert "runtime-readable" in stdout, stdout
        assert "input-readable" in stdout, stdout
        assert "output-write-ok" in stdout, stdout
        assert "runtime-write-denied" in stdout, stdout
        assert "input-write-denied" in stdout, stdout
        assert "host-read-denied" in stdout, stdout
        assert "host-secret-value" not in stdout
        assert output_file.read_text(encoding="utf-8").strip() == "output-approved"
        assert runtime_marker.read_text(encoding="utf-8") == "runtime-readable"
        assert staged_input.read_text(encoding="utf-8") == "input-readable"
        assert package_group_attributes is None or not (package_group_attributes & 0x00000008), (
            "The AppContainer package SID is owner-eligible in TokenGroups; "
            "evaluate a restricted token-owner quota design before rejecting NTFS quotas"
        )

        file_owner_sid = _native_file_owner_sid(output_file)
        host_owner_sid = _native_current_token_owner_sid()
        package_sid = WindowsAppContainerAcl(profile).appcontainer_sid_string()
        assert file_owner_sid == host_owner_sid, (
            "AppContainer-created files are not charged to the host token owner: "
            f"file_owner={file_owner_sid}, host_owner={host_owner_sid}, package={package_sid}"
        )
        assert file_owner_sid != package_sid, (
            "AppContainer-created files are charged to the package SID; "
            "revisit per-package NTFS quota feasibility"
        )

        import winreg

        registry_path = f"Software\\VoxRigor-ACL-{uuid.uuid4().hex[:12]}"
        registry_key = winreg.CreateKey(winreg.HKEY_CURRENT_USER, registry_path)
        try:
            winreg.SetValueEx(registry_key, "Secret", 0, winreg.REG_SZ, "registry-secret")
            reg_executable = system32 / "reg.exe"
            with WindowsAppContainerProcess(
                profile,
                (
                    str(reg_executable),
                    "query",
                    f"HKCU\\{registry_path}",
                    "/v",
                    "Secret",
                ),
                cwd=str(system32),
                environment=environment,
                policy=IsolationPolicy(
                    wall_time_seconds=20,
                    cpu_time_seconds=15,
                    memory_bytes=268_435_456,
                    process_count=2,
                ),
            ) as registry_process:
                registry_exit = registry_process.wait(timeout_seconds=15)
                assert registry_process.stdout is not None
                assert registry_process.stderr is not None
                registry_stdout = registry_process.stdout.read().decode("utf-8", errors="replace")
                registry_stderr = registry_process.stderr.read().decode("utf-8", errors="replace")
            assert registry_exit != 0, registry_stdout
            assert "registry-secret" not in registry_stdout
            assert "Access is denied" in registry_stderr or registry_stdout
        finally:
            registry_key.Close()
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, registry_path)
    finally:
        if staging is not None:
            staging.close()
        profile.close()
        profile.delete_profile()


@pytest.mark.skipif(os.name != "nt", reason="Native staged Python launch requires Windows")
def test_native_appcontainer_runs_copied_python_runtime_and_plugin_source(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    metadata_root = tmp_path / "site-packages"
    metadata_root.mkdir()
    _write_core_test_distributions(metadata_root)
    _write_test_distribution(
        metadata_root,
        "demo-voice-plugin",
        "1.0.0",
        entry_points="[voxrigor.plugins]\ndemo.voice = demo_voice.plugin:create_plugin\n",
        files={
            "demo_voice/__init__.py": "",
            "demo_voice/plugin.py": "PLUGIN_RUNTIME_MARKER = 'plugin-runtime-ok'\n",
        },
    )

    monkeypatch.setattr(sys, "path", [str(metadata_root)])
    monkeypatch.setattr(
        "voxrigor.plugin_worker.windows_staging.site.getsitepackages",
        lambda: [str(metadata_root)],
    )

    profile = WindowsAppContainerProfile(f"VoxRigor-Runtime-{uuid.uuid4().hex[:12]}")
    staging: WindowsAppContainerStaging | None = None
    process: WindowsAppContainerProcess | None = None
    listener: socket.socket | None = None
    try:
        staging = WindowsAppContainerStaging(profile)
        python_executable = staging.stage_python_runtime("demo.voice")
        environment = staging.layout.worker_environment()
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        port = listener.getsockname()[1]
        network_probe = (
            "import socket\n"
            "try:\n"
            f"    socket.create_connection(('127.0.0.1', {port}), timeout=1).close()\n"
            "except OSError:\n"
            "    print('network-denied')\n"
            "else:\n"
            "    print('network-allowed')\n"
        )
        command = (
            str(python_executable),
            "-c",
            "import voxrigor; "
            "from demo_voice.plugin import PLUGIN_RUNTIME_MARKER; "
            "print(PLUGIN_RUNTIME_MARKER); " + network_probe,
        )
        with WindowsAppContainerProcess(
            profile,
            command,
            cwd=str(staging.runtime),
            environment=environment,
            policy=IsolationPolicy(
                wall_time_seconds=30,
                cpu_time_seconds=20,
                memory_bytes=536_870_912,
                process_count=4,
            ),
        ) as process:
            exit_code = process.wait(timeout_seconds=20)
            assert process.stdout is not None
            assert process.stderr is not None
            stdout = process.stdout.read().decode("utf-8", errors="replace")
            stderr = process.stderr.read().decode("utf-8", errors="replace")
        assert exit_code == 0, (
            f"staged Python exited {exit_code}; stdout={stdout!r}; stderr={stderr!r}"
        )
        assert "plugin-runtime-ok" in stdout, stderr
        assert "network-denied" in stdout, stdout

        child_marker = staging.output / "child-survived.txt"
        child_code = (
            "import pathlib,time; "
            "time.sleep(3); "
            f"pathlib.Path({str(child_marker)!r}).write_text('child-survived')"
        )
        parent_code = (
            "import subprocess,sys; "
            "subprocess.Popen([sys.executable, '-c', "
            f"{child_code!r}], stdout=subprocess.PIPE, stderr=subprocess.PIPE, close_fds=True); "
            "print('parent-exited')"
        )
        with WindowsAppContainerProcess(
            profile,
            (str(python_executable), "-c", parent_code),
            cwd=str(staging.runtime),
            environment=environment,
            policy=IsolationPolicy(
                wall_time_seconds=30,
                cpu_time_seconds=20,
                memory_bytes=536_870_912,
                process_count=4,
            ),
        ) as child_process:
            child_exit_code = child_process.wait(timeout_seconds=20)
            assert child_process.stdout is not None
            assert child_process.stderr is not None
            child_stdout = child_process.stdout.read().decode("utf-8", errors="replace")
            child_stderr = child_process.stderr.read().decode("utf-8", errors="replace")
        assert child_exit_code == 0, (
            f"child AppContainer process exited {child_exit_code}; "
            f"stdout={child_stdout!r}; stderr={child_stderr!r}"
        )
        assert "parent-exited" in child_stdout
        time.sleep(3.5)
        assert not child_marker.exists()
    finally:
        if process is not None:
            process.close()
        if listener is not None:
            listener.close()
        try:
            if staging is not None:
                staging.close()
        finally:
            profile.close()
            profile.delete_profile()


class _FakeWin32Function:
    def __init__(self, callback: Callable[..., int]) -> None:
        self.argtypes: object = None
        self.restype: object = None
        self.callback = callback

    def __call__(self, *args: Any) -> int:
        return self.callback(*args)


def _fake_acl() -> WindowsAppContainerAcl:
    acl = object.__new__(WindowsAppContainerAcl)
    acl._profile = SimpleNamespace(sid=123)
    return acl


def test_acl_configures_win32_function_signatures() -> None:
    names = (
        "ConvertSidToStringSidW",
        "ConvertStringSecurityDescriptorToSecurityDescriptorW",
        "SetFileSecurityW",
    )
    functions = {name: _FakeWin32Function(lambda *_args: 1) for name in names}
    acl = _fake_acl()
    acl._advapi32 = SimpleNamespace(**functions)
    acl._kernel32 = SimpleNamespace(LocalFree=_FakeWin32Function(lambda *_args: 0))

    acl._configure_apis()

    for function in (*functions.values(), acl._kernel32.LocalFree):
        assert function.argtypes is not None
        assert function.restype is not None


def test_acl_appcontainer_sid_string_success_and_win32_failures(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    acl = _fake_acl()
    acl._kernel32 = SimpleNamespace(LocalFree=_FakeWin32Function(lambda *_args: 0))

    def set_sid(_sid: object, output: Any) -> int:
        output._obj.value = 12345
        return 1

    acl._advapi32 = SimpleNamespace(ConvertSidToStringSidW=_FakeWin32Function(set_sid))
    monkeypatch.setattr(ctypes, "wstring_at", lambda _pointer: "S-1-15-2-123")

    assert acl.appcontainer_sid_string() == "S-1-15-2-123"

    acl._advapi32 = SimpleNamespace(ConvertSidToStringSidW=_FakeWin32Function(lambda *_args: 0))
    monkeypatch.setattr(ctypes, "get_last_error", lambda: 5, raising=False)
    with pytest.raises(WindowsStagingError, match="Win32 error 5"):
        acl.appcontainer_sid_string()

    acl._advapi32 = SimpleNamespace(ConvertSidToStringSidW=_FakeWin32Function(lambda *_args: 1))
    with pytest.raises(WindowsStagingError, match="null SID string"):
        acl.appcontainer_sid_string()


def test_acl_sddl_writer_sets_descriptor_and_frees_native_memory(
    tmp_path: Path,
) -> None:
    acl = _fake_acl()
    calls: list[tuple[str, int, object]] = []

    def convert(_sddl: str, revision: int, descriptor: Any, size: Any) -> int:
        assert revision == 1
        descriptor._obj.value = 789
        size._obj.value = 128
        return 1

    def set_security(path: str, information: int, descriptor: object) -> int:
        calls.append((path, information, descriptor))
        return 1

    freed: list[object] = []
    acl._advapi32 = SimpleNamespace(
        ConvertStringSecurityDescriptorToSecurityDescriptorW=_FakeWin32Function(convert),
        SetFileSecurityW=_FakeWin32Function(set_security),
    )
    acl._kernel32 = SimpleNamespace(
        LocalFree=_FakeWin32Function(lambda pointer: freed.append(pointer) or 0)
    )

    target = tmp_path / "staging"
    target.mkdir()
    acl._set_path_sddl(target, "D:P")

    assert calls[0][0] == str(target)
    assert calls[0][1] == (
        windows_staging._ACL_DACL_SECURITY_INFORMATION
        | windows_staging._ACL_PROTECTED_DACL_SECURITY_INFORMATION
    )
    assert len(freed) == 1


def test_acl_sddl_writer_reports_conversion_set_and_free_failures(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    acl = _fake_acl()
    monkeypatch.setattr(ctypes, "get_last_error", lambda: 87, raising=False)
    acl._kernel32 = SimpleNamespace(LocalFree=_FakeWin32Function(lambda *_args: 0))
    acl._advapi32 = SimpleNamespace(
        ConvertStringSecurityDescriptorToSecurityDescriptorW=_FakeWin32Function(lambda *_args: 0),
        SetFileSecurityW=_FakeWin32Function(lambda *_args: 0),
    )
    with pytest.raises(WindowsStagingError, match="Win32 error 87"):
        acl._set_path_sddl(tmp_path, "D:P")

    def convert(_sddl: str, _revision: int, descriptor: Any, size: Any) -> int:
        descriptor._obj.value = 456
        size._obj.value = 64
        return 1

    acl._advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW = _FakeWin32Function(convert)
    with pytest.raises(WindowsStagingError, match="SetFileSecurityW"):
        acl._set_path_sddl(tmp_path, "D:P")

    acl._advapi32.SetFileSecurityW = _FakeWin32Function(lambda *_args: 1)
    acl._kernel32.LocalFree = _FakeWin32Function(lambda *_args: 1)
    with pytest.raises(WindowsStagingError, match="LocalFree"):
        acl._set_path_sddl(tmp_path, "D:P")


def test_acl_apply_directory_and_file_require_absolute_plain_paths(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    acl = _fake_acl()
    captured: list[tuple[Path, str]] = []
    monkeypatch.setattr(acl, "security_descriptor_sddl", lambda access, **_kwargs: access)
    monkeypatch.setattr(
        acl,
        "_set_path_sddl",
        lambda path, sddl: captured.append((Path(path), sddl)),
    )

    directory = tmp_path / "directory"
    directory.mkdir()
    file_path = tmp_path / "input.bin"
    file_path.write_bytes(b"input")
    acl.apply_directory(directory, "read_execute", inherit=True)
    acl.apply_file_read_execute(file_path)

    assert captured == [
        (directory, "read_execute"),
        (file_path, "read_execute"),
    ]
    with pytest.raises(ValueError, match="absolute"):
        acl.apply_directory(Path("relative"), "traverse")
    with pytest.raises(ValueError, match="absolute"):
        acl.apply_file_read_execute(Path("relative.bin"))


def test_staging_copy_regular_file_and_rejects_invalid_sources(tmp_path: Path) -> None:
    source = tmp_path / "source.bin"
    source.write_bytes(b"copy me")
    destination = tmp_path / "destination.bin"

    WindowsAppContainerStaging._copy_regular_file(source, destination)

    assert destination.read_bytes() == b"copy me"
    with pytest.raises(WindowsStagingError, match="unavailable"):
        WindowsAppContainerStaging._copy_regular_file(
            tmp_path / "missing.bin", tmp_path / "missing-copy.bin"
        )
    with pytest.raises(WindowsStagingError, match="reject links"):
        WindowsAppContainerStaging._copy_regular_file(tmp_path, tmp_path / "directory-copy")
    link = tmp_path / "source-link"
    try:
        link.symlink_to(source)
    except OSError:
        pytest.skip("Creating a symlink is not permitted by this test runner")
    with pytest.raises(WindowsStagingError, match="reject links"):
        WindowsAppContainerStaging._copy_regular_file(link, tmp_path / "link-copy")


def test_copy_package_source_handles_single_module_invalid_name_and_missing_module(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    module_root = tmp_path / "module-root"
    module_root.mkdir()
    module_file = module_root / "single_plugin.py"
    module_file.write_text("VALUE = 1", encoding="utf-8")
    destination = tmp_path / "staged"
    destination.mkdir()
    monkeypatch.setattr(sys, "path", [str(module_root)])

    WindowsAppContainerStaging._copy_package_source("single_plugin.entry", destination)

    assert (destination / "single_plugin.py").read_text(encoding="utf-8") == "VALUE = 1"
    with pytest.raises(WindowsStagingError, match="module is invalid"):
        WindowsAppContainerStaging._copy_package_source("bad-name.entry", destination)
    monkeypatch.setattr(sys, "path", [str(tmp_path / "empty")])
    with pytest.raises(WindowsStagingError, match="Could not locate installed source"):
        WindowsAppContainerStaging._copy_package_source("missing_plugin.entry", destination)


def test_staged_layout_reports_missing_runtime_and_invalid_system_root(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    layout = windows_staging.WindowsStagingLayout(
        root=tmp_path,
        runtime=tmp_path / "runtime",
        inputs=tmp_path / "inputs",
        output=tmp_path / "output",
    )
    with pytest.raises(WindowsStagingError, match="has not been staged"):
        layout.worker_environment()

    executable = tmp_path / "python.exe"
    executable.write_bytes(b"python")
    complete = windows_staging.WindowsStagingLayout(
        root=tmp_path,
        runtime=tmp_path,
        inputs=tmp_path / "inputs",
        output=tmp_path / "output",
        python_executable=executable,
    )
    monkeypatch.delenv("SYSTEMROOT", raising=False)
    with pytest.raises(WindowsStagingError, match="system root"):
        complete.worker_environment()


def test_staging_source_directory_rejects_missing_path(tmp_path: Path) -> None:
    with pytest.raises(WindowsStagingError, match="unavailable"):
        WindowsAppContainerStaging._assert_source_directory(tmp_path / "missing")


def test_staging_verify_directory_acl_and_closed_state() -> None:
    staging = object.__new__(WindowsAppContainerStaging)
    staging._closed = False
    staging.acl = _FakeAcl()
    staging.verify_directory_acl(Path("target"), "traverse")
    assert staging.acl.directories == [(Path("target"), "traverse", False)]

    staging._closed = True
    with pytest.raises(WindowsStagingError, match="layout is closed"):
        staging.verify_directory_acl(Path("target"), "traverse")
    with pytest.raises(WindowsStagingError, match="layout is closed"):
        staging.stage_inputs(())


def test_staging_close_can_retry_after_filesystem_removal_error(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    staging = object.__new__(WindowsAppContainerStaging)
    staging.root = tmp_path / "staging-root"
    staging.root.mkdir()
    staging._closed = False
    original_rmtree = shutil.rmtree
    attempts = 0

    def fail_once(path: Path) -> None:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise OSError("temporary filesystem error")
        original_rmtree(path)

    monkeypatch.setattr(windows_staging.shutil, "rmtree", fail_once)
    with pytest.raises(WindowsStagingError, match="Could not remove"):
        staging.close()
    assert staging._closed is False
    staging.close()
    assert staging._closed is True
    assert not staging.root.exists()


def test_stage_python_runtime_rejects_closed_layout_and_missing_entry_point(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    staging = object.__new__(WindowsAppContainerStaging)
    staging._closed = True
    with pytest.raises(WindowsStagingError, match="layout is closed"):
        staging.stage_python_runtime("demo.voice")

    staging._closed = False
    base_prefix = tmp_path / "python"
    (base_prefix / "Lib").mkdir(parents=True)
    (base_prefix / "DLLs").mkdir()
    (base_prefix / "python.exe").write_bytes(b"python")
    site_packages = base_prefix / "Lib" / "site-packages"
    site_packages.mkdir()
    _write_core_test_distributions(site_packages)
    staging.runtime = tmp_path / "runtime"
    staging.runtime.mkdir()
    monkeypatch.setattr(sys, "base_prefix", str(base_prefix))
    monkeypatch.setattr(
        "voxrigor.plugin_worker.windows_staging.site.getsitepackages",
        lambda: [str(site_packages)],
    )
    with pytest.raises(WindowsStagingError, match="exactly one installed distribution entry point"):
        staging.stage_python_runtime("missing.plugin")


def test_stage_inputs_rejects_duplicate_ids_relative_paths_and_oversized_input(
    tmp_path: Path,
) -> None:
    source = tmp_path / "host-input.bin"
    source.write_bytes(b"approved")
    payload = source.read_bytes()
    reference = StagedInputReference(
        input_id="input_duplicate",
        sha256=hashlib.sha256(payload).hexdigest(),
        size_bytes=len(payload),
        media_kind="audio",
        display_name="voice.bin",
    )
    staging = object.__new__(WindowsAppContainerStaging)
    staging._closed = False
    staging.inputs = tmp_path / "inputs"
    staging.inputs.mkdir()
    staging.acl = _FakeAcl()

    with pytest.raises(WindowsStagingError, match="unique"):
        staging.stage_inputs(((reference, source), (reference, source)))
    with pytest.raises(WindowsStagingError, match="absolute"):
        staging.stage_inputs(((reference, Path("relative.bin")),))

    oversized = reference.model_copy(
        update={"input_id": "input_oversized", "size_bytes": len(payload) - 1}
    )
    with pytest.raises(WindowsStagingError, match="exceeded its declared size"):
        staging.stage_inputs(((oversized, source),))
