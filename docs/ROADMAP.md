# Development Roadmap

**Status:** Phase 8 — Reliability review and stable release (in progress).  
**Planning basis:** milestone and acceptance-gate driven; calendar estimates intentionally omitted.  
**Scope decision (2026-12-27):** Phase 7 is complete under an approved Linux-first isolated-plugin scope. Windows remains a supported CI target for the core package and non-isolated workflows, but Windows isolated-plugin execution is unsupported and fail-closed. The Windows AppContainer/Job Object and proposed Hyper-V worker paths are deferred optional platform work, not current Phase 8 release blockers.

**Current state:** Phase 1–3 and the Phase 5 local protocol/lifecycle engine are integrated into `main`. Phase 4 digital audio-condition generation and provenance are implemented; physical presentation hardware remains a separately deferred extension. Phase 6 contains score-only cross-dataset ASV research, condition-stratified analysis, paired model comparison and nested cluster-bootstrap uncertainty; approved representative datasets, multi-family empirical studies and justified custom-model experiments remain research extensions. Phase 7's experimental plugin SDK, independently installable example wheel, compatibility policy, bounded JSONL protocol, fail-closed isolation contract and experimental Linux-only rootless-Podman worker/supervisor are complete for the approved scope. `voxrigor plugins run-isolated` executes one selected plugin test, and `voxrigor plugins run-isolated-batch` executes 2–16 selected tests sequentially, each through a fresh digest-pinned Linux rootless-Podman worker. Neither imports plugin code into the host or falls back in-process. Batch mode produces a parent JSON/HTML report with distinct child worker run IDs and per-test provenance links; worker failures are represented by host-created execution-error rows, later tests continue, and the command exits non-zero after writing the report. The Linux boundary has passed the documented real rootless-Podman tests for host-file/loopback denial, cancellation, forced termination, crash/OOM, runtime loss during execution and artifact export, cleanup failures, non-exiting shutdown, worker resource ceilings and bounded `/tmp`/`/output` storage. Staged inputs use descriptor-relative no-follow opens, and artifacts remain private until worker shutdown and host-confirmed cleanup. The six-environment Python 3.11–3.13 Ubuntu/Windows matrix and dedicated real rootless-Podman workflow passed for the latest merged worker changes. The Windows AppContainer/Job Object primitives remain unregistered scaffolding; Windows isolated execution is unsupported and intentionally fail-closed. The ordinary `voxrigor run --plugin-config` path remains in-process and unsandboxed. Phase 7's 37 in-scope acceptance criteria are complete; its two former Windows-only gates were explicitly moved to deferred optional platform work. Phase 8 is now active. Publisher signatures remain deferred for experimental plugin API 0.1 under the operator-managed distribution model and must be re-evaluated before automated distribution, automatic updates, multi-tenant execution or a stable plugin release.

## Phase 0 — Research, product specification and threat modeling

**Goal:** finalize the product boundary and test methodology before substantial implementation.

Deliverables:
- Project charter and target-user definition.
- Product requirements and non-functional requirements.
- Threat model, privacy model and authorization model.
- Competitor/related-work analysis.
- Standards and metrics map.
- Dataset/model licensing and provenance policy.
- Initial test catalogue.
- Architecture proposal and decisions.
- Phase acceptance criteria and research questions.

Exit gate: no unresolved ambiguity that would change the first vertical slice's architecture or safety controls. Open issues can remain if explicitly deferred.

## Phase 1 — Core framework foundation

**Goal:** create a lightweight, installable package and deterministic run pipeline.

Build:
- project manifest schema and validator;
- CLI and help system;
- run IDs, logging, error taxonomy and status model;
- test discovery/orchestration;
- provenance manifest and content hashes;
- local result/artifact storage;
- JSON report schema and initial HTML template;
- CI with lint, types and tests.

Exit gate: a dummy test can be discovered, validated, executed and reported in a clean base installation without ML dependencies.

## Phase 2 — Offline benchmark and metrics engine (first useful product slice)

