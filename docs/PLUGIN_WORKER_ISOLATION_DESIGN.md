# Phase 7 — Isolated Plugin Worker Design

**Status:** the bounded IPC protocol, worker bootstrap, host-side Linux supervisor and experimental Linux-only rootless-Podman backend are implemented. The Linux `plugins run-isolated` command runs one selected plugin test through a digest-pinned image. The companion `plugins run-isolated-batch` command runs 2–16 selected tests sequentially, each in a fresh worker, with one parent report and distinct child worker run IDs/provenance records. Neither command imports third-party plugin code in the host or provides an in-process fallback. The live rootless-Podman suite covers host-file/loopback denial, cancellation, forced termination, artifact export, crash/OOM, runtime loss during test execution and artifact export, cleanup failure, a worker that acknowledges shutdown but does not exit, and kernel-enforced process/file/CPU/tmpfs limits. Staged inputs are opened from the original absolute path using descriptor-relative no-follow traversal; artifacts remain private until shutdown acknowledgement, zero worker exit and confirmed host-side teardown. Execution provenance records terminal failures and result/artifact digests; SHA-256 is not a publisher signature. Windows groundwork includes Job Object limits, AppContainer/profile/handle-list launch primitives, staged-runtime ACLs and a host-side supervisor with native probes. The default Windows backend still reports `verified=False` and refuses execution: a hard open-handle ceiling, hard per-run writable Temp/output quota and complete runtime staging remain unresolved. Windows isolated execution is unsupported and fail-closed. The general `voxrigor run --plugin-config ...` path still imports and executes plugins in the VoxRigor process and is not sandboxed. Phase 7 remains open for comprehensive recovery/adversarial acceptance and the Windows isolation gate.

## 1. Security decision

Third-party plugin code must execute outside the trusted VoxRigor host process and inside an operating-system isolation boundary. A Python subprocess by itself is not sufficient: it normally inherits the user's filesystem access, environment, credentials, network access and process privileges.

The host must never import or call a third-party plugin factory when using the isolated execution mode. Plugin discovery may read installed distribution metadata, but all plugin imports, factories, registration callbacks and test execution must occur inside the isolated worker.

**Fail closed:** if the host cannot create and verify a supported isolation boundary, it must refuse isolated plugin execution. It must not silently fall back to an ordinary subprocess or the existing in-process loader.

## 2. Threat model

Assume a plugin may be malicious, compromised, buggy or vulnerable. It may attempt to read host files and secrets, alter project data, access credentials, contact other services, spawn child processes, exhaust memory/CPU/disk, forge results, corrupt IPC, or persist after its test ends.

Assets to protect include the user's home directory and credentials, VoxRigor source and installation, CI secrets, dataset/audio files, model artifacts, project manifests, reports, other processes, network services and the host OS.

Primary goals:

- Keep plugin imports and execution out of the trusted host process.
- Expose only explicitly staged inputs and a per-run output directory.
- Deny host filesystem and network access by default.
- Apply finite wall-clock, CPU, memory, process-count, disk/output and IPC limits.
- Kill the entire worker process tree and remove its ephemeral state after completion, failure or timeout.
- Validate every request and response using versioned schemas; never deserialize Python objects from the worker.
- Preserve auditability: record plugin ID/version, package hash, API version, backend identity, granted capabilities, resource limits and terminal status.

Out of scope for the first isolated-worker implementation: protection from a compromised host kernel/hypervisor, a fully malicious container runtime, CPU side-channel resistance and automatic malware verdicts. Cryptographic publisher signatures are explicitly not required for the operator-managed experimental plugin API 0.1 scope: there is no catalog, remote installer or automatic update channel, and operators select and vet the plugin distribution and immutable worker image. This does not authenticate a publisher; re-open signing, revocation and verification requirements before automated distribution, multi-tenant execution or a stable plugin release.

## 3. Host/worker architecture

~~~text
TRUSTED HOST
  CLI / operator allow-list
       |
  metadata-only discovery + package/hash checks
       |
  capability and input broker
       |
  worker supervisor ---- lifecycle / limits / cancellation
       |
       | versioned JSON messages over bounded stdio
======= OS ISOLATION BOUNDARY ====================================
ISOLATED WORKER
  minimal SDK bootstrap
       |
  import plugin entry point
       |
  register namespaced descriptors
       |
  execute selected tests
       |
  bounded JSON results + staged output artifacts
