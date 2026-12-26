# Hyper-V POC runner preparation

This page covers the first, read-only host eligibility check for [issue #64](https://github.com/AB772K/VoxRigor/issues/64). It does not install Hyper-V, change host settings, create a VM, or enable Windows plugin execution.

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

The probe is read-only. It does not create VMs or disks and does not execute plugin code. A green workflow does not satisfy any of the two open Phase 7 Windows acceptance criteria. Those criteria remain open until the full backend and external adversarial acceptance suite pass on the dedicated Hyper-V host.
