# ADR-0001: Hyper-V-isolated Linux workers for Windows hosts

- **Status:** Deferred optional platform proposal; not approved for current implementation
- **Date:** 2026-12-26 (scope reaffirmed 2026-12-27)
- **Phase:** Future platform milestone, outside Phase 7 and the current Phase 8 release scope
- **Decision scope:** Possible Windows-hosted execution of the existing Python plugin-worker protocol

> **Deferral notice (2026-12-27):** This ADR is retained as technical research only. The approved first supported isolated-plugin scope is Linux rootless Podman. Windows isolated-plugin execution is unsupported and fail-closed. Do not provision a Hyper-V runner, implement a privileged broker, or treat this ADR as a current release blocker unless a separate future platform milestone is approved.

## Context

The experimental Windows AppContainer + Job Object path already exercises useful primitives: staged input ACLs, low-integrity AppContainer identity, restricted inherited handles, process-tree cleanup, and read-back of CPU, memory and active-process limits. It is still fail-closed.

Two required controls have no demonstrated native implementation in the current design:

1. A hard per-worker ceiling on general process handles.
2. A hard per-worker storage ceiling, including temporary files and output artifacts.

The public `JOBOBJECT_EXTENDED_LIMIT_INFORMATION` structure contains basic job limits, I/O counters and memory fields; it does not define a handle-count limit. `GetProcessHandleCount` retrieves a count, so sampling it is telemetry rather than an atomic allocation limit. Job Object notification limits are notifications, and Microsoft states that processes continue running after those notification thresholds are exceeded. The separate `USERProcessHandleQuota` registry setting concerns USER objects, not the general kernel-handle table. See the Microsoft references below.

The existing NTFS quota investigation also rules out charging AppContainer-created files to the AppContainer package SID: the observed owner is the host token owner. A quota against that SID would therefore be shared with the logged-in Windows account, not isolated per run. A fixed VHDX attached directly by the current unprivileged process is not viable because `AttachVirtualDisk` requires `SE_MANAGE_VOLUME_PRIVILEGE`.

## Decision direction

Do not try to emulate missing kernel enforcement with periodic handle polling, output-directory cleanup, an aggregate user quota, or a dynamically expanding disk.

Prototype an **optional, disposable Hyper-V Linux guest per worker run** on Windows hosts that have a supported Hyper-V installation. Run the existing Linux rootless-Podman worker backend inside that guest. This relocates the plugin process into a Linux kernel where VoxRigor already has live-tested enforcement for file descriptors, process counts, CPU time, memory and bounded tmpfs mounts.

This is a candidate backend, not a claim that Windows execution is now supported. The existing AppContainer backend must keep returning `verified=False` and must not launch plugins.

## Candidate architecture

### 1. One fresh VM per execution

- Start from a pinned, minimal Linux guest image containing the VoxRigor worker runtime and a tested rootless Podman installation.
- Provision one fresh Generation 2 VM for each isolated plugin test. Do not share a guest kernel or a writable guest disk between unrelated runs.
- Use Secure Boot with a supported Linux template where the selected guest image supports it.
- Do not attach a virtual network adapter. Disable convenience integration services that are not required by the worker protocol, especially host folder/file-copy and PowerShell-style guest-management paths.
- Do not use WSL 2 as the VM boundary. Microsoft's WSL security documentation explicitly says WSL is not a security sandbox and that distributions for one Windows user can share a utility VM.

### 2. Hard storage boundary

- Give each VM a **fixed-size, non-differencing VHDX** sized by the host policy. Do not use a dynamic or differencing disk for the worker's writable backing store.
- The broker must reserve the full fixed-disk allocation before VM start, check host-volume free space, and enforce a bounded aggregate reservation across concurrent workers.
- Verify the disk's virtual capacity and actual host allocation before attaching it. A configured size string or a dynamic disk's maximum virtual capacity is not sufficient evidence.
- Inside the guest, keep the worker's `/tmp` and `/output` on separately size-limited tmpfs mounts. Keep the guest root filesystem and Podman storage on the fixed VHDX so an unexpected write elsewhere in the guest cannot grow beyond that disk.
- Return artifacts only through the bounded worker protocol. The host validates declared paths, sizes and digests before publication. No host directory is mounted into the guest.

A fixed VHDX gives the guest a finite virtual disk capacity. It does not, by itself, protect a host volume from unrelated host applications or unlimited concurrent VMs; that is why fixed allocation and host-side reservation are part of the broker contract. The POC must test guest `ENOSPC` while a separate host sentinel file remains writable.

### 3. Process and resource limits