==================================================================
  host validates response, commits result, cleans worker
~~~

### Host responsibilities

The host owns operator consent, allow-list evaluation, package discovery, capability decisions, path resolution, input staging, worker creation, time/resource enforcement, report/provenance writing and result validation. No live `TestRegistry`, Python callback, host file handle, database connection, authentication token, model object or arbitrary Python object crosses into the worker.

Before launch, the host resolves all paths, rejects symlinks/path escapes, verifies package/distribution hashes where available, prepares read-only input mounts, creates a fresh bounded output directory and constructs a minimal environment. For staged inputs, POSIX hosts preserve the original absolute path until descriptor-relative directory traversal with `O_NOFOLLOW` opens each component; the host does not canonicalize the path before this open. The file open also uses `O_NONBLOCK` so a named pipe cannot hang the host. The opened descriptor must identify a regular file with the declared size, and the host checks device/inode/size/timestamps before and after copying as well as the declared SHA-256. This prevents a path swap to a symlink from redirecting the host-side copy, rejects special files without blocking and rejects a source modified during staging. It passes only the worker executable, plugin distribution reference, validated allow-list entry, protocol version and staged-file manifest.

### Worker responsibilities

The worker imports the selected plugin, creates the SDK registration context, returns validated test descriptors, accepts execution requests for those descriptors and returns bounded results. It cannot add tests after the registration handshake, change the host registry directly or decide its own permissions.

Use a fresh worker per plugin per run initially. Do not reuse a worker across different plugins, projects or users; process reuse increases state leakage and makes cleanup less reliable.

## 4. IPC contract

Use newline-delimited UTF-8 JSON over the worker's standard input/output pipes. Standard output is reserved for protocol frames; diagnostic logs go to bounded standard error. The host and worker validate every frame against a versioned schema and reject unknown message types, duplicate/invalid request IDs, oversized frames, malformed JSON, unexpected fields, invalid statuses and invalid artifact references.

Minimum message families:

- `hello`: protocol version, worker build and plugin API version.
- `describe`: request plugin metadata and its registered test descriptors.
- `execute`: request ID, selected test ID, a filtered project context, staged input references and output quota.
- `result`: request ID, test descriptor ID, constrained result status, measurements, limitations and worker-generated artifact references.
- `cancel` / `shutdown`: cooperative cancellation followed by host-enforced termination if the worker does not exit.

JSON is data only. Never use `pickle`, `dill`, `cloudpickle`, Python object serialization, arbitrary import paths supplied by the plugin, or executable expressions in IPC. Bound both request and response sizes; cap log output and truncate/redact it before storing.

Worker responses are untrusted claims. The host re-validates result models, IDs, units, measurement types, artifact paths, file sizes and hashes before incorporating them into a report. A plugin cannot self-assert that a security check passed unless the host independently validates the evidence.

## 4A. Implemented protocol foundation (not a worker)

The repository now contains a versioned, bounded protocol foundation in `src/voxrigor/plugin_worker/protocol.py`. It currently defines the message types `hello`, `describe`, `description`, `execute`, `result`, `failure`, `cancel`, `cancelled`, `shutdown` and `shutdown_ack`, with strict literal discriminators and a version handshake tied to the host's supported plugin API.

The codec uses LF-terminated UTF-8 JSON frames with a 1 MiB maximum. It rejects malformed UTF-8, duplicate object keys, non-standard JSON constants, CRLF/truncated/oversized frames, unknown message kinds and unexpected fields. The Pydantic models enforce resource-limit ranges, namespaced test identifiers, opaque staged-input IDs, content hashes, safe display names, bounded scalar measurements and immutable sequence fields after parsing. It does not use pickle or Python object serialization.

The protocol carries opaque staged-input references rather than host filesystem paths. A Linux-specific worker bootstrap now loads the plugin only after the isolated container starts, validates the plugin registration, executes one selected namespaced test, returns bounded scalar measurements and shuts down after the host acknowledgement. The host copies each approved input to a private temporary staging directory, verifies size and SHA-256, mounts it read-only, validates the worker's returned IDs/accounting, enforces a wall-clock deadline and removes the container and staging directory.

