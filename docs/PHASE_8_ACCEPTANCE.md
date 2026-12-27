# Phase 8 Acceptance Criteria — Reliability Review and Stable Release

**Status:** In progress  
**Started:** 2026-12-27  
**Release target:** Supportable v1.0, subject to the gates below.

Phase 8 reviews the reliability and release quality of the approved Linux-first product scope. It does not add a native Windows plugin sandbox requirement. Windows core-framework testing remains in the environment matrix; Windows isolated-plugin execution remains unsupported and fail-closed.

## Scope and baseline

- [x] Approve and document the Linux-first isolated-plugin support boundary; keep Windows isolated execution and Hyper-V as deferred optional platform work.
- [x] Record the initial green baseline: main CI run [#51996701832](https://github.com/AB772K/VoxRigor/actions/runs/51996701832) and Linux rootless-Podman integration run [#51935256142](https://github.com/AB772K/VoxRigor/actions/runs/51935256142).
- [x] Create a known-limitations register covering plugin execution, platform support, biometric evidence, audio presentation, protocol testing, privacy and pre-alpha status.
- [x] Verify the complete regression suite on every supported core environment: Ubuntu and Windows with Python 3.11, 3.12 and 3.13. Main-branch run [#52103473531](https://github.com/AB772K/VoxRigor/actions/runs/52103473531) passed all six jobs.
- [ ] Rerun the real Linux rootless-Podman worker integration for the release candidate and preserve the run/artifact evidence.
- [x] Document a release environment matrix that distinguishes core framework support from isolated-worker support and optional ML extras in [SUPPORTED_ENVIRONMENTS.md](SUPPORTED_ENVIRONMENTS.md).

## Dependency, security and licensing review

- [ ] Inventory direct and transitive dependencies for the core package, each optional extra, the example plugin and the worker image.
- [ ] Produce and review machine-readable SBOMs for the Python distributions and worker image; attach them to release evidence.
- [ ] Run dependency vulnerability checks, triage every finding, and document accepted risks or patched versions.
- [ ] Review licenses and redistribution terms for dependencies, optional model adapters, checkpoints, datasets, container base images and release artifacts.
- [ ] Review GitHub Actions permissions, third-party action pinning, secret exposure, artifact retention and release credentials.

## Privacy and data handling

- [x] Audit raw-audio, derived-embedding, staged-input, report, log and artifact handling against the privacy model; see [Privacy and Data Handling](PRIVACY_AND_DATA_HANDLING.md) and the source/test review.
- [x] Verify that the protocol report excludes access tokens, Authorization headers and fixture proofs, and that default inference/benchmark artifacts exclude raw audio paths, waveform arrays and embedding vectors; regression tests cover these guarantees. Plugin stderr is only size-limited, not content-redacted.
- [x] Make consent, provenance, operator-managed retention and deletion guidance visible in [Getting Started](GETTING_STARTED.md) and the privacy review.
- [x] Document residual privacy risks, including linkable hashes/IDs/scores, plugin-generated artifacts/diagnostics, no automatic retention scheduler, no at-rest encryption and no secure erasure.

## Packaging and release engineering

- [ ] Build wheel and source distributions from a clean checkout and install them in fresh environments.
- [ ] Run core CLI smoke tests without ML dependencies and optional-extra import/integration tests where supported.
- [ ] Add a reviewed tag/release workflow that runs the required gates before publishing packages and release artifacts.
- [ ] Define release provenance, artifact checksums, versioning and rollback/retraction procedure.
- [ ] Verify release notes link to the known-limitations register and avoid unsupported security/compliance claims.

## Documentation and independent validation

- [ ] Review installation, getting-started, platform support, plugin security, research workflows and known limitations for consistency.
- [ ] Add end-to-end examples for score evaluation, audio robustness, local protocol testing and the experimental Linux isolated-plugin path.
- [ ] Obtain independent review of the security boundary, reproducibility and release claims; record feedback and resolutions.
- [ ] Confirm all requirements applicable to the declared v1.0 scope pass and that deferred capabilities are not represented as supported.

## Exit gate

Phase 8 is complete only when every applicable item above is checked, release artifacts are reproducibly built, the supported platform matrix is accurate, high-severity supply-chain/privacy issues are resolved or explicitly accepted, and independent review finds no unsupported security or compliance claims.
