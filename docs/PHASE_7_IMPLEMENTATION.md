# Phase 7 — Plugin SDK, integrations and usability

**Status:** The experimental plugin contract, Linux rootless-Podman worker/cancellation slice and first host-validated artifact-broker implementation are implemented. Windows groundwork includes Job Object resource controls, AppContainer profile/SID and launch-attribute management, a suspended native process launcher, and a new filesystem ACL/runtime-staging primitive. The launcher creates each worker with an explicit three-pipe handle list, a profile-resolved `LOCALAPPDATA` entry, and `TEMP`/`TMP` values mapped from the private per-run temporary directory inside that run's protected staging root. It also sets Python's `TMPDIR` to that directory because Windows may replace `TEMP`/`TMP` when creating an AppContainer process; Python checks `TMPDIR` first. The internal temp-path marker stays out of the plugin environment, assigns the suspended worker to the Job Object before resuming it, and verifies the AppContainer SID and Low Integrity token first. The staging primitive applies separate package-SID ACLs to the private root, staged runtime, read-only input directory and writable output directory, verifies input sizes/hashes, copies a staged Python runtime and selected plugin source without importing the plugin in the host, and exposes host-selected input/output paths to the worker bootstrap. Native Windows-runner probes now exercise the staged runtime/input/output ACLs, verify that a host-only file and registry sentinel are not readable, verify loopback connections are denied, and verify a child process is terminated when the Job Object closes. The six-environment Python 3.11–3.13 Ubuntu/Windows CI matrix passes with these probes. A host-side Windows protocol supervisor now implements bounded JSON-lines pipe transport, handshake and API-version checks, permission and request identity validation, sample-accounting reconciliation, cooperative cancellation, shutdown acknowledgement, and host-generated execution provenance. Its native launch path connects the staged Python runtime to the existing AppContainer process primitive, but the default Windows backend deliberately reports an unverified boundary and refuses execution before runtime/input copying or process launch. The supervisor is not registered with the framework or normal CLI, and its successful protocol tests use an injected test-only backend/session factory. Worker temp storage is now scoped to the current staging root and removed with that run's cleanup. The launcher provides `TEMP`, `TMP`, and `TMPDIR`; the native probe verifies Python's `tempfile.gettempdir()` resolves via `TMPDIR` to the private run directory. This prevents cross-run temporary-file persistence but does not impose a hard disk quota. A native token/file-owner probe now confirms that AppContainer-created output files are owned by the host token owner, not the package SID, and that the package SID is not owner-eligible in the worker token; NTFS per-user quotas therefore do not isolate runs under the current token design. A fixed-size VHDX remains a possible privileged-broker design because attachment requires `SE_MANAGE_VOLUME_PRIVILEGE`. See `docs/WINDOWS_RESOURCE_LIMITS.md`. A hard per-run output quota and a kernel-enforced open-handle ceiling remain unavailable; artifact export is deliberately rejected; the copied site-packages set is not yet a minimal dependency closure; and broader crash/timeout/OOM/recovery acceptance remains outstanding. Windows isolated plugin execution remains unsupported and must fail closed. Artifact export passed the dedicated real rootless-Podman workflow and the six-environment Python 3.11–3.13 Ubuntu/Windows matrix. The API remains experimental (0.1) and is not yet a stable compatibility guarantee.

## Design boundary

VoxRigor plugins are Python distributions that publish entry points in the voxrigor.plugins group. A plugin factory returns an object with validated PluginMetadata and a register(context) method. The context accepts test implementations whose IDs are namespaced under the plugin ID.

The loader does not import plugins during discovery or allow-list validation. It loads only IDs in a separate, explicit configuration file. All enabled plugins are staged before their tests are atomically added to the in-memory registry. If a later plugin fails validation or registration, none of the staged tests are added.

**This is not a sandbox.** Calling an entry point imports and executes third-party Python code in the VoxRigor process. Factory construction and plugin registration can execute arbitrary code before its declared permissions are checked. Permission labels are an auditable consent/metadata contract only; they do not restrict filesystem, audio, model or network access. Loaded plugins have the same operating-system permissions as the current user. A plugin can also perform side effects before registration fails; registry atomicity does not roll back arbitrary plugin behavior. Install and enable only plugins whose source and publisher you trust. Strong isolation requires a separate worker/process/container security design and is not implemented in this slice.

## Discover and validate without importing code

List installed entry-point metadata:

~~~powershell
voxrigor plugins list
~~~

This reads installed package metadata and does not import the plugin module.

Create an explicit allow-list such as voxrigor.plugins.json:

~~~json
{
  "schema_version": "0.1",
  "enabled_plugins": [
    {
      "plugin_id": "demo.voice",
      "granted_permissions": ["audio.read"]
    }
  ]
}
~~~

Validate that the enabled IDs are installed and that the configuration follows the schema:

~~~powershell
voxrigor plugins validate .\\voxrigor.plugins.json
~~~

Validation checks entry-point names and configuration metadata only. It does not import plugin modules, execute factories or prove that a plugin is benign.

## Plugin packaging contract

A complete, independently installable example package is maintained at `examples/plugins/demo-voice`. It includes a standalone `pyproject.toml`, source module, package README and a real `voxrigor.plugins` entry point. The integration test builds the VoxRigor core wheel and this example wheel, installs both into a fresh virtual environment, confirms metadata-only discovery/validation, checks that plugins remain disabled by default, and runs the example test through the installed `voxrigor` console command. CI exercises that clean-wheel path on Windows and Ubuntu with Python 3.11–3.13.

A third-party package declares an entry point in its own pyproject.toml:

~~~toml
[project.entry-points."voxrigor.plugins"]
"demo.voice" = "demo_voice.plugin:create_plugin"
~~~

A plugin factory returns an object with PluginMetadata and register(context). The plugin ID in metadata must match the entry-point and allow-list ID. The plugin can register only test IDs beginning with its own plugin ID followed by a period. Duplicate IDs, missing methods, invalid descriptors, API-version mismatches and permission mismatches are rejected.

The current permission vocabulary is:

- audio.read
- filesystem.read
- filesystem.write
- model.load
- network.loopback

A configured grant must match the plugin's declared required-permission set exactly. These values are declarations and operator intent records, not enforced capabilities. In particular, network.loopback does not create a network sandbox or limit Python sockets.

## Explicitly load and execute enabled plugins

List built-in tests and the explicitly enabled plugin tests:

~~~powershell
voxrigor tests --plugin-config .\\voxrigor.plugins.json
~~~

Run a selected plugin test:

~~~powershell
voxrigor run --project .\\voxrigor.json --plugin-config .\\voxrigor.plugins.json --test-id demo.voice.diagnostic
~~~

Omitting --plugin-config leaves third-party plugins disabled. The loader stages all enabled plugin registrations first and commits them to the registry as one batch. This protects the registry from partial registration, but it does not undo side effects performed by imported plugin code.

## Validation

CI uses synthetic plugin fixtures to exercise metadata discovery and allow-list validation without code import; explicit loading and namespaced test registration; API, metadata and permission mismatches; invalid plugin registrations; duplicate IDs and all-or-nothing registry updates; and CLI listing, validation and explicit run-time loading. A separate integration test builds and installs the example plugin as a wheel in a fresh virtual environment and runs it through the public CLI.

Passing these tests validates the SDK contract and registry behavior only. It does not certify third-party plugins, isolate their code or prove their security. The first slice does not include containerized workers, permission enforcement, plugin signing or cryptographic publisher verification.

## SDK versioning and deprecation

The plugin API is currently experimental at `0.1`; its version is independent of the VoxRigor package version. The loader requires an exact API-version match and does not silently accept unknown versions. The repository's compatibility, migration and deprecation rules are documented in [Plugin SDK Versioning and Compatibility Policy](PLUGIN_SDK_COMPATIBILITY.md). That policy distinguishes experimental `0.x` behavior from compatibility promises that will apply only after a separately approved stable `1.0` plugin API gate.


## Isolated plugin worker — experimental Linux implementation

The bounded worker protocol, worker bootstrap, host-side supervisor and an experimental Linux-only rootless-Podman backend are implemented. The backend requires a native Linux host, rootless Podman, seccomp, cgroups v2 and an immutable worker image. It performs preflight/container-inspect checks before a worker starts, stages and verifies read-only inputs, bounds IPC buffering and resource use, and validates the worker response before returning it. See [Isolated Plugin Worker Design](PLUGIN_WORKER_ISOLATION_DESIGN.md) for controls and limitations.

A dedicated rootless-Podman workflow has passed on a supported Linux runner. It builds the worker image, verifies runtime preflight, denies a host sentinel file and host-loopback listener, exercises cooperative cancellation, forces termination when a plugin ignores cancellation, and checks container cleanup. The Linux backend remains experimental and is not a production security guarantee. The host-validated output-artifact broker is implemented on PR #26. It stages and verifies declared files while the worker's bounded `/output` tmpfs is still mounted, then atomically publishes the private host staging directory only after the worker acknowledges shutdown and exits cleanly. The dedicated real rootless-Podman artifact-export workflow and six-environment CI matrix pass on the accepted branch head. The first Linux failure-recovery slice is implemented and validated: worker exits are classified using container state (OOM kill, non-zero crash, and lost container/runtime); cleanup failures have a distinct visible error; unit tests cover diagnosis and cleanup, and real rootless-Podman probes cover process crash, cgroup OOM and external container removal. Comprehensive recovery across all failure modes/backends, the complete Windows worker launcher, filesystem/registry ACLs, IPC pipe broker and end-to-end restricted-identity probes, auditable execution provenance, broader adversarial review and full report-producing integration into the general `voxrigor run` command remain open. A separate `voxrigor plugins run-isolated` command now exposes the experimental Linux worker for one selected plugin test; the general `voxrigor run --plugin-config` path remains in-process and trusted-code-only. The new Windows Job Object primitive enforces only job-wide CPU time, committed-memory and active-process limits plus kill-on-close; it does not by itself isolate a plugin. The existing `--plugin-config` CLI path still runs plugins in-process and is not sandboxed.

