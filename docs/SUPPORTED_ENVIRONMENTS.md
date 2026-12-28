# Supported Environment Matrix

**Reviewed:** 2026-12-28  
**Release scope:** Phase 8; pre-alpha until all release gates pass.

This matrix distinguishes the core framework from optional integrations. A green core CI job does not imply that every optional ML runtime or isolated-worker path is supported on that same environment.

## Core framework

| Component | Declared range | CI evidence | Scope |
|---|---|---|---|
| Core package and ordinary, non-isolated commands | Python 3.11, 3.12, 3.13 | CI run [#52331789592](https://github.com/AB772K/VoxRigor/actions/runs/52331789592) passed on Ubuntu and Windows for all three Python versions | Supported for the tested CI environments |
| Development/test dependencies | Installed through `.[dev]` | Same six-job CI run #52331789592 | CI tooling and test environment; not an end-user runtime extra |
| Audio extra | Python 3.11–3.13 per package metadata | Separate Phase 8 dependency-profile audit/SBOM job | Optional; profile resolution and audit results are retained per run. Not a promise of identical binary availability on every OS |
| Speaker extra (ECAPA-TDNN / SpeechBrain) | Python 3.11–3.13 per package metadata | Optional real-model smoke workflow uses Ubuntu and Python 3.11; generated non-human audio only | Optional ML integration. Real-model smoke is not an accuracy or generalization evaluation |
| PAD extra (AASIST-L / ONNX Runtime) | Python 3.11–3.13 per package metadata | Optional real-model smoke workflow uses Ubuntu and Python 3.11; generated non-human audio only | Optional ML integration. Real-model smoke is not an accuracy or generalization evaluation |
| Example plugin distribution | Python 3.11–3.13 per its package metadata | SDK/worker tests and the Phase 8 example-plugin dependency profile | Experimental plugin API 0.1; no stable compatibility promise |

The package metadata is in [`pyproject.toml`](../pyproject.toml). Dependency ranges declare compatibility constraints, not a lockfile or a reproducible exact dependency set. Phase 8's per-profile SBOM and vulnerability workflow records the concrete resolution used by each run.

## Isolated plugin execution

| Environment | Status | Evidence / boundary |
|---|---|---|
| Native Linux with rootless Podman, seccomp, cgroups v2 and digest-pinned worker image | Experimental isolated-worker path | The live integration workflow runs on `ubuntu-latest`; it verifies the runtime preflight and actual worker boundary probes |
| Windows isolated plugin execution | Unsupported; fails closed | No Windows isolated backend is registered. Windows CI validates core workflows and helper code only |
| Hyper-V Linux guest on a Windows host | Deferred optional platform work | Not part of the current Phase 8 release gates; do not provision a Hyper-V runner for this release |

The ordinary `voxrigor run --plugin-config` command executes explicitly enabled third-party Python plugins in-process. It is a trusted-code path and is not sandboxed. See [known limitations](KNOWN_LIMITATIONS.md) and [plugin worker isolation design](PLUGIN_WORKER_ISOLATION_DESIGN.md).

## Evidence interpretation

- The six-job CI result above proves only that the core test suite, lint, formatting and type checks passed on those six runner/Python combinations.
- The dedicated Podman workflow proves only the listed probes on the GitHub-hosted Linux environment; it is not a certification or production-security guarantee.
- Optional model smoke tests establish checkpoint loading and adapter execution using generated non-human audio, not biometric accuracy, calibration or generalization.
- Availability of a Python wheel or a passing import test does not establish model quality, redistribution rights or support for an untested operating-system/runtime combination.