A fail-closed backend contract exists in `src/voxrigor/plugin_worker/isolation.py`. The concrete `RootlessPodmanBackend` in `podman.py` requires native Linux, a non-root host user, rootless Podman, seccomp and cgroups v2, plus an immutable worker image. Before execution it inspects the created container and verifies the read-only root, private user/PID/IPC/network namespaces, dropped capabilities, no-new-privileges, no devices, minimal environment, exact read-only staged binds, bounded memory-plus-swap, CPU rate, process and file limits, bounded tmpfs and disabled persistent logs. Its preflight performs an in-container probe of effective UID, seccomp mode, effective capabilities, network interfaces, cgroup limits and root-filesystem writability.

The host protocol queue is bounded to one unconsumed frame, stderr retention is capped, and worker/container cleanup errors are surfaced. The backend rejects network, microphone and general host-filesystem grants. `/output` remains read-only by default; the Phase 7 artifact-broker implementation requires an explicit `filesystem.write` grant and host-selected destination, validates manifest paths and content hashes inside the worker, and revalidates copied regular files on the host, stages them privately, and publishes them only after the worker exits successfully and host-confirmed container/process/reader cleanup completes. The artifact bundle remains rollback-capable until both the published-artifact provenance update and terminal success record are committed; either provenance-write failure removes the staged or renamed artifact directory. Cleanup or rollback failure is surfaced and retained in the failed-run diagnostics. This implementation is on PR #26 and has passed its dedicated live rootless-Podman artifact-export acceptance test. The general `voxrigor run --plugin-config` command still uses the in-process loader. The `voxrigor plugins run-isolated` command exposes the API for one selected plugin test on native Linux. The companion `voxrigor plugins run-isolated-batch` command runs 2–16 selected test IDs sequentially, using a fresh worker and a separate provenance record for each. Its aggregate `RunReport` uses a new parent run ID and links each result row to its child worker run ID, provenance digest, backend controls and published-artifact digests. A terminal worker failure becomes a host-created `execution_error` placeholder; later tests are still attempted and the CLI exits non-zero after writing the report. Each successful worker's artifact transaction is independent, so a later batch failure does not roll back artifacts from an earlier successful worker. For single-test mode, the command maps the host-validated worker descriptor/result and host-generated provenance into the standard `RunReport` model and writes `report.json`/`report.html` through the common atomic report writer, reusing the worker provenance run ID and lifecycle timestamps and recording the provenance digest and published artifact digests as report evidence.

`tests/test_plugin_worker_protocol.py`, `tests/test_plugin_worker_podman.py` and `tests/test_plugin_worker_podman_runtime.py` cover the protocol, command construction, container-inspect policy, staging, lifecycle and supervisor response validation using unit/fake-process tests. `tests/test_plugin_worker_podman_integration.py` adds opt-in real-runtime tests for host sentinel/host-loopback denial, cooperative cancellation, forced termination of a non-cooperative plugin and container removal. The dedicated workflow builds the worker image and runs all three probes using rootless Podman; the current Linux runtime gate passes.

This remains an experimental Linux backend, not a stable production sandbox guarantee. A successful probe covers a narrow set of controls; it does not replace broader adversarial review. The first output-artifact broker is implemented and has passed its dedicated live rootless-Podman artifact-export gate. The first Linux failure-diagnostic slice now distinguishes OOM kills, non-zero worker crashes, and lost containers/runtimes; dedicated real rootless-Podman probes cover these paths, and cleanup failures have a distinct host-visible error with unit coverage. Additional live adversarial probes exercise the kernel-enforced open-file ceiling (`EMFILE`), cgroup process ceiling (`EAGAIN` with child termination/reaping), and CPU-time limit (worker termination and provenance classification). New storage probes also fill the per-worker `/tmp` and explicitly granted `/output` tmpfs mounts to `ENOSPC`, then remove the probe files and verify no artifact is published. Windows AppContainer/Job Object execution, comprehensive recovery across supported backends and any future integration into the general `voxrigor run` command remain open. The separate isolated batch command does not change the unsandboxed in-process behavior of that general command. Publisher signatures are deferred for experimental API 0.1 and must be re-evaluated before automated distribution or stable release. The isolated CLI supports both one-test execution and a separate sequential batch command; batch mode writes a parent `RunReport` linked to one provenance record per child worker. Cooperative cancellation is implemented and exercised against the real Linux worker.

## 5. Capability model and data brokering

Permission labels remain declarations and operator-consent metadata until the broker and isolation backend enforce them. A grant alone must never map to broad access to the user's home directory, project root, devices or network.