- Keep the existing Linux rootless-Podman enforcement inside the guest: per-process `RLIMIT_NOFILE`, cgroup v2 process/CPU/memory controls, no-network worker configuration, and bounded `/tmp` and `/output` tmpfs mounts.
- Configure the VM with a static memory allocation and a bounded virtual-processor/CPU maximum. The guest cgroup limits remain the worker-level controls; VM limits are an outer ceiling.
- Read back the effective VM settings and guest cgroup/rlimit settings before executing any plugin code.
- Preserve the Linux worker's fail-closed preflight, artifact broker, provenance and cleanup behavior. Do not weaken or fork these controls merely to satisfy the Windows-host launch path.

This changes the execution target: plugins run on Linux, not as Windows processes. A plugin that depends on Windows-only Python wheels, Win32 APIs or Windows-specific behavior is unsupported by this backend and must fail with an explicit platform-compatibility result, never silently fall back to in-process Windows execution.

### 4. Host/guest communication

Use one explicitly registered Hyper-V socket service (`AF_HYPERV` on the host and `AF_VSOCK` in the Linux guest) for bounded, framed worker IPC. Hyper-V sockets avoid the guest network stack, but they are still a host-facing attack surface.

- Register the service during an administrator-controlled install/provisioning step; do not modify the host registry during ordinary unprivileged worker execution.
- Bind/connect only to the exact VM ID and service ID for the active run. Never use VMID wildcards or a listener that accepts every partition.
- Accept one connection per run, enforce strict frame and byte limits, authenticate the VM identity against the host's VM inventory, and expose only the worker protocol. Do not expose a shell, arbitrary command execution, a filesystem server, or a general host API.
- Treat every byte received from the guest as hostile. Validate framing, message type, request IDs, size, digest and artifact paths on the host.
- Keep network adapters absent; HVSock is the narrow host control/data channel, not permission to enable IP networking.

The Hyper-V socket registration and a first connection do not by themselves prove that this IPC design is safe. Host-side VM-ID binding, service permissions, protocol fuzzing, connection lifecycle and denial-of-service limits must be tested in the POC.

### 5. Privileged host broker

Hyper-V VM and VHDX administration requires host privileges and a supported Hyper-V installation. Do not grant those privileges to a plugin or to the guest.

If the POC proceeds, implement a small, separately reviewed Windows broker service with a typed request schema and a narrow operation set:

- create a run-scoped fixed VHDX from an approved image;
- create/configure/start one VM with the exact allowed settings;
- attach only the run's disk and register only the run's approved HVSock endpoint;
- stop/terminate the VM on deadline or cancellation;
- confirm the VM is off, detach and delete its disk, then release the host-space reservation;
- reconcile and clean stale run-owned VMs/disks after broker or host restart.

The broker must not accept arbitrary PowerShell, arbitrary paths, caller-selected VM switches, or general Hyper-V management operations. It needs a restrictive service ACL, authenticated local callers, signed installation/update, structured audit logs, a bounded job queue, and crash-safe run ownership records. A broker compromise would cross the host trust boundary and is a separate high-risk component.

## Alternatives considered

| Option | Decision | Reason |
|---|---|---|
| AppContainer + Job Object only | Keep disabled | Good partial isolation, but no demonstrated general handle ceiling or hard per-run disk quota. |
| Poll `GetProcessHandleCount` and kill at a threshold | Reject | Observation is racy; the worker can allocate between samples. |
| `USERProcessHandleQuota` | Reject | It is a USER-object quota, not a general kernel-handle limit. |
| NTFS quota on the host user | Reject | AppContainer-created files are charged to the host token owner; quota would be shared across runs and ordinary applications. |
| Attach a VHDX directly from an unprivileged process | Reject | `AttachVirtualDisk` requires `SE_MANAGE_VOLUME_PRIVILEGE`; it needs a broker and does not solve the handle limit alone. |
| Windows Sandbox | Not selected | It supports settings such as networking, mapped folders and memory, but it does not supply the missing general handle ceiling or a per-run fixed storage quota. It remains a Windows environment. |
| WSL 2 distribution per run | Reject as a security boundary | Microsoft's WSL security guidance says WSL is not a sandbox and same-user distributions can share a utility VM. |
| Hyper-V VM with Windows guest | Not selected for this slice | It would still need a Windows solution for the general handle ceiling. |
| Hyper-V VM with Linux guest | Preferred POC | Moves execution to the already-tested Linux worker stack and adds a VM boundary plus fixed per-run disk capacity. |

## Preconditions and support constraints

