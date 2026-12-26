"""Read-only preflight for a Linux guest intended to host VoxRigor workers.

Run inside the disposable Hyper-V Linux guest with:
    python -m voxrigor.plugin_worker.hyperv_guest_preflight

This is a prerequisite probe only. It does not provision a VM, configure the
host, authenticate a Hyper-V socket peer, or execute third-party plugin code.
"""

from __future__ import annotations

import argparse
import getpass
import gzip
import json
import os
import platform
import re
import shutil
import socket
import subprocess
import sys
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class ProbeRoots:
    """Filesystem roots used by the probe; injectable for deterministic tests."""

    proc: Path = Path("/proc")
    sys: Path = Path("/sys")
    boot: Path = Path("/boot")
    lib: Path = Path("/lib")


@dataclass(frozen=True)
class ProbeCheck:
    """One required guest prerequisite and its observed value."""

    id: str
    passed: bool
    observed: str
    detail: str


CommandRunner = Callable[[Sequence[str]], tuple[int, str, str]]


def _run_command(arguments: Sequence[str]) -> tuple[int, str, str]:
    """Run one bounded diagnostic command without invoking a shell."""

    try:
        result = subprocess.run(
            list(arguments),
            capture_output=True,
            text=True,
            check=False,
            timeout=15,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 127, "", type(exc).__name__
    return result.returncode, result.stdout, result.stderr


def _read_text(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def _kernel_config(roots: ProbeRoots, kernel_release: str) -> str | None:
    candidates = (
        roots.proc / "config.gz",
        roots.boot / f"config-{kernel_release}",
        roots.lib / "modules" / kernel_release / "build" / ".config",
    )
    for candidate in candidates:
        try:
            if candidate == roots.proc / "config.gz":
                with gzip.open(candidate, "rt", encoding="utf-8", errors="replace") as stream:
                    return stream.read()
            return candidate.read_text(encoding="utf-8", errors="replace")
        except (OSError, EOFError):
            continue
    return None


def _module_loaded(roots: ProbeRoots, module_name: str) -> bool:
    if (roots.sys / "module" / module_name).is_dir():
        return True
    modules = _read_text(roots.proc / "modules") or ""
    return any(
        parts and parts[0] == module_name
        for line in modules.splitlines()
        if (parts := line.split())
    )


def _kernel_option_enabled(
    config: str | None,
    option: str,
    *,
    roots: ProbeRoots,
    module_name: str,
) -> bool:
    if config is None:
        return False
    match = re.search(rf"(?m)^CONFIG_{re.escape(option)}=(y|m)$", config)
    if match is None:
        return False
    value = match.group(1)
    return value == "y" or _module_loaded(roots, module_name)


def _podman_host_info(value: object) -> dict[str, Any] | None:
    """Find Podman's host object without accepting unrelated nested security flags."""

    if isinstance(value, dict):
        for key, child in value.items():
            if str(key).lower() == "host" and isinstance(child, dict):
                return child
        for child in value.values():
            found = _podman_host_info(child)
            if found is not None:
                return found
    elif isinstance(value, list):
        for child in value:
            found = _podman_host_info(child)
            if found is not None:
                return found
    return None


def _vsock_socket_available() -> tuple[bool, str]:
    family = getattr(socket, "AF_VSOCK", None)
    if family is None:
        return False, "Python does not expose socket.AF_VSOCK"
    connection = None
    try:
        connection = socket.socket(family, socket.SOCK_STREAM)
    except OSError as exc:
        return False, type(exc).__name__
    if connection is not None:
        try:
            connection.close()
        except OSError as exc:
            return False, f"AF_VSOCK socket close failed: {type(exc).__name__}"
    return True, "AF_VSOCK stream socket created successfully"


def collect_guest_preflight(
    roots: ProbeRoots | None = None,
    *,
    command_runner: CommandRunner = _run_command,
) -> dict[str, Any]:
    """Collect read-only guest evidence; all required controls fail closed."""

    selected_roots = roots or ProbeRoots()
    kernel_release = platform.release()
    config = _kernel_config(selected_roots, kernel_release)

    vsockets_enabled = _kernel_option_enabled(
        config,
        "VSOCKETS",
        roots=selected_roots,
        module_name="vsock",
    )
    hyperv_vsock_enabled = _kernel_option_enabled(
        config,
        "HYPERV_VSOCKETS",
        roots=selected_roots,
        module_name="hv_sock",
    )

    vmbus_devices = selected_roots.sys / "bus" / "vmbus" / "devices"
    try:
        vmbus_device_count = (
            sum(1 for _ in vmbus_devices.iterdir()) if vmbus_devices.is_dir() else 0
        )
    except OSError:
        vmbus_device_count = 0

    cgroup_controllers = _read_text(selected_roots.sys / "fs" / "cgroup" / "cgroup.controllers")
    available_controllers = set((cgroup_controllers or "").split())
    required_controllers = {"cpu", "memory", "pids"}
    missing_controllers = sorted(required_controllers - available_controllers)
    cgroup_v2_ready = cgroup_controllers is not None and not missing_controllers

    namespaces_text = _read_text(selected_roots.proc / "sys" / "user" / "max_user_namespaces")
    try:
        max_user_namespaces = int((namespaces_text or "").strip())
    except ValueError:
        max_user_namespaces = 0
    user_namespaces_ready = max_user_namespaces > 0

    uid_getter = getattr(os, "geteuid", None)
    effective_uid = uid_getter() if callable(uid_getter) else None
    non_root_user = effective_uid is not None and effective_uid != 0

    podman_binary = shutil.which("podman")
    podman_rootless: bool | None = None
    podman_cgroup_version: str | None = None
    podman_seccomp_enabled: bool | None = None
    podman_detail = "Podman executable was not found."
    if podman_binary is not None:
        return_code, stdout, stderr = command_runner((podman_binary, "info", "--format", "json"))
        if return_code == 0:
            try:
                podman_document = json.loads(stdout)
            except json.JSONDecodeError:
                podman_detail = "Podman info did not return valid JSON."
            else:
                podman_host = _podman_host_info(podman_document)
                if podman_host is not None:
                    cgroup_version = podman_host.get("cgroupVersion")
                    if isinstance(cgroup_version, str):
                        podman_cgroup_version = cgroup_version
                    security = podman_host.get("security")
                    if isinstance(security, dict):
                        rootless = security.get("rootless")
                        seccomp_enabled = security.get("seccompEnabled")
                        if isinstance(rootless, bool):
                            podman_rootless = rootless
                        if isinstance(seccomp_enabled, bool):
                            podman_seccomp_enabled = seccomp_enabled
                if (
                    podman_rootless is True
                    and podman_cgroup_version == "v2"
                    and podman_seccomp_enabled is True
                ):
                    podman_detail = (
                        "Podman confirms rootless mode, cgroups v2 and seccomp enabled."
                    )
                else:
                    podman_detail = (
                        "Podman did not confirm all required rootless, cgroup v2 and seccomp controls."
                    )
        else:
            podman_detail = f"Podman info failed: {stderr[:120] or return_code}"

    vsock_available, vsock_detail = _vsock_socket_available()

    checks = [
        ProbeCheck(
            id="hyperv_vmbus_present",
            passed=vmbus_device_count > 0,
            observed=f"device_count={vmbus_device_count}",
            detail="The Linux guest must expose Hyper-V VMBus devices in sysfs.",
        ),
        ProbeCheck(
            id="kernel_vsock_support",
            passed=vsockets_enabled,
            observed=f"CONFIG_VSOCKETS={'enabled' if vsockets_enabled else 'missing-or-disabled'}",
            detail="CONFIG_VSOCKETS must be built in or its vsock module must be loaded.",
        ),
        ProbeCheck(
            id="kernel_hyperv_vsock_support",
            passed=hyperv_vsock_enabled,
            observed=(
                "CONFIG_HYPERV_VSOCKETS=enabled" if hyperv_vsock_enabled else "missing-or-disabled"
            ),
            detail="CONFIG_HYPERV_VSOCKETS must be built in or hv_sock must be loaded.",
        ),
        ProbeCheck(
            id="af_vsock_socket_available",
            passed=vsock_available,
            observed=vsock_detail,
            detail="The guest Python runtime must be able to create an AF_VSOCK stream socket.",
        ),
        ProbeCheck(
            id="cgroup_v2_worker_controllers",
            passed=cgroup_v2_ready,
            observed=(
                "available="
                + ",".join(sorted(available_controllers))
                + "; missing="
                + ",".join(missing_controllers)
            ),
            detail="The unified cgroup v2 hierarchy must expose cpu, memory and pids controllers.",
        ),
        ProbeCheck(
            id="user_namespaces_enabled",
            passed=user_namespaces_ready,
            observed=f"max_user_namespaces={max_user_namespaces}",
            detail="The kernel must permit creation of user namespaces for rootless Podman.",
        ),
        ProbeCheck(
            id="non_root_execution_identity",
            passed=non_root_user,
            observed=f"effective_uid={effective_uid}",
            detail="The guest preflight and Podman worker must run as a non-root user.",
        ),
        ProbeCheck(
            id="rootless_podman_runtime",
            passed=podman_binary is not None and podman_rootless is True,
            observed=f"binary={podman_binary or 'missing'}; rootless={podman_rootless}",
            detail=podman_detail,
        ),
        ProbeCheck(
            id="rootless_podman_cgroup_v2",
            passed=podman_cgroup_version == "v2",
            observed=f"cgroup_version={podman_cgroup_version}",
            detail="Podman must report cgroupVersion=v2 for worker resource enforcement.",
        ),
        ProbeCheck(
            id="rootless_podman_seccomp",
            passed=podman_seccomp_enabled is True,
            observed=f"seccomp_enabled={podman_seccomp_enabled}",
            detail="Podman must report seccomp enabled before worker bootstrap.",
        ),
    ]

    ready = all(check.passed for check in checks)
    return {
        "schema_version": 1,
        "probe": "voxrigor.hyperv-linux-guest-preflight",
        "generated_at_utc": datetime.now(UTC).isoformat(),
        "result": "ready-for-worker-bootstrap" if ready else "blocked",
        "required_checks_passed": ready,
        "platform": {
            "system": platform.system(),
            "kernel_release": kernel_release,
            "machine": platform.machine(),
            "python_version": platform.python_version(),
            "username": getpass.getuser(),
            "effective_uid": effective_uid,
        },
        "checks": [asdict(check) for check in checks],
        "limitations": [
            "This is a guest-side prerequisite probe, not a Windows host or hypervisor security check.",
            "It does not verify the exact VM ID, Generation 2, Secure Boot, disk type or host allocation.",
            "It does not prove the absence of virtual NICs, host shares or unapproved Hyper-V socket peers.",
            "It does not start a plugin worker or test broker lifecycle, storage exhaustion, IPC fuzzing or crash recovery.",
            "A passing result is not isolation acceptance and does not close either open Phase 7 Windows criterion.",
        ],
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Read-only Hyper-V Linux guest preflight")
    parser.add_argument(
        "--evidence-path",
        type=Path,
        help="Optional path where the JSON evidence document will be written.",
    )
    args = parser.parse_args(argv)

    evidence = collect_guest_preflight()
    rendered = json.dumps(evidence, indent=2, sort_keys=True)
    print(rendered)
    if args.evidence_path is not None:
        args.evidence_path.parent.mkdir(parents=True, exist_ok=True)
        args.evidence_path.write_text(rendered + "\n", encoding="utf-8")
    return 0 if evidence["required_checks_passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
