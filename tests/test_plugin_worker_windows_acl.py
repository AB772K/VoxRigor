from __future__ import annotations

import os
import tempfile
import uuid
from pathlib import Path

import pytest

from voxrigor.plugin_worker.isolation import IsolationPolicy
from voxrigor.plugin_worker.windows_acl import (
    _APPCONTAINER_READ_EXECUTE,
    _FILE_ALL_ACCESS,
    WindowsAppContainerAcl,
    WindowsAppContainerAclError,
    _iter_regular_tree,
)
from voxrigor.plugin_worker.windows_appcontainer import WindowsAppContainerProfile
from voxrigor.plugin_worker.windows_process import WindowsAppContainerProcess


def test_acl_manager_fails_closed_on_non_windows_hosts() -> None:
    if os.name == "nt":
        pytest.skip("This test covers the non-Windows fail-closed branch")

    with pytest.raises(WindowsAppContainerAclError, match="only on Windows"):
        WindowsAppContainerAcl(object())  # type: ignore[arg-type]


def test_acl_access_masks_are_read_execute_only() -> None:
    assert _APPCONTAINER_READ_EXECUTE & _FILE_ALL_ACCESS == _APPCONTAINER_READ_EXECUTE
    assert _APPCONTAINER_READ_EXECUTE & 0x00000002 == 0
    assert _APPCONTAINER_READ_EXECUTE & 0x00000004 == 0
    assert _APPCONTAINER_READ_EXECUTE & 0x00010000 == 0


def test_acl_tree_walk_includes_only_regular_files_and_directories(tmp_path: Path) -> None:
    root = tmp_path / "staging"
    nested = root / "nested"
    nested.mkdir(parents=True)
    file_a = root / "a.txt"
    file_b = nested / "b.txt"
    file_a.write_text("a", encoding="utf-8")
    file_b.write_text("b", encoding="utf-8")

    nodes = tuple(_iter_regular_tree(root))

    assert nodes[0] == (root, True)
    assert set(nodes) == {
        (root, True),
        (nested, True),
        (file_a, False),
        (file_b, False),
    }


def test_acl_tree_walk_rejects_relative_and_non_directory_roots(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="absolute pathlib.Path"):
        tuple(_iter_regular_tree(Path("relative")))
    with pytest.raises(ValueError, match="existing directory"):
        tuple(_iter_regular_tree(tmp_path / "missing"))


def test_acl_tree_walk_rejects_symlinks_without_following_them(tmp_path: Path) -> None:
    root = tmp_path / "staging"
    root.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("not staged", encoding="utf-8")
    link = root / "outside-link.txt"
    try:
        link.symlink_to(outside)
    except (NotImplementedError, OSError):
        pytest.skip("Creating symlinks is unavailable on this runner")

    with pytest.raises(WindowsAppContainerAclError, match="reparse points"):
        tuple(_iter_regular_tree(root))


def test_acl_tree_walk_rejects_hard_linked_files(tmp_path: Path) -> None:
    root = tmp_path / "staging"
    root.mkdir()
    source = tmp_path / "outside.txt"
    source.write_text("not staged", encoding="utf-8")
    linked = root / "linked.txt"
    try:
        os.link(source, linked)
    except (NotImplementedError, OSError):
        pytest.skip("Creating hard links is unavailable on this runner")

    with pytest.raises(WindowsAppContainerAclError, match="hard-linked"):
        tuple(_iter_regular_tree(root))


@pytest.mark.skipif(os.name == "nt", reason="FIFO validation is a POSIX-only unit test")
def test_acl_tree_walk_rejects_special_files(tmp_path: Path) -> None:
    root = tmp_path / "staging"
    root.mkdir()
    fifo = root / "pipe"
    os.mkfifo(fifo)

    with pytest.raises(WindowsAppContainerAclError, match="regular files and directories"):
        tuple(_iter_regular_tree(root))


@pytest.mark.skipif(os.name != "nt", reason="Native AppContainer ACL test requires Windows")
def test_native_appcontainer_acl_grants_read_execute_but_denies_file_write() -> None:
    system_root = os.environ["SYSTEMROOT"]
    system32 = os.path.join(system_root, "System32")
    command_processor = os.path.join(system32, "cmd.exe")
    profile = WindowsAppContainerProfile(f"VoxRigor-Acl-{uuid.uuid4().hex[:16]}")
    temporary: tempfile.TemporaryDirectory[str] | None = None
    process: WindowsAppContainerProcess | None = None

    try:
        profile_local_data = Path(profile.local_data_folder())
        profile_local_data.mkdir(parents=True, exist_ok=True)
        (profile_local_data / "Temp").mkdir(exist_ok=True)
        temporary = tempfile.TemporaryDirectory(
            prefix="VoxRigor-Staging-",
            dir=profile_local_data,
        )
        root = Path(temporary.name) / "readonly"
        root.mkdir()
        staged_file = root / "sentinel.txt"
        staged_file.write_text("host-staged-read-only", encoding="utf-8")

        acl = WindowsAppContainerAcl(profile)
        paths = acl.grant_read_execute_tree(profile_local_data)
        assert root in paths
        assert staged_file in paths
        assert acl.verify_read_execute_tree(profile_local_data) == paths

        environment = {
            "SystemRoot": system_root,
            "WINDIR": system_root,
            "PATH": system32,
        }
        read_command = (
            command_processor,
            "/d",
            "/c",
            f'type "{staged_file}"',
        )
        process = WindowsAppContainerProcess(
            profile,
            read_command,
            cwd=system32,
            environment=environment,
            policy=IsolationPolicy(
                wall_time_seconds=20,
                cpu_time_seconds=15,
                memory_bytes=268_435_456,
                process_count=2,
            ),
        )
        read_exit_code = process.wait(timeout_seconds=10)
        assert process.stdout is not None
        read_stdout = process.stdout.read()
        assert process.stderr is not None
        read_stderr = process.stderr.read()
        assert read_exit_code == 0, (
            "AppContainer could not read the staged file: "
            f"exit={read_exit_code}, stdout={read_stdout!r}, stderr={read_stderr!r}"
        )
        assert read_stdout == b"host-staged-read-only"
        assert read_stderr == b""
        process.close()
        process = None

        # The worker can read the staged file but cannot replace or truncate it.
        write_command = (
            command_processor,
            "/d",
            "/c",
            f'echo worker-write-denied>"{staged_file}"',
        )
        process = WindowsAppContainerProcess(
            profile,
            write_command,
            cwd=system32,
            environment=environment,
            policy=IsolationPolicy(
                wall_time_seconds=20,
                cpu_time_seconds=15,
                memory_bytes=268_435_456,
                process_count=2,
            ),
        )
        process.wait(timeout_seconds=10)
        process.close()
        process = None
        assert staged_file.read_text(encoding="utf-8") == "host-staged-read-only"
        acl.verify_read_execute_tree(profile_local_data)
    finally:
        if process is not None:
            process.close()
        if temporary is not None:
            temporary.cleanup()
        profile.close()
        profile.delete_profile()
