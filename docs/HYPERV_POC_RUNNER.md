# Hyper-V POC runner preparation

This page covers the first, read-only host eligibility check for [issue #64](https://github.com/AB772K/VoxRigor/issues/64). It does not install Hyper-V, change host settings, create a VM, or enable Windows plugin execution.


> **Status: deferred optional platform work (2026-12-27).** VoxRigor's approved Phase 7 and current Phase 8 scope is Linux-first for isolated plugin execution. Windows isolated-plugin execution remains unsupported and fail-closed. Do not provision a Windows Hyper-V host or register a dedicated runner for the current release work. Keep this runbook for a separately approved future Windows platform milestone only.

## Dedicated runner

Use a dedicated Windows machine or VM host that meets the Hyper-V host requirements:

- Windows 10/11 Pro or Enterprise, or Windows Server 2019 or newer.
- Hardware virtualization enabled in firmware.
- Second-level address translation (SLAT) and VM monitor extensions available.
- Hyper-V role/feature installed and enabled, followed by a host reboot.
- Enough memory and storage for the host plus the planned guest and fixed-size per-run disks.

Do not assume a GitHub-hosted windows-latest runner provides Hyper-V or nested virtualization. Do not use a general-purpose shared build runner for this POC.

Install a GitHub Actions self-hosted runner on the dedicated host and add the custom label voxrigor-hyperv. The runner also needs GitHub's standard self-hosted and windows labels. Run the runner under an administrator-controlled service identity that can perform the read-only host inventory. Any future privileged VM operations belong in a separately reviewed broker; plugin code must never run as this identity.

## Run the read-only check

From the repository's main branch, open **Actions → Hyper-V POC host preflight → Run workflow**. The workflow targets only a runner carrying all three labels:

- self-hosted
- windows
- voxrigor-hyperv

The workflow is manual-only, checks out main, and runs scripts/windows/Test-HyperVHost.ps1. It uploads hyperv-host-preflight.json even when the probe reports a failed prerequisite.

The script checks the Windows edition/build, elevated execution context, firmware virtualization, SLAT, VM monitor extensions, Hyper-V feature state, management cmdlets, VMMS service, active hypervisor and Get-VMHost access. It also records non-gating memory and fixed-volume inventory.

## Linux guest prerequisite check

After the administrator boots the pinned Linux guest, run the guest check as the dedicated non-root worker account (not as root):

```bash
python -m voxrigor.plugin_worker.hyperv_guest_preflight --evidence-path guest-preflight.json
```

The command verifies that the guest exposes Hyper-V VMBus devices, the running kernel has `CONFIG_VSOCKETS` and `CONFIG_HYPERV_VSOCKETS` enabled (or the corresponding modules loaded), Python can create an `AF_VSOCK` socket, cgroup v2 exposes `cpu`, `memory` and `pids`, user namespaces are enabled, and Podman explicitly reports rootless mode, cgroup v2 and seccomp enabled. It reads the `host.cgroupVersion` and `host.security.seccompEnabled` fields from Podman's JSON output; a missing, malformed or weaker runtime report fails closed. A non-zero exit means the guest is not ready for worker bootstrap.

This report is deliberately not a host-security attestation. It does not prove the VM ID, Generation 2/Secure Boot, no virtual NICs or shares, fixed VHDX allocation, host reservation budget, service-ID binding, peer authentication, IPC caps, or cleanup. Those remain separate host-side and live adversarial tests.

## Interpreting the result

A result of eligible-for-next-poc-step means only that the host appears ready for the next POC step: booting and validating the pinned Linux guest. It is not proof that a guest can boot, that the Hyper-V socket channel is restricted, or that a plugin worker is isolated.

A blocked result identifies one or more unmet required host prerequisites. Resolve those prerequisites through the host administrator and rerun the workflow. Do not bypass a failed check or convert a warning into acceptance evidence.

## Explicit safety boundary

The probe is read-only. It does not create VMs or disks and does not execute plugin code. A green workflow would only establish host eligibility for a future proof of concept. It does not prove that a worker is isolated or enable Windows plugin execution.

## Candidate-host checks before runner registration

Run these read-only commands in an elevated PowerShell window on the candidate host:

```powershell
Get-ComputerInfo |
    Select-Object WindowsProductName, WindowsVersion, OsBuildNumber

Get-CimInstance -ClassName Win32_Processor |
    Select-Object Name, VirtualizationFirmwareEnabled,
        SecondLevelAddressTranslationExtensions, VMMonitorModeExtensions

Get-WindowsOptionalFeature -Online -FeatureName Microsoft-Hyper-V-All

Get-Service -Name vmms -ErrorAction SilentlyContinue
```

Use the full host-preflight script as the authoritative eligibility check; the commands above are only a quick inventory. If the Hyper-V feature is not installed, a host administrator must decide whether to enable it and reboot. The workflow and probe do not make that change. Do not attempt to enable Hyper-V on an unsupported Windows edition.

## Register the GitHub Actions runner

1. Confirm the candidate is a dedicated supported Hyper-V host, not a shared build machine or an ordinary workstation used for unrelated workloads.
2. In the repository, open **Settings → Actions → Runners → New self-hosted runner**.
3. Select the host OS and architecture, then follow the exact download and configuration commands GitHub displays for this repository. Registration tokens are temporary credentials: do not paste them into issues, pull requests, chat messages, logs or evidence artifacts.
4. During runner configuration, add the custom label `voxrigor-hyperv`. GitHub supplies the standard `self-hosted` and `windows` labels automatically. The host-preflight workflow requires all three labels.
5. Run the runner as a dedicated, administrator-controlled service identity. The read-only probe checks that its process is elevated. Do not use the plugin worker identity for host administration; plugin code must never run under the runner's privileged host identity.
6. Keep this runner isolated from untrusted pull-request workloads. A self-hosted runner is a host with access to its local resources; do not attach it to workflows that execute arbitrary contributor code.

The runner must be online before the workflow is dispatched. If it does not appear as an available runner with all required labels, the job will remain queued or be unable to start; that is a runner-registration problem, not a host-preflight result.

## Run and retrieve the host-preflight artifact

1. Open **Actions → Hyper-V POC host preflight**.
2. Select **Run workflow**, choose the `main` branch, and dispatch it.
3. Open the resulting run and wait for the **Read-only Hyper-V host eligibility** job to finish. The workflow has a ten-minute job timeout.
4. Download the artifact named `hyperv-host-preflight` from the run's **Artifacts** section. It contains `hyperv-host-preflight.json`, including required check IDs, observed values and the probe's limitations.
5. Preserve the original JSON file. Share that artifact with the project reviewer; redact only machine-identifying details if necessary, and do not remove check IDs, pass/fail values or required evidence fields.

A green result means only that the host is eligible for the next POC step. It does not complete a Windows acceptance criterion. A blocked result should be resolved by the host administrator and the exact same workflow rerun; do not edit the evidence JSON to turn a failed check into a pass.

## What happens after a passing host preflight

If Windows isolated-plugin support is approved as a separate future platform milestone, the preflight artifact can be used to scope a new proof of concept. That work would require a pinned guest, a reviewed VM/disk lifecycle broker, run-bound Hyper-V socket service and the live storage, identity, network-denial, IPC-fuzzing, concurrency and failure-recovery tests listed in [issue #64](https://github.com/AB772K/VoxRigor/issues/64). None of this is required for the current Linux-first release review.

