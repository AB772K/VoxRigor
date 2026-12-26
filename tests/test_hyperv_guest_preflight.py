from __future__ import annotations

import json
import runpy
from collections.abc import Sequence
from pathlib import Path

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
    monkeypatch.setattr(probe.os, "geteuid", lambda: 1000, raising=False)
    monkeypatch.setattr(probe.getpass, "getuser", lambda: "voxrigor")
    monkeypatch.setattr(probe.shutil, "which", lambda name: "/usr/bin/podman")
    monkeypatch.setattr(probe, "_vsock_socket_available", lambda: (True, "available"))


def _rootless_podman(
    arguments: Sequence[str],
) -> tuple[int, str, str]:
    assert tuple(arguments) == ("/usr/bin/podman", "info", "--format", "json")
    return (
        0,
        json.dumps(
            {
                "host": {
                    "cgroupVersion": "v2",
                    "security": {"rootless": True, "seccompEnabled": True},
                }
            }
        ),
        "",
    )


def test_guest_preflight_accepts_required_guest_controls(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    roots = _roots(tmp_path)
    _install_success_environment(monkeypatch)

    evidence = probe.collect_guest_preflight(roots, command_runner=_rootless_podman)

    assert evidence["result"] == "ready-for-worker-bootstrap"
    assert evidence["required_checks_passed"] is True
    checks = {item["id"]: item["passed"] for item in evidence["checks"]}
    assert len(checks) == 10
    assert all(checks.values())


def test_guest_preflight_fails_closed_when_required_controls_are_missing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    roots = _roots(tmp_path)
    _install_success_environment(monkeypatch)
    (roots.sys / "fs" / "cgroup" / "cgroup.controllers").write_text("memory\n", encoding="utf-8")
    (roots.boot / "config-test-kernel").write_text("CONFIG_VSOCKETS=n\n", encoding="utf-8")
    monkeypatch.setattr(probe.os, "geteuid", lambda: 0, raising=False)

    evidence = probe.collect_guest_preflight(roots, command_runner=_rootless_podman)

    assert evidence["result"] == "blocked"
    failed = {item["id"] for item in evidence["checks"] if not item["passed"]}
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
    rootless_check = next(
        item for item in evidence["checks"] if item["id"] == "rootless_podman_runtime"
    )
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
    socket_check = next(
        item for item in evidence["checks"] if item["id"] == "af_vsock_socket_available"
    )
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

    roots = probe.ProbeRoots(
        proc=proc, sys=tmp_path / "sys", boot=tmp_path / "boot", lib=tmp_path / "lib"
    )
    assert probe._kernel_config(roots, "test-kernel") == "CONFIG_VSOCKETS=y\n"


def test_podman_host_parser_handles_nested_host_object_and_rejects_unrelated_flags() -> None:
    host = {"cgroupVersion": "v2", "security": {"rootless": True}}
    assert (
        probe._podman_host_info({"Envelope": [{"security": {}}, {"Wrapper": {"Host": host}}]})
        == host
    )
    assert probe._podman_host_info({"security": {"rootless": True}}) is None
    assert probe._podman_host_info({"host": "not-an-object"}) is None
    assert probe._podman_host_info([{"security": {}}, []]) is None


def test_kernel_config_falls_back_after_corrupt_proc_config(tmp_path: Path) -> None:
    proc = tmp_path / "proc"
    boot = tmp_path / "boot"
    lib = tmp_path / "lib"
    proc.mkdir()
    boot.mkdir()
    lib.mkdir()
    (proc / "config.gz").write_bytes(b"not-a-gzip-stream")
    (boot / "config-test-kernel").write_text("CONFIG_VSOCKETS=y\n", encoding="utf-8")
    roots = probe.ProbeRoots(proc=proc, sys=tmp_path / "sys", boot=boot, lib=lib)

    assert probe._kernel_config(roots, "test-kernel") == "CONFIG_VSOCKETS=y\n"


def test_kernel_config_returns_none_when_no_config_source_exists(tmp_path: Path) -> None:
    roots = probe.ProbeRoots(
        proc=tmp_path / "proc",
        sys=tmp_path / "sys",
        boot=tmp_path / "boot",
        lib=tmp_path / "lib",
    )

    assert probe._kernel_config(roots, "missing-kernel") is None
    assert (
        probe._kernel_option_enabled(
            None,
            "VSOCKETS",
            roots=roots,
            module_name="vsock",
        )
        is False
    )


def test_module_loaded_uses_proc_modules_fallback(tmp_path: Path) -> None:
    roots = _roots(tmp_path)
    (roots.proc / "modules").write_text(
        "other_module 123 0 - Live 0x0\nhv_sock 456 1 - Live 0x0\n",
        encoding="utf-8",
    )

    assert probe._module_loaded(roots, "hv_sock") is True
    assert probe._module_loaded(roots, "missing_module") is False


def test_kernel_option_rejects_missing_or_disabled_configuration(tmp_path: Path) -> None:
    roots = _roots(tmp_path)

    assert (
        probe._kernel_option_enabled(
            "CONFIG_VSOCKETS=n\n",
            "VSOCKETS",
            roots=roots,
            module_name="vsock",
        )
        is False
    )
    assert (
        probe._kernel_option_enabled(
            "CONFIG_OTHER=y\n",
            "VSOCKETS",
            roots=roots,
            module_name="vsock",
        )
        is False
    )


def test_vsock_probe_fails_when_python_has_no_vsock_family(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delattr(probe.socket, "AF_VSOCK", raising=False)

    passed, detail = probe._vsock_socket_available()

    assert passed is False
    assert "does not expose" in detail


def test_vsock_probe_fails_when_socket_creation_is_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(probe.socket, "AF_VSOCK", 40, raising=False)

    def reject_socket(*_args: object) -> FakeSocket:
        raise OSError("unsupported")

    monkeypatch.setattr(probe.socket, "socket", reject_socket)

    passed, detail = probe._vsock_socket_available()

    assert passed is False
    assert detail == "OSError"


def test_vsock_probe_reports_socket_close_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class UnclosableSocket:
        def close(self) -> None:
            raise OSError("close failed")

    monkeypatch.setattr(probe.socket, "AF_VSOCK", 40, raising=False)
    monkeypatch.setattr(probe.socket, "socket", lambda *_args: UnclosableSocket())

    passed, detail = probe._vsock_socket_available()

    assert passed is False
    assert detail == "AF_VSOCK socket close failed: OSError"


def test_guest_preflight_fails_closed_for_missing_host_guest_prerequisites(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    roots = _roots(tmp_path)
    _install_success_environment(monkeypatch)
    (roots.sys / "bus" / "vmbus" / "devices" / "vmbus0").rmdir()
    (roots.sys / "fs" / "cgroup" / "cgroup.controllers").unlink()
    (roots.proc / "sys" / "user" / "max_user_namespaces").write_text(
        "not-a-number\n", encoding="utf-8"
    )
    monkeypatch.setattr(probe.shutil, "which", lambda _name: None)
    monkeypatch.setattr(probe, "_vsock_socket_available", lambda: (False, "unavailable"))

    evidence = probe.collect_guest_preflight(roots, command_runner=_rootless_podman)

    assert evidence["result"] == "blocked"
    checks = {item["id"]: item for item in evidence["checks"]}
    assert checks["hyperv_vmbus_present"]["passed"] is False
    assert checks["cgroup_v2_worker_controllers"]["passed"] is False
    assert checks["user_namespaces_enabled"]["observed"] == "max_user_namespaces=0"
    assert checks["rootless_podman_runtime"]["observed"] == "binary=missing; rootless=None"


def test_guest_preflight_handles_podman_command_failure_and_invalid_json(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    roots = _roots(tmp_path)
    _install_success_environment(monkeypatch)

    failed_command = probe.collect_guest_preflight(
        roots,
        command_runner=lambda _args: (1, "", "podman daemon unavailable"),
    )
    failed_check = next(
        item for item in failed_command["checks"] if item["id"] == "rootless_podman_runtime"
    )
    assert "Podman info failed" in failed_check["detail"]

    invalid_json = probe.collect_guest_preflight(
        roots,
        command_runner=lambda _args: (0, "{invalid", ""),
    )
    invalid_check = next(
        item for item in invalid_json["checks"] if item["id"] == "rootless_podman_runtime"
    )
    assert invalid_check["detail"] == "Podman info did not return valid JSON."


def test_run_command_returns_output_and_classifies_launch_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from types import SimpleNamespace

    monkeypatch.setattr(
        probe.subprocess,
        "run",
        lambda *_args, **_kwargs: SimpleNamespace(returncode=0, stdout="ok", stderr=""),
    )
    assert probe._run_command(("podman", "info")) == (0, "ok", "")

    def unavailable(*_args: object, **_kwargs: object) -> None:
        raise FileNotFoundError("missing")

    monkeypatch.setattr(probe.subprocess, "run", unavailable)
    assert probe._run_command(("missing-command",)) == (127, "", "FileNotFoundError")

    def timed_out(*_args: object, **_kwargs: object) -> None:
        raise probe.subprocess.TimeoutExpired(cmd="podman", timeout=15)

    monkeypatch.setattr(probe.subprocess, "run", timed_out)
    assert probe._run_command(("podman", "info")) == (127, "", "TimeoutExpired")


@pytest.mark.parametrize(
    ("ready", "expected_status"),
    [(True, 0), (False, 1)],
)
def test_guest_preflight_cli_writes_json_evidence_and_returns_readiness(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    ready: bool,
    expected_status: int,
) -> None:
    evidence = {
        "schema_version": 1,
        "probe": "voxrigor.hyperv-linux-guest-preflight",
        "required_checks_passed": ready,
        "result": "ready-for-worker-bootstrap" if ready else "blocked",
    }
    monkeypatch.setattr(probe, "collect_guest_preflight", lambda: evidence)
    output_path = tmp_path / "evidence" / "guest.json"

    status = probe.main(("--evidence-path", str(output_path)))

    assert status == expected_status
    assert json.loads(output_path.read_text(encoding="utf-8")) == evidence
    assert json.loads(capsys.readouterr().out) == evidence


def test_read_text_returns_none_for_unreadable_or_missing_path(tmp_path: Path) -> None:
    assert probe._read_text(tmp_path / "does-not-exist") is None


def test_kernel_config_uses_lib_modules_fallback(tmp_path: Path) -> None:
    proc = tmp_path / "proc"
    boot = tmp_path / "boot"
    lib = tmp_path / "lib"
    proc.mkdir()
    boot.mkdir()
    config_path = lib / "modules" / "test-kernel" / "build"
    config_path.mkdir(parents=True)
    (config_path / ".config").write_text("CONFIG_HYPERV_VSOCKETS=y\n", encoding="utf-8")
    roots = probe.ProbeRoots(proc=proc, sys=tmp_path / "sys", boot=boot, lib=lib)

    assert probe._kernel_config(roots, "test-kernel") == "CONFIG_HYPERV_VSOCKETS=y\n"


def test_vsock_probe_treats_missing_socket_object_as_available(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(probe.socket, "AF_VSOCK", 40, raising=False)
    monkeypatch.setattr(probe.socket, "socket", lambda *_args: None)

    passed, detail = probe._vsock_socket_available()

    assert passed is True
    assert detail == "AF_VSOCK stream socket created successfully"


def test_guest_preflight_fails_closed_when_vmbus_directory_cannot_be_listed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    roots = _roots(tmp_path)
    _install_success_environment(monkeypatch)
    vmbus_path = roots.sys / "bus" / "vmbus" / "devices"
    original_iterdir = Path.iterdir

    def guarded_iterdir(path: Path):
        if path == vmbus_path:
            raise OSError("VMBus sysfs unavailable")
        return original_iterdir(path)

    monkeypatch.setattr(Path, "iterdir", guarded_iterdir)
    evidence = probe.collect_guest_preflight(roots, command_runner=_rootless_podman)

    assert evidence["result"] == "blocked"
    vmbus_check = next(item for item in evidence["checks"] if item["id"] == "hyperv_vmbus_present")
    assert vmbus_check["observed"] == "device_count=0"
    assert vmbus_check["passed"] is False


def test_guest_preflight_fails_closed_when_effective_uid_api_is_unavailable(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    roots = _roots(tmp_path)
    _install_success_environment(monkeypatch)
    monkeypatch.delattr(probe.os, "geteuid", raising=False)

    evidence = probe.collect_guest_preflight(roots, command_runner=_rootless_podman)

    assert evidence["result"] == "blocked"
    identity_check = next(
        item for item in evidence["checks"] if item["id"] == "non_root_execution_identity"
    )
    assert identity_check["observed"] == "effective_uid=None"
    assert identity_check["passed"] is False


def test_guest_preflight_cli_without_evidence_path(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    evidence = {
        "schema_version": 1,
        "probe": "voxrigor.hyperv-linux-guest-preflight",
        "required_checks_passed": True,
        "result": "ready-for-worker-bootstrap",
    }
    monkeypatch.setattr(probe, "collect_guest_preflight", lambda: evidence)

    assert probe.main(()) == 0
    assert json.loads(capsys.readouterr().out) == evidence


@pytest.mark.parametrize(
    ("cgroup_version", "seccomp_enabled", "failed_check"),
    [
        ("v1", True, "rootless_podman_cgroup_v2"),
        ("v2", False, "rootless_podman_seccomp"),
    ],
)
def test_guest_preflight_rejects_inadequate_podman_runtime_controls(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    cgroup_version: str,
    seccomp_enabled: bool,
    failed_check: str,
) -> None:
    roots = _roots(tmp_path)
    _install_success_environment(monkeypatch)

    def incomplete_podman(_arguments: Sequence[str]) -> tuple[int, str, str]:
        return (
            0,
            json.dumps(
                {
                    "host": {
                        "cgroupVersion": cgroup_version,
                        "security": {
                            "rootless": True,
                            "seccompEnabled": seccomp_enabled,
                        },
                    }
                }
            ),
            "",
        )

    evidence = probe.collect_guest_preflight(roots, command_runner=incomplete_podman)

    assert evidence["result"] == "blocked"
    checks = {item["id"]: item for item in evidence["checks"]}
    assert checks[failed_check]["passed"] is False


def test_guest_preflight_does_not_accept_rootless_flag_outside_podman_host_object(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    roots = _roots(tmp_path)
    _install_success_environment(monkeypatch)

    def unrelated_rootless_flag(_arguments: Sequence[str]) -> tuple[int, str, str]:
        return 0, json.dumps({"security": {"rootless": True}, "cgroupVersion": "v2"}), ""

    evidence = probe.collect_guest_preflight(roots, command_runner=unrelated_rootless_flag)

    assert evidence["result"] == "blocked"
    checks = {item["id"]: item for item in evidence["checks"]}
    assert checks["rootless_podman_runtime"]["passed"] is False
    assert checks["rootless_podman_cgroup_v2"]["passed"] is False
    assert checks["rootless_podman_seccomp"]["passed"] is False


@pytest.mark.parametrize(
    "security",
    [
        {"rootless": "true", "seccompEnabled": "true"},
        None,
        "not-an-object",
    ],
)
def test_guest_preflight_rejects_non_boolean_or_missing_podman_security_fields(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    security: object,
) -> None:
    roots = _roots(tmp_path)
    _install_success_environment(monkeypatch)

    def malformed_security(_arguments: Sequence[str]) -> tuple[int, str, str]:
        return (
            0,
            json.dumps({"host": {"cgroupVersion": "v2", "security": security}}),
            "",
        )

    evidence = probe.collect_guest_preflight(roots, command_runner=malformed_security)

    assert evidence["result"] == "blocked"
    checks = {item["id"]: item for item in evidence["checks"]}
    assert checks["rootless_podman_runtime"]["passed"] is False
    assert checks["rootless_podman_seccomp"]["passed"] is False


def test_guest_preflight_module_entrypoint_exits_with_blocked_status(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(probe.shutil, "which", lambda _name: None)
    monkeypatch.setattr(probe.sys, "argv", ["hyperv_guest_preflight"])

    with pytest.raises(SystemExit) as error:
        runpy.run_module(probe.__name__, run_name="__main__")

    assert error.value.code == 1
    evidence = json.loads(capsys.readouterr().out)
    assert evidence["probe"] == "voxrigor.hyperv-linux-guest-preflight"
    assert evidence["result"] == "blocked"
