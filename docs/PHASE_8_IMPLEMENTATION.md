# Phase 8 — Reliability Review and Stable Release

**Status:** In progress  
**Started:** 2026-12-27  
**Scope:** The approved Linux-first isolated-plugin release boundary. Windows core framework support remains in scope; Windows isolated-plugin execution and the Hyper-V proposal are deferred optional platform work.

## 1. Phase transition and support contract

Phase 7 is complete under the approved Linux-first scope. Its 37 in-scope acceptance criteria pass. The two former Windows-only isolation criteria were removed from the Phase 7 exit gate and moved to the deferred platform register; they were not marked as passed.

The current support contract is:
- Core framework and non-isolated workflows: CI-tested on Ubuntu and Windows, Python 3.11–3.13.
- Experimental isolated plugin execution: native Linux with rootless Podman, seccomp, cgroups v2 and digest-pinned worker image only.
- Windows isolated plugin execution: unsupported and fail-closed.
- The general `voxrigor run --plugin-config` command remains trusted in-process plugin execution and is not sandboxed.

See [Requirements — platform and isolation support boundary](REQUIREMENTS.md), [Phase 7 acceptance](PHASE_7_ACCEPTANCE.md) and [Known limitations](KNOWN_LIMITATIONS.md).

## 2. Baseline evidence recorded

- Main branch commit at Phase 8 kickoff: `841116a12b2dc958641b6792f83aaf49fe4f3b22`.
- Post-merge six-environment CI: [run #51996701832](https://github.com/AB772K/VoxRigor/actions/runs/51996701832), completed successfully.
- Latest main-branch regression baseline: [run #52103473531](https://github.com/AB772K/VoxRigor/actions/runs/52103473531), completed successfully with all six Ubuntu/Windows × Python 3.11–3.13 jobs passing (lint, format, typing and tests).
- Dedicated live Linux rootless-Podman worker integration: [run #51935256142](https://github.com/AB772K/VoxRigor/actions/runs/51935256142), completed successfully.
- The CI matrix validates core framework code and Windows native primitive tests; it does not mean the Windows isolated-plugin backend is supported.
- The Podman workflow supplies live Linux worker boundary evidence for the specific probes it runs; it is not a general production security certification.

## 3. Work sequence

### 3.1 Baseline and supported environments
- Freeze the v1.0 scope and platform matrix.
- Rerun the full CI matrix from the release-candidate commit.
- Rerun live rootless-Podman integration and retain its evidence.
- Check the optional extras and core-only installation separately.

### 3.2 Supply-chain and dependency review
- Resolve and inventory every dependency path: core, audio, speaker, PAD/ONNX, development, example plugin and worker image.
- Review current upstream security advisories and transitive dependency vulnerabilities.
- Generate CycloneDX or SPDX SBOMs for the Python distributions and container image.
- Review source, package, model, checkpoint, dataset and container licensing.
- Review GitHub Actions permissions and pin third-party actions to immutable revisions where feasible.

### 3.3 Privacy audit
- Trace audio and embedding data from inputs to temporary staging, reports, logs and output artifacts.
- Confirm secrets and direct identifiers are redacted from logs/reports.
- Verify raw audio remains excluded from ordinary reports by default.
- Confirm retention and deletion controls and user-facing consent/data provenance guidance.
- Document residual risks and any work that requires a separate privacy decision.

### 3.4 Package and release automation
- Build wheel and sdist from a clean checkout.
- Install artifacts into fresh environments and run CLI smoke tests.
- Design a least-privilege tag-triggered release workflow with test, SBOM, license and vulnerability gates.
- Define checksums, provenance, release notes, rollback and retraction procedures.
- Do not publish a stable plugin API or claim Windows isolated execution.

### 3.5 Documentation and independent validation
- Keep README, requirements, roadmap, threat model, plugin guide, support matrix and known limitations synchronized.
- Add concise end-to-end examples for the framework's four research areas.
- Seek independent review of methodology, security claims and reproducibility.
- Resolve findings or document accepted limitations before v1.0.

## 4. Current status

Completed at kickoff:
- Linux-first platform scope decision and documentation.
- Phase 7 acceptance closure under the revised 37/37 scope.
- Known-limitations register.
- Baseline CI and live Podman evidence recorded.

Not yet completed:
- Full release-candidate regression and integration run.
- Dependency/SBOM/vulnerability/license review.
- Privacy audit.
- Clean package/release automation.
- Independent review and release approval.

No stable 1.0 release should be created until [Phase 8 acceptance criteria](PHASE_8_ACCEPTANCE.md) pass.


## 5. Phase 8 implementation record (2026-12-27)

Completed in the current release-candidate branch:
- Recorded the latest six-environment core regression result (#52103473531) and documented the supported environment boundaries in [SUPPORTED_ENVIRONMENTS.md](SUPPORTED_ENVIRONMENTS.md).
- Added a direct-dependency/build inventory in [DEPENDENCY_INVENTORY.md](DEPENDENCY_INVENTORY.md), including the optional extras, example plugin and the current worker-image build boundary.
- Added a per-profile Python dependency workflow for `core`, `audio`, `speaker`, `pad-onnx`, `dev` and `example-plugin`. The workflow uses pinned scanner versions, produces CycloneDX 1.7 JSON SBOMs, and runs strict `pip-audit` scans against the isolated profile environments.
- Pinned the existing GitHub Actions checkout, Python setup and artifact upload actions used by the CI, Podman, model-smoke and deferred Hyper-V workflows to verified full commit SHAs. Workflow permissions remain read-only where those jobs need only repository contents.
- Expanded the Podman integration path filters so release-candidate documentation/workflow changes also trigger a fresh live Linux worker run.

Validation still required before claiming this work complete:
- The new dependency matrix must finish; all six SBOMs and audit reports must be inspected and any findings triaged.
- The release-candidate Podman integration must pass and its run/artifacts must be recorded.
- This Python SBOM workflow does not yet produce a worker-container/OS-package SBOM.
- Exact release lockfiles, complete license review, privacy audit, package builds, release automation and independent validation remain open.


## 6. Phase 8 privacy and data-handling review (2026-12-27)

Completed a repository source and test review for local audio decoding, ECAPA/AASIST inference outputs, digital-condition generation, benchmark/report serialization, loopback protocol requests/reports and isolated-worker staging/artifact handling.

The review is documented in [PRIVACY_AND_DATA_HANDLING.md](PRIVACY_AND_DATA_HANDLING.md). It records the data flow for raw recordings, embeddings, scores, hashes, pseudonymous IDs, condition WAVs, caches, protocol tokens, worker staging, diagnostics and exported plugin artifacts. It explicitly distinguishes local audio processing from explicit network fetches used for model/package/container dependencies.

Regression coverage was strengthened so the inference sidecar and generated benchmark report are asserted not to contain source audio paths, the full local input directory, waveform data or embedding arrays. Existing protocol tests assert that serialized and written reports omit access tokens, fixture proofs and Authorization-header content; existing audio-condition tests assert that the condition sidecar omits original source paths and waveform data, and existing failure-path tests check temporary output cleanup.

Privacy acceptance items are marked complete for the reviewed implementation and documented controls. This is an internal code-path review, not an external privacy audit or legal compliance determination. Residual limitations remain: consent/legal authority are not technically enforced; scores, IDs and hashes can remain linkable; plugin stderr is capped but not universally content-redacted; operator-selected outputs/caches persist until deleted; no automatic retention scheduler, at-rest encryption or secure-erasure feature is provided.