- The Windows host must have a supported Hyper-V edition and hardware/firmware virtualization features. Microsoft documents Windows Pro/Enterprise support for client Hyper-V, SLAT and virtualization extensions; Windows Home is not supported for the Hyper-V role.
- The host must have enough memory and storage for the fixed VHDX allocation plus the VM and normal host workload.
- The feature is optional. On unsupported editions, locked-down corporate endpoints, hosted CI runners without Hyper-V access, or machines without hardware virtualization, this backend is unavailable and must fail closed.
- Use a dedicated self-hosted Windows runner for the POC. Do not assume GitHub-hosted Windows runners expose a usable Hyper-V role or nested virtualization.
- The Hyper-V host/admin, hypervisor, physical host and their administrators remain trusted. This design does not protect against a compromised host or hypervisor escape.

## Proof-of-concept acceptance gates

The implementation issue must not be closed until a real Hyper-V host demonstrates all of the following:

1. A clean Linux guest boots from the pinned image with no virtual NIC and no host folder shares; the guest reports the expected kernel, cgroups v2, rootless Podman and Hyper-V socket support.
2. The host verifies the exact VM ID, Generation 2/Secure Boot configuration, disk size/type, static memory, CPU maximum, absent NICs and disabled convenience integration services before the guest worker starts.
3. A live malicious worker exhausts its configured `RLIMIT_NOFILE` and receives `EMFILE`; the host verifies the enforced limit in the running worker, not only the config file.
4. A live worker fills `/tmp` and `/output` to their limits and receives `ENOSPC`; a separate guest write fills the fixed VHDX and receives `ENOSPC`.
5. During guest-disk exhaustion, a separately created host sentinel remains writable and host free-space/reservation accounting remains within policy under concurrent workers.
6. Guest attempts to reach host files, host loopback, external network and unapproved HVSock services fail. The only permitted host channel is the exact run-bound worker service.
7. A malformed/flooding guest cannot exceed host IPC frame, byte, memory or connection budgets; protocol fuzzing covers truncated, oversized, duplicate, out-of-order and invalid-digest frames.
8. Host cancellation, guest crash, VM power-off failure, broker crash/restart, host restart and stale-disk recovery leave no published partial artifact or unowned live worker.
9. Only host-validated artifacts are published after the VM has stopped and the guest disk has been detached/closed. Concurrent-run tests prove VM, disk, socket and provenance identity cannot cross between runs.
10. The POC runs on a supported self-hosted Windows Hyper-V runner across the declared Linux guest and Python versions. A unit test with mocked Hyper-V cmdlets is not sufficient.

## Implementation boundary

This ADR records a possible future POC direction only. It does **not** implement a Hyper-V backend or establish a production security claim. The former Windows-specific Phase 7 acceptance items have been removed from the approved Linux-first Phase 7 scope and are deferred to a separate optional platform milestone. Keep the production AppContainer backend unregistered and fail-closed. Reopen this proposal only after explicit future platform approval, resource allocation, independent broker review and live acceptance planning.

## References

- Microsoft: [Job Objects](https://learn.microsoft.com/en-us/windows/win32/procthread/job-objects)
- Microsoft: [JOBOBJECT_EXTENDED_LIMIT_INFORMATION](https://learn.microsoft.com/en-us/windows/win32/api/winnt/ns-winnt-jobobject_extended_limit_information)
- Microsoft: [GetProcessHandleCount](https://learn.microsoft.com/en-us/windows/win32/api/processthreadsapi/nf-processthreadsapi-getprocesshandlecount)
- Microsoft: [Job Object notification limits](https://learn.microsoft.com/en-us/windows/win32/api/winnt/ns-winnt-jobobject_notification_limit_information)
- Microsoft: [User Objects](https://learn.microsoft.com/en-us/windows/win32/sysinfo/user-objects)
- Microsoft: [WSL security model](https://github.com/microsoft/WSL/blob/master/doc/docs/technical-documentation/security.md)
- Microsoft: [Hyper-V host requirements](https://learn.microsoft.com/en-us/windows-server/virtualization/hyper-v/host-hardware-requirements)
- Microsoft: [Install Hyper-V on Windows](https://learn.microsoft.com/en-us/windows-server/virtualization/hyper-v/get-started/install-hyper-v)
- Microsoft: [Set-VMMemory](https://learn.microsoft.com/en-us/powershell/module/hyper-v/set-vmmemory)
- Microsoft: [Set-VMProcessor](https://learn.microsoft.com/en-us/powershell/module/hyper-v/set-vmprocessor)
- Microsoft: [New-VHD](https://learn.microsoft.com/en-us/powershell/module/hyper-v/new-vhd)
- Microsoft: [Hyper-V sockets](https://learn.microsoft.com/en-us/windows-server/virtualization/hyper-v/make-integration-service)
- Microsoft: [Windows Sandbox configuration](https://learn.microsoft.com/en-us/windows/security/application-security/application-isolation/windows-sandbox/windows-sandbox-configure-using-wsb-file)
