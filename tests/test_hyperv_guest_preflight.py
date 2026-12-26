from __future__ import annotations

import json
from pathlib import Path
from typing import Sequence, cast

import pytest

from voxrigor.plugin_worker import hyperv_guest_preflight as probe


class FakeSocket:
    def __init__(self) -> None:
        self.closed = False

    def close(self) -> None:
        self.closed = True


def _roots(tmp_path: Path) -> probe.ProbeRoots:
    proc = tmp_path / "proc"
    sys_root = tmp_path / "sys"
    boot = tmp_path / "boot"
    lib = tmp_path / "lib"

    (proc / "sys" / "user").mkdir(parents=True)
    (proc / "self").mkdir(parents=True)
    (sys_root / "bus" / "vmbus" / "devices" / "vmbus0").mkdir(parents=True)
    (sys_root / "fs" / "cgroup").mkdir(parents=True)
    boot.mkdir()
    lib.mkdir()

    (proc / "sys" / "user" / "max_user_namespaces").write_text("15000\n", encoding="utf-8")
    (proc / "self" / "uid_map").write_text("0 1000 1\n", encoding="utf-8")
    (boot / "config-test-kernel").write_text(
        "CONFIG_VSOCKETS=y\nCONFIG_HYPERV_VSOCKETS=y\n",
        encoding="utf-8",
    )
    (sys_root / "fs" / "cgroup" / "cgroup.controllers").write_text(
        "cpu memory pids\n",
        encoding="utf-8",
    )
    return probe.ProbeRoots(proc=proc, sys=sys_root, boot=boot, lib=lib)


def _install_success_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(probe.platform, "release", lambda: "test-kernel")
    monkeypatch.setattr(probe.platform, "system", lambda: "Linux")
    monkeypatch.setattr(probe.platform, "machine", lambda: "x86_64")
    monkeypatch.setattr(probe.platform, "python_version", lambda: "3.12.0")
    monkeypatch.setattr(probe.os, "geteuid", lambda: 1000)
    monkeypatch.setattr(probe.getpass, "getuser", lambda: "voxrigor")
    monkeypatch.setattr(probe.shutil, "which", lambda name: "/usr/bin/podman")
    monkeypatch.setattr(probe, "_vsock_socket_available", lambda: (True, "available"))


def _rootless_podman(
    arguments: Sequence[str],
) -> tuple[int, str, str]:
    assert tuple(arguments) == ("/usr/bin/podman", "info", "--format", "json")
    return 0, json.dumps({"host": {"security": {"rootless": True}}}), ""


def test_guest_preflight_accepts_required_guest_controls(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    roots = _roots(tmp_path)
    _install_success_environment(monkeypatch)

    evidence = probe.collect_guest_preflight(roots, command_runner=_rootless_podman)

    assert evidence["result"] == "ready-for-worker-bootstrap"
    assert evidence["required_checks_passed"] is True
    check_records = cast(list[dict[str, str | bool]], evidence["checks"])
    checks = {str(item["id"]): bool(item["passed"]) for item in check_records}
    assert len(checks) == 8
    assert all(checks.values())


def test_guest_preflight_fails_closed_when_required_controls_are_missing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    roots = _roots(tmp_path)
    _install_success_environment(monkeypatch)
    (roots.sys / "fs" / "cgroup" / "cgroup.controllers").write_text("memory\n", encoding="utf-8")
    (roots.boot / "config-test-kernel").write_text("CONFIG_VSOCKETS=n\n", encoding="utf-8")
    monkeypatch.setattr(probe.os, "geteuid", lambda: 0)

    evidence = probe.collect_guest_preflight(roots, command_runner=_rootless_podman)

    assert evidence["result"] == "blocked"
    check_records = cast(list[dict[str, str | bool]], evidence["checks"])
    failed = {str(item["id"]) for item in check_records if not bool(item["passed"])}
    assert {
        "kernel_vsock_support",
        "kernel_hyperv_vsock_support",
        "cgroup_v2_worker_controllers",
        "non_root_execution_identity",
    } <= failed


def test_guest_preflight_rejects_podman_when_rootless_is_not_confirmed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    roots = _roots(tmp_path)
    _install_success_environment(monkeypatch)

    def rootful_podman(_arguments: Sequence[str]) -> tuple[int, str, str]:
        return 0, json.dumps({"host": {"security": {"rootless": False}}}), ""

    evidence = probe.collect_guest_preflight(roots, command_runner=rootful_podman)

    assert evidence["result"] == "blocked"
    check_records = cast(list[dict[str, str | bool]], evidence["checks"])
    rootless_check = next(item for item in check_records if item["id"] == "rootless_podman_runtime")
    assert rootless_check["passed"] is False


def test_guest_preflight_requires_the_kernel_vsock_socket_family(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    roots = _roots(tmp_path)
    _install_success_environment(monkeypatch)
    monkeypatch.setattr(probe, "_vsock_socket_available", lambda: (False, "ProtocolNotSupported"))

    evidence = probe.collect_guest_preflight(roots, command_runner=_rootless_podman)

    assert evidence["result"] == "blocked"
    check_records = cast(list[dict[str, str | bool]], evidence["checks"])
    socket_check = next(item for item in check_records if item["id"] == "af_vsock_socket_available")
    assert socket_check["passed"] is False


def test_vsock_socket_probe_closes_the_created_socket(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_socket = FakeSocket()
    monkeypatch.setattr(probe.socket, "AF_VSOCK", 40, raising=False)
    monkeypatch.setattr(probe.socket, "socket", lambda *_args: fake_socket)

    passed, detail = probe._vsock_socket_available()

    assert passed is True
    assert "successfully" in detail
    assert fake_socket.closed is True


def test_kernel_module_configuration_requires_a_loaded_module(tmp_path: Path) -> None:
    roots = _roots(tmp_path)
    config = "CONFIG_VSOCKETS=m\n"

    assert (
        probe._kernel_option_enabled(
            config,
            "VSOCKETS",
            roots=roots,
            module_name="vsock",
        )
        is False
    )

    (roots.sys / "module" / "vsock").mkdir(parents=True)
    assert (
        probe._kernel_option_enabled(
            config,
            "VSOCKETS",
            roots=roots,
            module_name="vsock",
        )
        is True
    )


def test_kernel_config_gzip_source_is_supported(tmp_path: Path) -> None:
    import gzip

    proc = tmp_path / "proc"
    proc.mkdir()
    with gzip.open(proc / "config.gz", "wt", encoding="utf-8") as stream:
        stream.write("CONFIG_VSOCKETS=y\n")

    roots = probe.ProbeRoots(proc=proc, sys=tmp_path / "sys", boot=tmp_path / "boot", lib=tmp_path / "lib")
    assert probe._kernel_config(roots, "test-kernel") == "CONFIG_VSOCKETS=y\n"