| Existing label | Initial worker mapping |
|---|---|
| `audio.read` | Read-only staged audio inputs explicitly listed for this test. No microphone, ambient capture or arbitrary audio-device access. |
| `filesystem.read` | Read-only staged files/directories selected by the host. No general host filesystem access. |
| `filesystem.write` | Experimental only: requires an explicit host destination, enables only the bounded `/output` tmpfs, and exports only declared artifacts after worker-side and host-side validation. The broker is on PR #26 and passed its live Podman artifact-export acceptance gate; this does not constitute a production sandbox guarantee. |
| `model.load` | Read-only staged model artifacts explicitly selected by the host. Model format/runtime policy remains separate; loading arbitrary model code is not made safe by this label. |
| `network.loopback` | **Not supported in the first isolated-worker slice.** Default network access is disabled. Add a brokered, destination-allowlisted network capability only after its own design and tests. |

If a plugin requires a permission that the selected backend cannot enforce, the host refuses to run it in isolated mode. Do not silently drop the permission or widen another capability to compensate.

Staged inputs must be content-addressed and read-only inside the worker. Do not mount the user's full project directory, home directory, SSH/config directories, credential stores, runtime sockets or host devices. Output files remain in a quota-limited scratch area and are copied into the report store only after host-side validation.

## 6. Platform isolation backends

The worker protocol is platform-neutral; the isolation enforcement is not. Each backend must be independently implemented, preflighted and adversarially tested. The existence of a backend class or a successful process launch is not evidence that isolation is active.

### Linux candidate: rootless OCI worker

The initial implementation uses rootless Podman on native Linux with an immutable worker image digest (or a local immutable image ID for CI-built images). It requires a non-root host user, rootless Podman, cgroups v2 and seccomp. Container creation applies a private user/PID/IPC/network namespace, read-only root filesystem, dropped capabilities, `no-new-privileges`, no devices, minimal environment, read-only staged-input mounts, finite memory and memory-plus-swap limits, CPU rate and time limits, process/file limits, bounded ephemeral tmpfs and no persistent container log driver. The backend inspects the created container before starting the worker and runs an in-container probe for effective UID, seccomp, capabilities, no-network interfaces, cgroup limits and rootfs write denial.

A dedicated GitHub Actions workflow installs Podman on a Linux runner, builds an offline worker image from the repository Containerfile with a digest-pinned Python base, then runs the real preflight and example plugin boundary probe. The normal six-job Python matrix still provides portable unit and fake-process coverage; it does not substitute for this real-runtime workflow. Treat the backend as experimental until that dedicated run and further adversarial probes pass.

Never use `--privileged`, mount the host root or home directory, mount `/var/run/docker.sock` or another runtime socket into the worker, inherit host credentials, or launch through an unverified rootful daemon. Rootless OCI containers still share the host kernel and are not equivalent to a hypervisor-isolated VM. Higher-risk deployments may require a microVM/VM backend and separate review.

### Windows candidate: AppContainer plus Job Object

Use a dedicated low-integrity AppContainer identity with explicit capability ACLs, a minimal staged runtime/package directory, a restricted environment and an explicit inherited-handle list containing only IPC pipes. Do not grant network capabilities in the initial backend. Apply a Windows Job Object to the worker tree with kill-on-job-close, active-process limits and CPU/memory limits.

AppContainer setup must establish and verify the worker's AppContainer SID, low integrity, filesystem/registry ACLs, network restrictions and inherited handles. Microsoft documents that Win32 app isolation is based on AppContainer and least-privilege capabilities; packaging and file-access requirements must be tested for the Python runtime and each plugin wheel. If these restrictions cannot be established reliably for the current host, refuse isolated execution rather than running the plugin as a normal user process.

**Current implementation boundary:** `windows_job.py` implements the Job Object resource-control primitive: job-wide user-mode CPU-time, committed-memory and active-process limits, kernel readback, process-membership checks and kill-on-close. `windows_appcontainer.py` manages the AppContainer profile/SID and prepares zero-optional-capability `SECURITY_CAPABILITIES` plus a `HANDLE_LIST` containing only unique inheritable pipe handles. `windows_process.py` owns three anonymous stdio pipes, removes inheritability from the parent endpoints, passes only child endpoints through the explicit handle list, supplies an explicit environment block with AppContainer profile paths resolved by `GetAppContainerFolderPath`, and calls `CreateProcessW` with `CREATE_SUSPENDED`. It assigns the child to the Job Object and reads back its AppContainer membership, exact profile SID and Low Integrity RID before calling `ResumeThread`; launch failure cleanup terminates or closes the Job Object and reports cleanup failures.

