# Phase 7 Acceptance Criteria

## First plugin contract slice

- [x] Define an experimental, versioned plugin API contract and strict metadata model.
- [x] Discover installed voxrigor.plugins entry points without importing their modules.
- [x] Add a separate versioned explicit allow-list; project manifests do not silently enable plugins.
- [x] Validate installed plugin IDs and permission declarations without executing plugin code.
- [x] Require matching installed/configured/metadata plugin IDs and API version.
- [x] Require exact declared/granted permission-set matching, while documenting that labels are not an OS sandbox.
- [x] Restrict contributed test IDs to the plugin's namespace and validate test descriptors.
- [x] Stage all enabled plugins before atomically updating the live test registry.
- [x] Add CLI commands for metadata-only discovery/configuration validation and explicit run-time plugin loading.
- [x] Add synthetic tests for discovery, config/schema validation, permission failures, namespace checks, duplicate IDs, atomicity and CLI integration.
- [x] Document the security boundary: loaded Python plugins execute in-process with the current user's OS privileges.

## Remaining Phase 7 gates

- [x] Add an independently installable example plugin package and test it from a clean wheel install.
- [x] Define experimental/stable plugin API versioning and deprecation rules; add a contract test proving exact API-version acceptance and rejection.
- [x] Implement the versioned, bounded JSONL IPC foundation with strict message discriminators, version handshake, duplicate-key/malformed-frame rejection, opaque staged-input references and namespaced test/result validation.
- [x] Implement a fail-closed isolation-backend preflight contract and tests for missing/unverified backends, identity mismatches, missing controls and unsupported access. Tests use a fake backend and do not claim real OS enforcement.
- [x] Implement an experimental Linux-only rootless-Podman backend with immutable image selection, rootless/seccomp/cgroups-v2 preflight, container inspection, private namespaces, no-network policy, read-only root and staged-input mounts, bounded resources, and an explicit host-side worker supervisor.
- [x] Pass the dedicated real rootless-Podman integration workflow on a supported Linux runner; externally verify effective identity, seccomp, capabilities, cgroup limits, swap ceiling, host-file denial, host-loopback isolation and cleanup. The workflow also runs live cooperative-cancellation and non-cooperative forced-termination probes and verifies container cleanup.
- [x] Implement a native Windows Job Object resource-control primitive and verify configured job-wide CPU-time, memory and active-process limits by querying them back from the kernel; verify process membership and kill-on-job-close on Windows CI. This is only a resource-control building block, not a Windows isolation backend.
- [x] Implement AppContainer profile/SID lifecycle management and prepare a zero-optional-capability `SECURITY_CAPABILITIES` attribute list for `STARTUPINFOEX`; verify create/reuse, SID lifetime, cleanup and native API behavior with mocked tests and Windows CI. This does not create or launch a process and is not a Windows isolation backend.
- [x] Prepare `PROC_THREAD_ATTRIBUTE_HANDLE_LIST` alongside AppContainer security capabilities; reject empty, duplicate, invalid, non-inheritable and non-pipe handles. Verify the native attribute-list structure with mocked API tests and an actual inheritable anonymous pipe on Windows CI. This prepares an allowlist but does not launch a worker or create the pipe broker.
- [x] Implement the first native Windows AppContainer process-launch slice: create only three standard pipes, clear inheritance on host pipe ends, build a minimal staged Python runtime, grant its private tree read/execute access to the AppContainer SID, launch suspended with a sanitized environment, assign the process to a verified Job Object before resume, and verify the worker token SID plus low integrity. A real Windows probe verifies host-sentinel and loopback denial and confirms Job Object close kills a spawned descendant. This is not yet the complete plugin-worker backend; plugin/dependency brokering, protocol lifecycle, registry-specific checks, output brokering and an open-handle ceiling remain open.
- [ ] Implement the complete Windows isolation backend (AppContainer plus Job Object or a separately reviewed stronger boundary) and prove restricted identity, filesystem/registry ACLs, inherited handles, staged runtime access, resource limits and child-process cleanup with external probes.
- [x] Implement the first host/worker lifecycle slice: staged-input brokering, version handshake, plugin description, one selected test execution, bounded scalar result validation, wall-clock supervision, shutdown acknowledgement and container/process cleanup.
- [x] Implement cooperative cancellation through `TestContext.cancellation`, matching worker acknowledgement, result-discard rules for cancellation/deadline races, and host-enforced container termination after a bounded grace period when a plugin ignores cancellation. Unit tests and real rootless-Podman probes cover both paths and cleanup.
- [x] Implement and validate host-validated output-artifact brokering: explicit `filesystem.write` grant and host destination, bounded writable tmpfs, declared-file manifest, worker-side path/type/size/hash checks, host-side revalidation, and atomic publication only after clean worker shutdown. The dedicated real rootless-Podman artifact-export workflow and six-environment Python matrix pass on PR #26's accepted branch head.
- [ ] Add auditable execution provenance for isolated-worker runs.
- [x] Implement and validate the first Linux rootless-Podman worker failure-diagnostic slice: classify container-reported OOM kills, non-zero worker exits, and missing/unavailable containers or Podman runtime; surface cleanup failures distinctly; add unit tests for classification and cleanup; and pass real rootless-Podman probes for abrupt worker exit, cgroup OOM and external container removal. The six-environment Python 3.11–3.13 Ubuntu/Windows CI matrix and seven-test real Podman integration suite pass.
- [ ] Complete comprehensive crash, timeout, OOM, runtime-loss and cleanup-failure recovery probes across all supported isolation backends and failure scenarios.
- [ ] Add signed plugin/distribution provenance verification if it is required by the project threat model.
- [x] Document a separately isolated plugin-worker design covering the host/worker trust boundary, IPC, capability brokering, Linux/Windows backend requirements, resource limits, fail-closed behavior and adversarial acceptance tests.
- [ ] Complete adversarial validation of the isolated-worker lifecycle, Linux backend and later Windows backend, including resource limits, capability brokering and failure recovery. The design document and synthetic tests alone are not a production sandbox claim.
- [x] Validate the example plugin wheel build/install/discovery/execution path on all six supported OS/Python CI combinations.

Passing SDK contract tests does not make plugins safe. The standard in-process `--plugin-config` CLI path remains unsandboxed and its permission labels are not OS-enforced. The experimental Linux worker has passed its current real-runtime boundary, cancellation, artifact-export and initial crash/OOM/runtime-loss diagnostic probes, but it is not production-ready: The complete Windows AppContainer backend, comprehensive recovery across all failure modes/backends, auditable provenance and broader adversarial acceptance gates remain open.

The plugin API remains experimental (`0.1`). A stable `1.0` API is a separate release gate; this policy does not imply a current backwards-compatibility guarantee.