**Goal:** allow a researcher to evaluate declared speaker-verification/PAD scores and trials with transparent sample accounting.

Build:
- dataset manifest and adapter contracts;
- score/trial import formats;
- label, split and sample validation;
- duplicate/overlap checks where metadata supports them;
- metric implementations and reference comparisons;
- confidence interval support where appropriate;
- per-condition result breakdowns;
- reproducibility report.

Exit gate: fixed fixtures reproduce hand-calculated and/or official reference outputs within documented tolerance; no silent sample loss; invalid protocol combinations are rejected. Current implementation supports the normalized CSV score format and generic ASV/PAD metrics only; official challenge formats and challenge-specific cost metrics remain deferred until implemented and independently validated.

**Phase 2 implementation note:** the first implementation is score-only. It does not read audio or run models. This boundary keeps the metrics implementation independently testable and avoids coupling score evaluation to model frameworks.

## Phase 3 — Baseline model integrations

**Goal:** connect existing models without making model inference mandatory for the core.

Build:
- optional SpeechBrain ECAPA-TDNN adapter for speaker verification;
- optional AASIST adapter for anti-spoofing;
- checkpoint inventory, hash verification and preprocessing declarations;
- model score-direction and calibration handling;
- integration tests with small, approved fixtures.

Exit gate: both adapters pass contract tests, model artifacts have provenance/license records, and results are compared with published/official baselines under compatible conditions. Adapter, provenance, batch-inference and CI implementation gates have passed. A representative approved dataset comparison remains open; checkpoint smoke tests are runtime checks, not biometric performance evidence.

## Phase 4 — Audio condition and presentation evaluation

**Goal:** add controlled audio transformations and capture-path PAD test support.

Build:
- audio metadata/format validation;
- controlled resampling, codec, noise and reverberation transforms;
- seed and transform provenance;
- synthetic/consented fixture workflow;
- optional local presentation rig integration design;
- separate labels for physical presentation versus digital injection.

Exit gate: each transform has known input/output behavior, no silent clipping/resampling and reproducible test artifacts; PAD reports separate capture presentation from digital injection. The first Phase 4 slice covers digital audio-condition generation; physical presentation hardware integration remains a separately scoped extension.

## Phase 5 — Reference application and protocol/API security engine

**Goal:** assess an end-to-end voice-authentication workflow in a controlled environment.

Build:
- deliberately testable local reference authentication service;
- REST target adapter;
- explicit scope manifest and allowlist enforcement;
- disposable test-account lifecycle;
- challenge, enrollment, replay/session and authorization tests;
- request/time/resource bounds;
- evidence capture and redaction.

Exit gate: end-to-end tests demonstrate both a known vulnerable fixture and a fixed fixture, with verified outcomes and safe cleanup. Out-of-scope targets are refused.

## Phase 6 — Research and custom AI experiments

**Goal:** pursue original research only after stable baselines and valid test protocols exist.

Build:
- cross-dataset/generalization experiments;
- calibration and operating-point studies;
- attack-condition analysis;
- model fine-tuning/training recipes when justified by a research hypothesis;
- ablations and independent test splits;
- model cards and experiment cards.

Exit gate: any proposed improvement generalizes beyond the training/development data and is independently reproducible. No custom model is included as a default until its value and limitations are demonstrated.

## Phase 7 — Plugin SDK, integrations and usability

**Goal:** make third-party research extensions practical with a Linux-first optional isolated worker.

**Approved platform scope (2026-12-27):**
- The framework core and non-isolated workflows are CI-tested on Ubuntu and Windows with Python 3.11–3.13.
- Experimental isolated plugin execution is supported only on native Linux with rootless Podman, seccomp, cgroups v2 and a digest-pinned worker image.
- Windows isolated plugin execution is unsupported and fail-closed. Windows AppContainer/Job Object prototypes and the proposed Hyper-V Linux guest are deferred to a separate optional platform milestone. They are not Phase 7 or current Phase 8 release gates.