`windows_staging.py` now adds a host-side ACL/staging primitive. It creates a private root under the OS-resolved profile data folder; grants the package SID traverse-only access to that root, read/execute access to a staged Python runtime and opaque inputs, and modify access only to the run's output directory; creates an AppContainer-writable Temp directory; rejects symlinks/reparse points; copies staged inputs only after size/SHA-256 verification; and prepares a host-selected worker environment with `PYTHONHOME`, input and output directory variables. Runtime staging copies the base interpreter, standard library, installed site-packages, VoxRigor source and the selected plugin module without importing the plugin in the host, and filters the `voxrigor.plugins` entry-point group to the selected plugin. `worker_main.py` now accepts the host-selected input/output roots while retaining the Linux `/inputs` and `/output` defaults.

This is still not a complete Windows isolation backend. Native Windows-runner probes verify that the package SID can read/execute the staged runtime and opaque inputs, write to the designated output directory, cannot modify runtime/input files, cannot read a host-only sentinel or an HKCU registry sentinel, cannot connect to a host loopback listener, and cannot leave a child process running after the Job Object is closed. These probes pass in the Python 3.11–3.13 Windows CI matrix.

`windows_supervisor.py` now implements host-side bounded pipe framing, capped stderr collection, protocol hello/description/execute/shutdown orchestration, identity and permission checks, sample-accounting reconciliation, cancellation grace handling, and host-authored provenance lifecycle updates. Protocol tests exercise success and rejection paths with a test-only complete backend and fake session. The production `WindowsAppContainerBackend.preflight` intentionally reports `verified=False` and lists missing required controls; the default supervisor therefore fails before runtime/input copying or process launch. Its host-side deadline starts before runtime staging and launch, it validates request IDs on both worker results and failure frames, and it cleans the staging tree if provenance reservation fails. The Windows process launcher stamps `VOXRIGOR_WINDOWS_JOB_LIMITS_VERIFIED` only after kernel readback matches policy; callers cannot override this reserved environment entry. The supervisor is not registered or routed through the CLI, and it rejects artifact responses until a hard output quota and artifact broker exist.

On Windows, the launcher now reads back the Job Object CPU, memory, active-process and kill-on-close settings before setting the reserved host-only `VOXRIGOR_WINDOWS_JOB_LIMITS_VERIFIED` environment marker. The worker bootstrap checks for that marker and then deliberately refuses execution because a kernel-enforced open-handle ceiling and hard per-run writable Temp/output quota remain unavailable. Linux continues to use POSIX `resource.setrlimit` for CPU and open-file ceilings; this Windows guard is defense in depth, not a usable backend. Runtime staging also copies installed site-packages broadly rather than resolving a minimal, signed dependency closure. The Job Object does not provide a kernel-enforced open-handle ceiling, and a hard per-run output-disk quota is not implemented. The native ownership probe confirms that AppContainer-created output files are owned by the host token owner rather than the package SID, and the package SID is not owner-eligible in the worker token. NTFS per-user quotas therefore do not provide a per-run boundary for the current token design. A fixed-size VHDX requires privileged attachment and would need a separate host broker. See [Windows resource-limit feasibility assessment](WINDOWS_RESOURCE_LIMITS.md). No Windows backend is registered; its default preflight refuses before runtime/input copying or process launch, and Windows isolated plugin execution remains unsupported and must continue to fail closed.

#### Candidate successor: one disposable Hyper-V Linux guest per run

The preferred next proof of concept is a separate Hyper-V VM for each worker run, booting a pinned Linux guest image and running the existing rootless-Podman worker inside it. This is a proposed Windows-host backend, not an enabled or validated implementation. The detailed decision and gates are in [ADR-0001](decisions/ADR-0001-hyperv-linux-worker.md).

This route intentionally executes plugins on Linux rather than as Windows processes. It reuses the tested Linux `RLIMIT_NOFILE`, cgroup v2 and size-limited tmpfs enforcement inside a separate guest kernel, with a fixed-size per-run VHDX as the guest's bounded writable backing store. VM CPU and memory are outer ceilings. The guest has no virtual NIC, no host folder shares, and no convenience guest-file-copy/PowerShell integration. Only one strictly framed, size-bounded Hyper-V socket (`AF_HYPERV` host / `AF_VSOCK` guest) is exposed for the worker protocol; the host must bind to the exact VM ID and must not accept wildcard partitions.