## Worker protocol, Linux backend and current validation boundary

The current implementation includes:

- `src/voxrigor/plugin_worker/protocol.py`: strict versioned JSONL messages and a bounded 1 MiB codec with LF-only framing, duplicate-key rejection, strict UTF-8/JSON, opaque staged-input IDs, namespaced test IDs and constrained scalar results.
- `src/voxrigor/plugin_worker/isolation.py`: finite policy/readiness models and a fail-closed backend contract.
- `src/voxrigor/plugin_worker/windows_job.py`: native Job Object resource-limit primitive with kernel readback and process-membership verification.
- `src/voxrigor/plugin_worker/windows_appcontainer.py` and `windows_job.py`: AppContainer profile/SID lifecycle, zero-optional-capability `SECURITY_CAPABILITIES`, explicit three-pipe `HANDLE_LIST`, and Job Object CPU/memory/process limits with kernel readback and kill-on-close. `windows_process.py` launches suspended, assigns the child to the Job Object, verifies exact AppContainer SID and Low Integrity before resuming, and owns the three stdio pipes. `windows_staging.py` adds a protected per-profile staging root, read-only runtime/input ACLs, output-only write ACLs, staged-input SHA-256 checks, and a copied Python/plugin runtime plus a minimal explicit worker environment. Native Windows-runner probes pass for staged filesystem ACLs, registry sentinel denial, loopback denial and Job Object child cleanup. `windows_supervisor.py` adds a host-side protocol transport/orchestrator with fail-closed backend preflight, but does not register or enable Windows execution; its default preflight refuses before worker launch. A hard output quota, open-handle enforcement, artifact broker, minimal dependency closure and full cleanup/recovery acceptance remain open.
- `src/voxrigor/plugin_worker/podman.py`: experimental native-Linux rootless Podman backend, image pinning, runtime preflight, container inspection, external in-container control probes, staged-input broker, one-shot worker supervisor, bounded host IPC buffering and cleanup.
- `src/voxrigor/plugin_worker/worker_main.py`: isolated worker bootstrap that loads the selected plugin inside the worker, registers its tests, executes one selected test and returns bounded structured data.
- `tests/test_plugin_worker_podman_integration.py` and `.github/workflows/podman-worker-integration.yml`: opt-in real Podman validation for host-file/host-loopback denial, cooperative cancellation, forced termination of a non-cooperative plugin and cleanup. The current Linux runtime gate passes on the supported CI runner.

The backend explicitly refuses unsupported network, microphone and general host-filesystem capabilities. Output remains read-only by default; an explicit `filesystem.write` grant plus a host destination enables the experimental bounded artifact broker. Worker-side and host-side path, size, type and hash checks are implemented, and the dedicated real rootless-Podman artifact-export gate passes. Cooperative cancellation and bounded forced termination are implemented and tested against real rootless Podman. The first Linux failure-recovery slice also classifies process crash, OOM kill and runtime/container loss, with host cleanup errors surfaced; its six-environment CI matrix and seven-test real Podman integration suite pass. Comprehensive recovery across supported backends remains open. The normal `--plugin-config` CLI path still uses the in-process plugin loader. The Windows process launcher, ACL/runtime staging layer and host protocol supervisor are not registered as an isolation backend or routed through the CLI. The default Windows preflight remains unverified and refuses before runtime/input copying or process launch. The Windows launcher now reads back the Job Object CPU, memory, process-count and kill-on-close limits before adding the reserved host-only `VOXRIGOR_WINDOWS_JOB_LIMITS_VERIFIED` marker to the worker environment. The worker bootstrap requires that marker and then deliberately refuses execution because a kernel-enforced open-handle ceiling and hard per-run writable Temp/output quota remain unavailable; Linux continues to use POSIX `resource.setrlimit`. This is a defense-in-depth guard, not a Windows backend. A kernel-enforced open-handle ceiling and a hard writable Temp/output quota remain unavailable; NTFS per-user quotas do not isolate runs under the current AppContainer token, and a fixed-size VHDX would require a privileged storage broker. Windows isolated execution remains unsupported and must fail closed. Neither the experimental Linux backend nor these Windows primitives constitute a production security guarantee. Signed publisher verification is not implemented.