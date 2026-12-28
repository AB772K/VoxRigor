# VoxRigor

**Open-source Voice Authentication Security Testing & Evaluation Framework**

VoxRigor is an independent open-source security research project intended to help fellow researchers, biometric engineers and developers evaluate the security and robustness of voice authentication systems.

The project brings together reproducible biometric benchmarking, optional model integrations, presentation-attack evaluation, audio robustness testing and authentication protocol/API security assessment.

## Project status

**Current development:** Phase 8 — Reliability review and stable release (in progress). Phase 7 is complete under the approved Linux-first scope, with 37/37 in-scope acceptance criteria passed. The two former Windows-specific isolation gates have been deferred to an optional future platform milestone; they were removed from this phase, not marked as successful Windows isolation tests. Phase 1–3 implementation and Phase 5 local protocol/lifecycle work are integrated into `main`. Phase 4 digital audio-condition generation is implemented; physical presentation hardware remains a separately deferred extension.

The last implementation and dependency change is the audited baseline `93fe4d96ea329824ad25804ba1c72b712f05eecf`. Its four post-merge workflows all passed on that exact commit: [six-environment CI #52289100364](https://github.com/AB772K/VoxRigor/actions/runs/52289100364), [six-profile dependency SBOM/OSV #52289100496](https://github.com/AB772K/VoxRigor/actions/runs/52289100496), [wheel/sdist validation #52289100358](https://github.com/AB772K/VoxRigor/actions/runs/52289100358), and [live Linux rootless-Podman integration #52289100375](https://github.com/AB772K/VoxRigor/actions/runs/52289100375). The Ubuntu/Python 3.11 core-logic report measured 90.44% line coverage (5,134/5,677 executable lines across 44 modules); Ubuntu/Python 3.11–3.13 passed the 90% gate, and all six committed Ubuntu/Python 3.11 reference locks matched their audited package sets with successful OSV scans. The later [documentation-only PR #78](https://github.com/AB772K/VoxRigor/pull/78) was merged as `455c1826303ebff750092ceccf053cab845751ff`; it changed the README, roadmap and Phase 8 records only, not runtime source, tests, dependency locks or workflows. Its three fresh post-merge `main` checks also passed on that exact commit: [six-environment CI #52331789592](https://github.com/AB772K/VoxRigor/actions/runs/52331789592), [12-combination wheel/sdist validation #52331789437](https://github.com/AB772K/VoxRigor/actions/runs/52331789437), and [live Linux rootless-Podman integration #52331789448](https://github.com/AB772K/VoxRigor/actions/runs/52331789448). The current remaining release gates are tracked in [issue #79](https://github.com/AB772K/VoxRigor/issues/79): human license/redistribution review, the `refs/tags/v*` ruleset, independent security/reproducibility review, final v1.0-scope acceptance and the first authorized immutable tag-specific validation plus draft-release inspection. PyPI/package-index publication remains deferred. No stable v1.0 release is authorized, and Phase 9 has not started. These checks do not provide Windows plugin isolation or production sandbox certification.

Implemented capabilities include offline evaluation of precomputed ASV/PAD scores, dataset integrity checks, benchmark reporting, optional ECAPA-TDNN and AASIST-L model adapters, deterministic local digital-audio condition generation, a bounded loopback-only protocol/API security engine, score-only cross-dataset ASV research and its calibration/uncertainty analyses, plus an experimental opt-in third-party plugin contract with metadata-only discovery and explicit allow-list loading. The separate `voxrigor plugins run-isolated` command runs one selected plugin test through an experimental Linux rootless-Podman worker, while `voxrigor plugins run-isolated-batch` runs 2–16 selected tests sequentially with a fresh worker and separate provenance for each test. Plugin code is not imported into the host process for either isolated command; neither has an in-process fallback, and the worker image must be digest-pinned. The batch command creates a parent JSON/HTML report linked to child worker IDs and provenance digests. Output artifacts are validated and kept private until shutdown acknowledgement, zero worker exit and host-confirmed cleanup. Live Linux probes cover host-file/loopback denial, cancellation and forced termination, crash/OOM/runtime loss, cleanup failures, non-exiting shutdown, file/process/CPU limits and bounded `/tmp`/`/output` storage. The Linux worker remains experimental and is not a production security guarantee.

**Platform boundary:** the core framework and non-isolated workflows are CI-tested on Ubuntu and Windows with Python 3.11–3.13. Experimental isolated plugin execution is supported only on native Linux with rootless Podman, seccomp, cgroups v2 and a digest-pinned image. Windows isolated plugin execution is unsupported and fails closed. The Hyper-V proposal is deferred. The general `voxrigor run --plugin-config` command executes trusted plugins in-process and is not sandboxed. See [Known limitations](docs/KNOWN_LIMITATIONS.md) and [Platform requirements](docs/REQUIREMENTS.md#6-platform-and-isolation-support-boundary).

Both pinned pretrained model checkpoints passed runtime smoke tests using generated non-human audio. This validates checkpoint loading and adapter execution, not biometric accuracy. Approved-dataset evaluation, cross-dataset generalization studies, calibration research and physical presentation-rig validation remain research tasks.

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
