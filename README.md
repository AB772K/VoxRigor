# VoxRigor

**Open-source Voice Authentication Security Testing & Evaluation Framework**

VoxRigor is an independent open-source security research project intended to help fellow researchers, biometric engineers and developers evaluate the security and robustness of voice authentication systems.

The project brings together reproducible biometric benchmarking, optional model integrations, presentation-attack evaluation, audio robustness testing and authentication protocol/API security assessment.

## Project status

**Current development:** Phase 9 — Empirical validation and research expansion (active), with Phase 8 publication gates still open. The owner accepted the candidate v1.0 scope on 2026-12-30 and authorized internal Phase 9 work in parallel; this does not authorize a stable release. Phase 7 is complete under the approved Linux-first scope, with 37/37 in-scope acceptance criteria passed. Phase 1–3 implementation and Phase 5 local protocol/lifecycle work are integrated into `main`; a representative approved-dataset comparison remains a research gap. Phase 4 digital audio-condition generation is implemented; physical presentation hardware remains deferred. Phase 6 has score-only cross-dataset analysis, condition-stratified results, paired comparisons and nested cluster-bootstrap uncertainty; broader approved-dataset and multi-family empirical studies remain for Phase 9.

The 31 December 2026 research-expansion baseline was `81913e6abbd5ea2ebbfd6dc48ef0157e99f8450a`; its six-environment Ubuntu/Windows × Python 3.11–3.13 CI [#52959577655](https://github.com/AB772K/VoxRigor/actions/runs/52959577655) passed on that exact commit. PR #101 subsequently merged as `b926e2d3a16086c3e529b6622173fc7b666cac28`; the new code passed all 25 exact-head CI, distribution and dependency/SBOM checks. Recent ASVspoof 2021 work was merged in [PR #93](https://github.com/AB772K/VoxRigor/pull/93) (pooled metrics), [PR #96](https://github.com/AB772K/VoxRigor/pull/96) (condition-decomposed metrics), and [PR #97](https://github.com/AB772K/VoxRigor/pull/97) (C012 recomputation from operator-supplied ASV scores); the exact PR #97 head passed its six-platform CI, distribution build and six dependency/SBOM profiles. These checks validate software behavior, not biometric accuracy or official real-data parity. Phase 8 remains open for public release pending qualified third-party licensing/redistribution review, activation and verification of the two version-tag rulesets, independent security/reproducibility review, and authorized tag-specific validation plus manual draft inspection. The conditional license assessment is not blanket clearance. No release or version tag is published; PyPI/package-index publication remains deferred.

Candidate v1.0 scope and its limitations are recorded in [V1.0 Scope Acceptance](docs/V1_0_SCOPE_ACCEPTANCE.md). Phase 9 is active under [its research plan](docs/PHASE_9_PLAN.md). The ASVspoof 2021 LA/PA/DF importer, pooled/decomposed LA/PA metrics and operator-input C012 generator are implemented; exact official score/C012 parity, approved datasets and empirical baseline studies remain open. A separate ASVspoof 5 Track 1 score-only adapter and draft research protocol were merged in PR #101, without reusing ASVspoof 2021 metrics. The adapter is synthetically tested; official dataset rights, real-data parity and independent review remain open. See the [ASVspoof 5 Track 1 adapter](docs/ASVSPOOF5_TRACK1_ADAPTER.md), [research protocol draft](docs/RESEARCH_PROTOCOL_ASVSPOOF5_TRACK1.md), and [31 December 2026 research-readiness audit](docs/RESEARCH_READINESS_AUDIT_2026-12-31.md) for scope and limitations.

Implemented capabilities include offline evaluation of precomputed ASV/PAD scores, dataset integrity checks, benchmark reporting, optional ECAPA-TDNN and AASIST-L model adapters, deterministic local digital-audio condition generation, a bounded loopback-only protocol/API security engine, score-only cross-dataset ASV research and its calibration/uncertainty analyses, plus an experimental opt-in third-party plugin contract with metadata-only discovery and explicit allow-list loading. The separate `voxrigor plugins run-isolated` command runs one selected plugin test through an experimental Linux rootless-Podman worker, while `voxrigor plugins run-isolated-batch` runs 2–16 selected tests sequentially with a fresh worker and separate provenance for each test. Plugin code is not imported into the host process for either isolated command; neither has an in-process fallback, and the worker image must be digest-pinned. The batch command creates a parent JSON/HTML report linked to child worker IDs and provenance digests. Output artifacts are validated and kept private until shutdown acknowledgement, zero worker exit and host-confirmed cleanup. Live Linux probes cover host-file/loopback denial, cancellation and forced termination, crash/OOM/runtime loss, cleanup failures, non-exiting shutdown, file/process/CPU limits and bounded `/tmp`/`/output` storage. The Linux worker remains experimental and is not a production security guarantee.

**Platform boundary:** the core framework and non-isolated workflows are CI-tested on Ubuntu and Windows with Python 3.11–3.13. Experimental isolated plugin execution is supported only on native Linux with rootless Podman, seccomp, cgroups v2 and a digest-pinned image. Windows isolated plugin execution is unsupported and fails closed. The Hyper-V proposal is deferred. The general `voxrigor run --plugin-config` command executes trusted plugins in-process and is not sandboxed. See [Known limitations](docs/KNOWN_LIMITATIONS.md) and [Platform requirements](docs/REQUIREMENTS.md#6-platform-and-isolation-support-boundary).

Both pinned pretrained model checkpoints passed runtime smoke tests using generated non-human audio. This validates checkpoint loading and adapter execution, not biometric accuracy. The audited repository contains no empirical performance results from an approved, representative voice dataset; ASVspoof metric regression tests and Phase 6 research CI use synthetic score fixtures. Approved-dataset evaluation, cross-dataset generalization studies, calibration research and physical presentation-rig validation remain research tasks.

The Phase 5 reference protocol service uses a deterministic synthetic assertion; it does not implement speaker recognition, PAD or liveness detection. Its results validate the scanner against controlled fixtures and must not be interpreted as production-system security evidence. Phase 6 automated research fixtures include synthetic score data and are not biometric-performance evidence.

## Installation

The core package does not require machine-learning runtimes:

```powershell
python -m pip install -e .
```

Install only the adapter you need:

```powershell
# ECAPA-TDNN speaker verification
python -m pip install -e ".[speaker]"

# AASIST-L ONNX anti-spoofing
python -m pip install -e ".[pad-onnx]"

# Audio condition generation (resampling, seeded noise, mu-law, reverberation)
python -m pip install -e ".[audio]"
```

## End-to-end walkthroughs

See [End-to-End Research Examples](docs/END_TO_END_EXAMPLES.md) for complete workflows covering offline score evaluation, local model scoring, digital audio robustness, loopback-only protocol testing and the experimental Linux isolated-plugin path.

## Discover models

~~~powershell
voxrigor models list
~~~

## Third-party plugins (experimental)

~~~powershell
# Metadata-only discovery; does not import plugin code
voxrigor plugins list

# Validate an explicit allow-list; does not import plugin code
voxrigor plugins validate .\\voxrigor.plugins.json

# Trusted-code-only path: plugin code runs in-process
voxrigor run --project .\\voxrigor.json --plugin-config .\\voxrigor.plugins.json

# Experimental isolated path: one selected plugin test in a Linux rootless-Podman worker
New-Item -ItemType Directory -Force .\\runs | Out-Null
voxrigor plugins run-isolated --project .\\voxrigor.json --plugin-config .\\voxrigor.plugins.json --plugin-id demo.voice --test-id demo.voice.diagnostic --provenance "$((Get-Location).Path)\\runs\\demo.voice-provenance.json" --output .\\runs --worker-image "sha256:REPLACE_WITH_64_HEX_DIGEST" --input-file .\\evidence\\sample.wav --input-kind audio
~~~

**Plugin security boundary:** the standard `voxrigor run --plugin-config` CLI path still loads third-party Python code in-process with the current user's OS permissions; permission labels on that path are declarations, not enforced capabilities. An experimental direct API (`RootlessPodmanBackend` and `execute_isolated_plugin_test`) can launch a selected plugin/test in a separate rootless Podman worker on native Linux after active preflight. Each call requires an absolute `provenance_path`; the host writes a versioned execution record with backend/policy details, staged-input and result digests, artifact references and terminal failure classification. Its SHA-256 digest detects accidental modification but is not a digital signature. The `voxrigor plugins run-isolated` command exposes this worker for one selected plugin test on native Linux. The companion `voxrigor plugins run-isolated-batch` command accepts 2–16 repeated `--test-id` options and an equal number of distinct `--provenance` paths, executes each test in a fresh worker, and writes one parent `RunReport` with each worker run ID and provenance digest attached to its result row. Failed worker attempts are represented by host-created placeholders and the command exits non-zero after writing the aggregate report; worker-supplied descriptors/results are never fabricated. Both commands require a pinned image digest, an explicit allow-list and operator-selected staged inputs/permissions. Neither has an in-process fallback. The batch mode is sequential rather than transactionally atomic across tests: each worker's artifacts are independently published only after that worker's clean shutdown. Neither command makes the general multi-test `voxrigor run --plugin-config` path sandboxed or changes that command's in-process behavior. The normal `voxrigor run --plugin-config` command remains trusted-code-only and still imports plugins in-process. The Windows AppContainer/Job Object process and staging prototypes are not registered as an isolation backend, and the default preflight refuses execution. Windows isolated plugin execution is unsupported and fail-closed; the proposed Hyper-V route is deferred to a separate optional platform milestone. Windows CI success for the core package and helper primitives is not evidence of a Windows plugin sandbox. Do not treat either the in-process CLI path or the experimental worker as a stable production sandbox. See the Phase 7 worker design and acceptance documents.

## Run a research experiment

See [Phase 6 implementation](docs/PHASE_6_IMPLEMENTATION.md) for the manifest format and methodology.

```powershell
voxrigor research evaluate .\research-experiment.json --output .\runs\research

# Compare independently calibrated systems on identical ASV trials
voxrigor research compare .\research-comparison.json --output .\runs\research-comparisons
```

## Documentation

- [Getting started](docs/GETTING_STARTED.md)
- [Project charter](docs/PROJECT_CHARTER.md)
- [Requirements](docs/REQUIREMENTS.md)
- [Threat model](docs/THREAT_MODEL.md)
- [Architecture](docs/ARCHITECTURE.md)
- [Phase 2 benchmark format](docs/BENCHMARK_DATA_FORMAT.md)
- [Phase 3 implementation](docs/PHASE_3_IMPLEMENTATION.md)
- [Audio-trial manifest and model-to-benchmark workflow](docs/AUDIO_TRIAL_MANIFEST.md)
- [Third-party model notices](docs/THIRD_PARTY_MODELS.md)
- [Third-party license and redistribution review register](docs/THIRD_PARTY_LICENSE_INVENTORY.md)
- [Phase 3 acceptance gates](docs/PHASE_3_ACCEPTANCE.md)
- [Phase 4 audio-condition implementation](docs/PHASE_4_IMPLEMENTATION.md)
- [Phase 4 acceptance gates](docs/PHASE_4_ACCEPTANCE.md)
- [Phase 5 protocol and API engine](docs/PHASE_5_IMPLEMENTATION.md)
- [Phase 5 acceptance gates](docs/PHASE_5_ACCEPTANCE.md)
- [Phase 6 research experiments](docs/PHASE_6_IMPLEMENTATION.md)
- [Phase 6 acceptance gates](docs/PHASE_6_ACCEPTANCE.md)
- [Phase 7 plugin SDK](docs/PHASE_7_IMPLEMENTATION.md)
- [Plugin SDK versioning and compatibility policy](docs/PLUGIN_SDK_COMPATIBILITY.md)
- [Isolated plugin worker design and experimental Linux rootless-Podman backend](docs/PLUGIN_WORKER_ISOLATION_DESIGN.md)
- [Phase 7 acceptance gates](docs/PHASE_7_ACCEPTANCE.md)
- [Phase 8 implementation plan](docs/PHASE_8_IMPLEMENTATION.md)
- [Phase 8 acceptance gates](docs/PHASE_8_ACCEPTANCE.md)
- [ASVspoof 5 Track 1 score adapter](docs/ASVSPOOF5_TRACK1_ADAPTER.md)
- [ASVspoof 5 Track 1 research protocol draft](docs/RESEARCH_PROTOCOL_ASVSPOOF5_TRACK1.md)
- [ASVspoof 5 Track 1 implementation and research progress](docs/RESEARCH_PROGRESS_ASVSPOOF5_2026-12-31.md)
- [Supported environment matrix](docs/SUPPORTED_ENVIRONMENTS.md)
- [Dependency and build inventory](docs/DEPENDENCY_INVENTORY.md)
- [Privacy and data handling review](docs/PRIVACY_AND_DATA_HANDLING.md)
- [Known limitations](docs/KNOWN_LIMITATIONS.md)
- [Development roadmap](docs/ROADMAP.md)

## Mission

I am developing VoxRigor as an independent security researcher to help fellow security researchers and developers systematically investigate how voice authentication systems behave under biometric, audio and application-level security tests.

**Research openly. Test rigorously. Report honestly.**

## Responsible use

Only test audio and systems you own or are explicitly authorized to assess. VoxRigor is a research and evaluation framework, not a certification authority or a guarantee that a tested system is secure. Scores from pretrained models must not be treated as calibrated probabilities or universal authentication decisions.

## License

VoxRigor's original code is distributed under Apache-2.0. Third-party model artifacts, datasets and dependencies retain their respective licenses and usage restrictions.
