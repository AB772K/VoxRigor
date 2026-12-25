# VoxRigor

**Open-source Voice Authentication Security Testing & Evaluation Framework**

VoxRigor is an independent open-source security research project intended to help fellow researchers, biometric engineers and developers evaluate the security and robustness of voice authentication systems.

The project brings together reproducible biometric benchmarking, optional model integrations, presentation-attack evaluation, audio robustness testing and authentication protocol/API security assessment.

## Project status

**Current development:** Phase 7 — experimental plugin SDK and integrations (in progress). Phase 1–3 implementation and Phase 5 local protocol/lifecycle work are integrated into `main`. Phase 4 audio-condition generation is implemented and validated on the development line; the digital-condition generator and provenance chain are available in the current codebase, while physical presentation hardware remains unimplemented.

The latest Phase 5 lifecycle extension passed the six-job GitHub Actions matrix on Ubuntu and Windows with Python 3.11, 3.12 and 3.13 (run [42593363565](https://github.com/AB772K/VoxRigor/actions/runs/42593363565)). The validation includes Ruff lint, Ruff formatting, strict Mypy, and the complete test suite. The Linux jobs completed 201 tests at 85.58% coverage against the configured 85% gate.

Implemented capabilities include offline evaluation of precomputed ASV/PAD scores, dataset integrity checks, benchmark reporting, optional ECAPA-TDNN and AASIST-L model adapters, deterministic local audio-condition generation, a bounded loopback-only protocol/API security engine, score-only cross-dataset ASV research and its calibration/uncertainty analyses, plus an experimental opt-in third-party plugin contract with metadata-only discovery and explicit allow-list loading. The separate `voxrigor plugins run-isolated` command runs one selected plugin test through an experimental Linux rootless-Podman worker, while `voxrigor plugins run-isolated-batch` runs 2–16 selected tests sequentially with a fresh worker and a separate provenance file for each test. Plugin code is not imported into the host process for either command; neither has an in-process fallback, and the worker image must be digest-pinned. The batch command creates one parent JSON/HTML report whose result rows link each child worker run ID and provenance digest. Failed worker attempts appear as clearly labelled host-created `execution_error` rows; later tests are still attempted, and the command exits non-zero after writing the report. Each successful test's artifact publication is an independent transaction, so a later test failure does not roll back artifacts from earlier successful tests. Output artifacts are validated and held privately until shutdown acknowledgement, zero worker exit and host-confirmed container/process/reader cleanup. Live rootless-Podman probes cover host-file/loopback denial, cancellation and forced termination, crash/OOM/runtime loss, runtime loss during artifact export, cleanup failure, a worker that stays alive after acknowledging shutdown, file/process/CPU limits, and `/tmp`/`/output` storage ceilings. Failed runs must not publish artifacts. The six-environment Python 3.11–3.13 Ubuntu/Windows matrix and the dedicated live Podman workflow have passed for the latest merged worker changes. The Linux worker remains experimental and is not a production security guarantee. Windows has Job Object, AppContainer, staging ACL and supervisor building blocks, but no complete verified Windows isolation backend: a hard per-worker open-handle ceiling and hard writable Temp/output quota remain unresolved, so Windows isolated execution fails closed. The general `voxrigor run --plugin-config` command still imports and executes plugins in-process and is not sandboxed. Phase 7 remains open for comprehensive recovery/adversarial acceptance and the Windows platform decision; Phase 8 has not started. Publisher signatures are deferred for experimental plugin API 0.1 because installation is operator-managed; re-evaluate before automated distribution, updates, multi-tenant execution or stable release.

Both pinned pretrained model checkpoints passed runtime smoke tests using generated non-human audio. This validates checkpoint loading and adapter execution, not biometric accuracy. Approved-dataset evaluation, cross-dataset generalization studies, calibration research and physical presentation-rig validation remain research tasks.

The Phase 5 reference protocol service uses a deterministic synthetic assertion; it does not implement speaker recognition, PAD or liveness detection. Its results validate the scanner against controlled fixtures and must not be interpreted as production-system security evidence. Phase 6's automated research fixtures are synthetic score data, not biometric-performance evidence.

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

**Plugin security boundary:** the standard `voxrigor run --plugin-config` CLI path still loads third-party Python code in-process with the current user's OS permissions; permission labels on that path are declarations, not enforced capabilities. An experimental direct API (`RootlessPodmanBackend` and `execute_isolated_plugin_test`) can launch a selected plugin/test in a separate rootless Podman worker on native Linux after active preflight. Each call requires an absolute `provenance_path`; the host writes a versioned execution record with backend/policy details, staged-input and result digests, artifact references and terminal failure classification. Its SHA-256 digest detects accidental modification but is not a digital signature. The `voxrigor plugins run-isolated` command exposes this worker for one selected plugin test on native Linux. The companion `voxrigor plugins run-isolated-batch` command accepts 2–16 repeated `--test-id` options and an equal number of distinct `--provenance` paths, executes each test in a fresh worker, and writes one parent `RunReport` with each worker run ID and provenance digest attached to its result row. Failed worker attempts are represented by host-created placeholders and the command exits non-zero after writing the aggregate report; worker-supplied descriptors/results are never fabricated. Both commands require a pinned image digest, an explicit allow-list and operator-selected staged inputs/permissions. Neither has an in-process fallback. The batch mode is sequential rather than transactionally atomic across tests: each worker's artifacts are independently published only after that worker's clean shutdown. Neither command makes the general multi-test `voxrigor run --plugin-config` path sandboxed or changes that command's in-process behavior. The normal `voxrigor run --plugin-config` command remains trusted-code-only and still imports plugins in-process. Native Windows AppContainer/Job Object launch primitives and a filesystem ACL/runtime-staging layer now exist. Windows-runner probes verify read-only runtime/input access, output-only writes, denial of a host-only file and registry sentinel, loopback network denial, and Job Object termination of a child process. A host-side Windows protocol supervisor now implements bounded pipe framing, handshake and request/result identity checks, permission validation, cooperative cancellation, shutdown and host-generated provenance. Its default backend preflight remains unverified and fails before runtime/input copying or process launch; it is not registered or used by the CLI. The Windows launcher now reads back the Job Object CPU, memory, process-count and kill-on-close limits before adding a reserved host-only verification marker to the worker environment. The worker checks that marker and then still fails closed because a kernel-enforced open-handle ceiling and hard per-run writable Temp/output quota are unavailable; Linux continues to use POSIX `resource.setrlimit`. This is defense in depth, not Windows execution support. A kernel-enforced open-handle ceiling and a hard output-disk quota remain unavailable, artifact export is deliberately unsupported, and the copied site-packages set is not yet a minimal dependency closure. The native owner-SID probe rules out per-run NTFS user quotas with the current AppContainer token; see [the Windows resource-limit assessment](docs/WINDOWS_RESOURCE_LIMITS.md). Windows plugin execution remains unsupported. Do not treat either the in-process CLI path or the experimental worker as a stable production sandbox. See the Phase 7 worker design and acceptance documents.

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
- [Development roadmap](docs/ROADMAP.md)

## Mission

I am developing VoxRigor as an independent security researcher to help fellow security researchers and developers systematically investigate how voice authentication systems behave under biometric, audio and application-level security tests.

**Research openly. Test rigorously. Report honestly.**

## Responsible use

Only test audio and systems you own or are explicitly authorized to assess. VoxRigor is a research and evaluation framework, not a certification authority or a guarantee that a tested system is secure. Scores from pretrained models must not be treated as calibrated probabilities or universal authentication decisions.

## License

VoxRigor's original code is distributed under Apache-2.0. Third-party model artifacts, datasets and dependencies retain their respective licenses and usage restrictions.