This approach requires a supported Hyper-V host, administrator-controlled provisioning, a minimal privileged broker, a dedicated self-hosted Windows proof-of-concept runner, and a broker/guest security review. It is not suitable for Windows Home or hosts without hardware virtualization/Hyper-V. WSL 2 distributions are explicitly not accepted as the security boundary because Microsoft's WSL security model says WSL is not a sandbox and same-user distributions can share a utility VM. Windows Sandbox is not selected because its documented configuration controls networking, mapped folders, and memory but does not address the general handle limit or a hard per-run storage quota.

The current AppContainer + Job Object backend remains unregistered and fail-closed. The Hyper-V direction must pass every live gate in ADR-0001 before it can replace or supplement that guard.

### Unsupported platforms

Do not advertise isolated plugin support on macOS or another platform until it has a dedicated backend and the same security acceptance suite. Lack of an isolation backend must not trigger an in-process fallback.

## 7. Resource and lifecycle enforcement

Every backend must enforce finite limits for wall-clock duration, CPU consumption, memory, process count, open files/handles, scratch-disk use, output artifact size, IPC frame size and log volume. Defaults and maxima must be configurable and documented, but unlimited values are not permitted in isolated mode.

Lifecycle:

1. preflight backend and verify enforced controls;
2. create a unique scratch/work directory and stage only approved inputs;
3. start a fresh isolated worker and establish the versioned handshake;
4. validate the plugin metadata and test descriptors;
5. execute only the selected test IDs;
6. validate returned results and copy approved artifacts;
7. terminate the worker and every child process;
8. remove scratch state and emit a final provenance record.

On operator cancellation, the host sends a request tied to the active execution ID. The worker reader sets the test's cancellation token; the host accepts only a matching cancellation acknowledgement and discards results racing with cancellation or the wall-clock deadline. If a plugin ignores the token, the host waits a bounded grace period, then terminates and removes the isolated container. Real rootless-Podman probes exercise both cooperative and forced paths.

The initial Linux recovery slice now classifies container-reported OOM kills, non-zero worker exits, and missing/unavailable containers/runtimes. Real rootless-Podman probes exercise abrupt process exit, cgroup OOM and external container removal; this follow-on adds real probes for host wall-clock timeout and an injected container-removal failure. The worker session remains retryable after a cleanup error, and unit coverage verifies that a transient removal failure can be retried successfully. These new live probes must pass before they are treated as validated acceptance evidence. Comprehensive recovery from every crash, timeout, OOM, runtime-loss and cleanup-failure scenario across supported isolation backends remains an open acceptance gate. The required outcome is to terminate the entire worker process tree, clean up, and report a non-success execution state without committing partial results.

## 8. Migration from the current in-process SDK

The current `0.1` SDK loader and normal `--plugin-config` CLI path still import and execute third-party Python code inside the host process. They do **not** imply isolation, least privilege or capability enforcement.

The separate `execute_isolated_plugin_test` API uses the Linux rootless-Podman backend directly and fails closed when preflight or requested capabilities are unsupported. It requires the caller to provide a new absolute `provenance_path`; there is no implicit fallback or silent provenance disablement. The API is exposed through `voxrigor plugins run-isolated` for one selected plugin test. The CLI maps only the host-validated descriptor/result and companion provenance into the standard `RunReport` schema, then writes JSON/HTML reports; it does not execute the plugin in the host and does not support every SDK permission. Keep the in-process path explicitly labeled as trusted-code-only. Do not silently fall back from the isolated API to ordinary subprocess or in-process execution. Do not describe the Linux backend as production-ready until real runtime and adversarial acceptance gates pass.

## 9. Security acceptance tests

Before isolated execution is considered implemented, CI and backend-specific integration tests must demonstrate:

- the worker process is outside the host process and uses the expected restricted identity;
- a sentinel file outside staged mounts cannot be read or modified;
- read-only input mounts cannot be modified;
- output writes are confined to the quota-limited per-run directory;
- network access is denied, including loopback, for the first backend;
- environment variables and handles containing host secrets are not inherited;
- microphone/audio-device and unrelated host device access are denied;
- process, CPU, memory, wall-time, file-handle and output limits are enforced;
- spawned child processes are terminated with the worker;
- malformed/oversized IPC and forged result IDs are rejected;
- plugin crash, timeout, cancellation, OOM and backend loss leave no partial registry update or unvalidated report result;
- a missing/unhealthy backend fails closed without executing plugin code in the host;
- scratch files, mounts, containers and Job Objects are cleaned up even after failure.