Build:
- experimental versioned plugin contracts and strict metadata validation;
- metadata-only plugin discovery and explicit operator allow-list;
- independently installable SDK example and compatibility/deprecation policy;
- bounded worker protocol, Linux rootless-Podman worker, supervisor and host-validated artifact broker;
- single-test and sequential batch CLI workflows with execution provenance;
- live Linux adversarial, resource-limit, artifact and failure-recovery validation;
- CI examples and research export formats;
- clear security boundary and platform support documentation.

Exit gate: an external developer can build, install and test the example plugin using published documentation; plugin trust and permissions are explicit; the supported Linux worker has passed its documented live acceptance suite; unsupported platforms fail closed. **Status: complete for the approved Linux-first scope (37/37 in-scope acceptance criteria).**

## Phase 8 — Reliability review and stable release (in progress)

**Goal:** release a supportable v1.0.

The last implementation and dependency change is the audited baseline `93fe4d96ea329824ad25804ba1c72b712f05eecf`. Its four post-merge workflows passed on that exact commit: six-environment CI [#52289100364](https://github.com/AB772K/VoxRigor/actions/runs/52289100364), six-profile locked SBOM/OSV [#52289100496](https://github.com/AB772K/VoxRigor/actions/runs/52289100496), package build/install [#52289100358](https://github.com/AB772K/VoxRigor/actions/runs/52289100358), and live Podman integration [#52289100375](https://github.com/AB772K/VoxRigor/actions/runs/52289100375). Ubuntu/Python 3.11 measured 90.44% core line coverage (5,134/5,677 lines across 44 modules); Ubuntu/Python 3.11–3.13 passed the 90% gate, and all six reference-lock profiles matched their audited package sets with successful OSV scans. The subsequent documentation-only PR #78 was merged as `455c1826303ebff750092ceccf053cab845751ff`; it changed four documentation files and did not modify implementation, tests, dependency locks or workflows. Its three post-merge main checks passed on that exact commit: CI [#52331789592](https://github.com/AB772K/VoxRigor/actions/runs/52331789592), package validation [#52331789437](https://github.com/AB772K/VoxRigor/actions/runs/52331789437), and live Podman integration [#52331789448](https://github.com/AB772K/VoxRigor/actions/runs/52331789448). Phase 8 remains open for the unresolved third-party conditions in the conditional licensing assessment, the `refs/tags/v*` ruleset, independent security/reproducibility review, final v1.0-scope acceptance and the first authorized immutable tag validation followed by draft-release inspection. PR #81 merged the release-gate verifier fix and conditional licensing record as `569fca7336097f3c66ced83760533fbbd4301dd1`. Its post-merge six-environment CI [#52373257995](https://github.com/AB772K/VoxRigor/actions/runs/52373257995) and rootless Podman integration [#52373258039](https://github.com/AB772K/VoxRigor/actions/runs/52373258039) both passed on that exact commit. The third-party licensing conditions in the conditional assessment, `refs/tags/v*` tag ruleset, independent security/reproducibility review, final v1.0 scope acceptance and first tag-specific draft-release validation remain open. These gates are tracked in [issue #79](https://github.com/AB772K/VoxRigor/issues/79). PyPI/package-index publication remains deferred; no stable release is authorized, and Phase 9 has not started.

Build:
- full regression and integration suite;
- supported-environment matrix;
- dependency/SBOM/security review and per-distribution embedded license-material capture;
- data privacy audit;
- package and release automation;
- docs, demos and known-limitations register;
- independent validation and feedback.

Exit gate: release gates in REQUIREMENTS.md pass, supported capabilities are documented, and the release makes no unsupported security or compliance claims.

## Release policy

- `0.x` releases may change APIs; document breaking changes.
- Report schema and test IDs are versioned independently.
- Do not release a feature as stable until its tests and docs exist.
- Maintain a known-limitations file and disclose unsupported conditions.
- No schedule-driven release may bypass a safety, licensing or reproducibility gate.
