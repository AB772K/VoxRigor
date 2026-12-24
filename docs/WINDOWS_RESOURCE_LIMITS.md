# Windows worker resource-limit feasibility assessment

**Assessment date:** 2026-12-24  
**Scope:** Open-handle ceilings and per-run writable-storage ceilings for the experimental AppContainer + Job Object worker.

## Decision

Do not enable Windows plugin execution with the current user-mode backend. The existing AppContainer and Job Object primitives enforce several important controls, but neither the process-handle ceiling nor a per-run hard writable-storage limit is currently demonstrated. A sampled threshold or an aggregate user quota is not an acceptable substitute for a hard per-run limit.

The native Windows probe added with this assessment verifies file ownership and package-SID owner eligibility on Windows runners using Python 3.11, 3.12 and 3.13. It confirms that a file created by the AppContainer worker is owned by the host token's default owner SID, not by the AppContainer package SID. It also checks that the package SID is not an owner-eligible group in the worker's `TokenGroups` list.

## Worker bootstrap guard

The Windows process launcher now reads back the configured Job Object CPU-time, memory, active-process and kill-on-close settings and compares them with the requested worker policy before process creation. Only after that readback succeeds does it add the reserved `VOXRIGOR_WINDOWS_JOB_LIMITS_VERIFIED=1` environment entry; caller-provided overrides of that name are rejected.

The worker bootstrap requires this host-stamped marker, then still refuses to load a plugin because the current boundary has no kernel-enforced open-handle ceiling and no hard per-run writable Temp/output quota. The marker attests only to the Job Object controls that were read back. It does not attest to the missing limits, change the backend's `verified=False` preflight, or enable Windows execution. Linux continues to apply its POSIX `resource.setrlimit` limits.

## Open handles

The current Windows Job Object implementation can query and enforce the limits represented by its configured job structures: CPU time, memory and active-process count, plus kill-on-job-close. The documented `JOBOBJECT_EXTENDED_LIMIT_INFORMATION` contains basic limits, I/O counters and memory fields; it has no open-handle-count limit. The I/O counters are accounting information, not a handle ceiling.

`GetProcessHandleCount` is an observation API. It reports the number of handles currently open in one process; it does not set or enforce a limit. Polling it and terminating a process after a threshold is crossed would leave a race in which the worker can open more handles between samples. That can be useful as telemetry or an emergency tripwire, but must not be reported as an enforced `open_file_limit`.

**Decision:** keep `open_file_limit` in the missing-controls list. Do not mark it satisfied by periodic sampling.

## Per-run writable storage

### NTFS per-user quotas

NTFS hard quotas can deny further allocations after the quota charged to a file owner's SID reaches its configured limit. The charge is based on the SID that owns the file, not the SID in an arbitrary access-control ACE.

The native AppContainer probe compares three values for a file created in the worker's output directory:

1. The file's actual owner SID, obtained from its NTFS security descriptor.
2. The current host process token's default owner SID.
3. The AppContainer package SID.

On all three Windows CI Python versions, the file owner equals the host token owner and differs from the package SID. The probe also inspects the worker token's `TokenGroups` and confirms that the package SID is either absent or lacks `SE_GROUP_OWNER`. Windows only permits a token's default owner to be the token user or an eligible group SID; a group must carry `SE_GROUP_OWNER` and must not be deny-only.

Consequently, an ordinary per-user NTFS quota would charge AppContainer-created files to the logged-in Windows account. It would be shared by that account's other VoxRigor runs and ordinary applications, rather than isolated per worker. The package SID cannot be substituted as the token owner with the current AppContainer token.

The quota controller is volume-scoped. Setting volume quota state or per-user entries requires write access to the volume's quota configuration; initialization in read/write mode can fail with access denied. A user-level worker must not assume it can configure this state safely.

**Decision:** do not use the host account's NTFS quota as the per-run output limit. A future quota-backed design would need a separately provisioned, distinct file-owner SID for each worker (for example, a broker-managed worker identity) and a privileged host component to configure/enforce the corresponding volume quota. That identity broker is not implemented.

### Bounded virtual disk

A fixed-capacity VHD/VHDX can provide a separate filesystem with a finite virtual capacity. It is a possible storage-isolation boundary, but attaching a virtual disk with `AttachVirtualDisk` requires `SE_MANAGE_VOLUME_PRIVILEGE`. The current AppContainer worker and normal unprivileged host path do not have that privilege.

**Decision:** consider a fixed-size per-run virtual disk only behind a separately reviewed privileged host service. The service would need to create/attach the disk, apply a restrictive descriptor, expose only the mounted run volume to the worker, verify its effective capacity and cleanup/detach it after the Job Object stops. A dynamic disk alone should not be treated as a reservation of host backing storage; host-volume exhaustion and cleanup need separate controls. None of this is implemented or accepted.

## Required gates before Windows execution can be enabled

- A kernel-enforced open-handle ceiling, or a reviewed stronger worker boundary that enforces an equivalent limit. Sampling `GetProcessHandleCount` is insufficient.
- A genuinely per-run hard storage limit, proven by an external probe that attempts to exceed the configured capacity and observes a filesystem allocation failure while the host volume remains protected.
- A reviewed provisioning/privilege model for any identity or VHD broker. The worker itself must not receive volume-management or account-management privileges.
- External tests for concurrent workers, quota exhaustion, cleanup after crash/timeout, backing-volume exhaustion, detach failure and stale mount recovery.
- Preflight readback proving the effective controls before a worker process is resumed.

Until these gates pass, `WindowsAppContainerBackend.preflight` must continue to return `verified=False`, Windows execution must remain unregistered, and filesystem-write/artifact export must remain rejected.

## Native probe coverage

`tests/test_plugin_worker_windows_staging.py::test_native_appcontainer_acl_allows_only_staged_inputs_and_output` creates a file from within the AppContainer and queries its owner SID from the host. It compares that SID to the host token owner and the package SID, then queries the worker token's group SIDs and checks the package SID's owner eligibility. The test runs in the Windows CI matrix on Python 3.11, 3.12 and 3.13.

This test establishes the observed ownership behavior on the supported CI runners; it is not a substitute for the remaining per-run quota implementation or the broader adversarial acceptance suite.

## Microsoft references

- [Job Objects](https://learn.microsoft.com/en-us/windows/win32/procthread/job-objects)
- [JOBOBJECT_EXTENDED_LIMIT_INFORMATION](https://learn.microsoft.com/en-us/windows/win32/api/winnt/ns-winnt-jobobject_extended_limit_information)
- [GetProcessHandleCount](https://learn.microsoft.com/en-us/windows/win32/api/processthreadsapi/nf-processthreadsapi-getprocesshandlecount)
- [Disk Quota Limits](https://learn.microsoft.com/en-us/windows/win32/fileio/disk-quota-limits)
- [IDiskQuotaControl::Initialize](https://learn.microsoft.com/en-us/windows/win32/api/dskquota/nf-dskquota-idiskquotacontrol-initialize)
- [Owner of a New Object](https://learn.microsoft.com/en-us/windows/win32/secauthz/owner-of-a-new-object)
- [TOKEN_OWNER](https://learn.microsoft.com/en-us/windows/win32/api/winnt/ns-winnt-token_owner)
- [TOKEN_GROUPS](https://learn.microsoft.com/en-us/windows/win32/api/winnt/ns-winnt-token_groups)
- [AttachVirtualDisk](https://learn.microsoft.com/en-us/windows/win32/api/virtdisk/nf-virtdisk-attachvirtualdisk)