Tests must verify enforcement from outside the worker (host-side probes and OS identity/ACL checks), not merely assert that launch arguments were constructed.

## 10. Host-generated execution provenance

Every call to `execute_isolated_plugin_test` requires a caller-selected absolute path for its worker execution record. The host reserves the path exclusively and writes an initial `started` record before permission validation or worker launch. As the run proceeds, the host atomically replaces that record with updated, versioned metadata only when the on-disk record still matches the expected previous SHA-256 digest. A terminal record distinguishes `succeeded`, `failed`, `cancelled` and `timed_out`; it records the failure stage and exception class without copying worker stderr or arbitrary exception text. If the host process terminates abruptly, the last durable state remains `started`, signalling an incomplete run rather than a successful one.

The record captures UTC lifecycle timestamps, framework and host runtime details, backend identity/version and verified controls, the immutable worker image reference, a digest of the ephemeral container ID, plugin/test metadata, the exact granted permission labels and resource policy, staged-input identifiers and hashes, worker/protocol/API versions, a digest of the host-validated result, declared and host-published artifact references, and an exit code where available. It deliberately excludes host source paths, credentials, raw audio, biometric data and worker stderr.

A SHA-256 digest covers the canonical JSON record (excluding the digest field itself). The loader verifies this digest and the schema/lifecycle constraints. The writer creates the initial file exclusively and uses same-directory temporary files plus atomic replacement for updates. Each update supplies the prior digest so a stale host write or pre-existing file modification is rejected instead of silently overwritten. The digest provides corruption/tamper detection only: an actor able to rewrite the file can recompute it. It is **not** a cryptographic signature, trusted timestamp, signed package provenance or proof that the backend's claims are truthful. Publisher signatures are explicitly deferred for experimental API 0.1 under the operator-managed distribution threat model; the decision and re-evaluation triggers are recorded in `docs/THREAT_MODEL.md`.

Unit tests verify schema/lifecycle rules, exclusive creation, atomic updates, digest verification, tamper detection and unsafe-path rejection. Worker supervisor tests verify success, preflight/description failures, cancellation and cancellation races; the live rootless-Podman workflow verifies provenance for successful execution, artifact publication, cancellation, process crash, cgroup OOM and external runtime loss.

## 11. References and design rationale

- [Python PEP 551 — Security transparency in the Python runtime](https://peps.python.org/pep-0551/) is an informational, withdrawn PEP. Its guidance explicitly cautions against trying to sandbox arbitrary code inside the Python runtime and points toward running Python inside an externally sandboxed environment. This is design guidance, not a current normative standard.
- [Microsoft — Windows 11 application isolation](https://learn.microsoft.com/en-us/windows/security/book/application-security-application-isolation) describes Win32 isolation based on AppContainer, low integrity and explicit resource capabilities.
- [Microsoft — AppContainer isolation](https://learn.microsoft.com/en-us/windows/win32/secauthz/appcontainer-isolation) describes file, network and process isolation controls.
- [Microsoft — Launch an AppContainer](https://learn.microsoft.com/en-us/windows/win32/secauthz/implementing-an-appcontainer) documents the `SECURITY_CAPABILITIES` process attribute and `STARTUPINFOEX` launch flow.
- [Microsoft — Handle inheritance](https://learn.microsoft.com/en-us/windows/win32/procthread/inheritance) documents explicit inherited-handle lists and their requirements.
- [Microsoft — Job Objects](https://learn.microsoft.com/en-us/windows/win32/procthread/job-objects) and [JOBOBJECT_BASIC_LIMIT_INFORMATION](https://learn.microsoft.com/en-us/windows/win32/api/winnt/ns-winnt-jobobject_basic_limit_information) describe process-tree lifetime and resource-limit controls.
- [Docker — Rootless mode](https://docs.docker.com/engine/security/rootless/) describes running both the daemon and containers as a non-root user in a user namespace.
- [Docker — Seccomp security profiles](https://docs.docker.com/engine/security/seccomp) describes syscall filtering as a kernel-enforced container control.

These references inform candidate backends. They do not establish that VoxRigor has implemented or verified any of these controls.