# Phase 8 Acceptance Criteria — Reliability Review and Stable Release

**Status:** In progress  
**Started:** 2026-12-27  
**Release target:** Supportable v1.0, subject to the gates below.

Phase 8 reviews the reliability and release quality of the approved Linux-first product scope. It does not add a native Windows plugin sandbox requirement. Windows core-framework testing remains in the environment matrix; Windows isolated-plugin execution remains unsupported and fail-closed.

## Scope and baseline

- [x] Approve and document the Linux-first isolated-plugin support boundary; keep Windows isolated execution and Hyper-V as deferred optional platform work.
- [x] Record the initial green baseline: main CI run [#51996701832](https://github.com/AB772K/VoxRigor/actions/runs/51996701832) and Linux rootless-Podman integration run [#51935256142](https://github.com/AB772K/VoxRigor/actions/runs/51935256142).
- [x] Create a known-limitations register covering plugin execution, platform support, biometric evidence, audio presentation, protocol testing, privacy and pre-alpha status.
- [x] Verify the complete regression suite on every supported core environment: Ubuntu and Windows with Python 3.11, 3.12 and 3.13. Latest release-candidate CI [#52156231944](https://github.com/AB772K/VoxRigor/actions/runs/52156231944) passed all six jobs.
- [x] Rerun the real Linux rootless-Podman worker integration with worker-image SBOM/Grype gates and the real boundary suite; see [run #52156231952](https://github.com/AB772K/VoxRigor/actions/runs/52156231952) and retained artifact ID `17993959540`.
- [x] Document a release environment matrix that distinguishes core framework support from isolated-worker support and optional ML extras in [SUPPORTED_ENVIRONMENTS.md](SUPPORTED_ENVIRONMENTS.md).

## Dependency, security and licensing review

- [x] Inventory direct and resolved transitive Python dependencies for the core package, each optional extra, the example plugin and the development profile; see six-profile run [#52156231906](https://github.com/AB772K/VoxRigor/actions/runs/52156231906).
- [x] Inventory the worker image's OS packages and exact base/image digests from the retained OCI-image SBOM, Syft inventory and APK package listing in artifact `17993959540`.
- [x] Produce and review CycloneDX 1.7 SBOMs for all six Python profiles; retain their artifacts from [run #52156231906](https://github.com/AB772K/VoxRigor/actions/runs/52156231906).
- [x] Produce and review CycloneDX, SPDX and Syft SBOMs for the exact worker image; scan it with Grype and retain all-severity results in artifact `17993959540`.
- [x] Run strict OSV dependency vulnerability checks for all six Python profiles; triage the two setuptools advisories found in the baseline, raise the build-tool floor to `>=84.1.0`, and verify no advisory was returned for the exact third-party versions scanned in [run #52156231906](https://github.com/AB772K/VoxRigor/actions/runs/52156231906).
- [x] Run the worker-image vulnerability scan and document the disposition of all 10 Grype findings (7 Medium, 2 Low, 1 Negligible) in [SUPPLY_CHAIN_REVIEW.md](SUPPLY_CHAIN_REVIEW.md). The no-High/Critical threshold passed; remaining findings are accepted only for the experimental network-disabled Linux worker and are not described as fixed.
- [x] Generate per-profile package-license JSON inventories; all six retained `pip-licenses` reports had no blank or `UNKNOWN` license fields. This is metadata inventory only.
- [ ] Validate importability of each optional runtime profile and verify the core-only profile stays free of optional ML frameworks; the profile import smoke is newly added and awaiting its latest CI result.
- [ ] Run the optional real ECAPA-TDNN and AASIST-L checkpoint smoke workflow for the final supported package set; prior smoke results used generated non-biometric audio and do not establish accuracy.
- [ ] Complete the human review of exact license texts, bundled native-library notices, transitive package terms, optional model/runtime terms, checkpoints, datasets, base image and redistribution requirements.
- [x] Review all current GitHub Actions workflows: workflow-level token permission is limited to `contents: read` except separately scoped release work; used first-party actions are pinned to full commit SHAs and artifact retention is explicit.
- [ ] Review release credential, tag protection and publication permissions when the release workflow is finalized.

## Privacy and data handling

- [x] Audit raw-audio, derived-embedding, staged-input, report, log and artifact handling against the privacy model; see [Privacy and Data Handling](PRIVACY_AND_DATA_HANDLING.md) and the source/test review.
- [x] Verify that the protocol report excludes access tokens, Authorization headers and fixture proofs, and that default inference/benchmark artifacts exclude raw audio paths, waveform arrays and embedding vectors; regression tests cover these guarantees. Plugin stderr is only size-limited, not content-redacted.
- [x] Make consent, provenance, operator-managed retention and deletion guidance visible in [Getting Started](GETTING_STARTED.md) and the privacy review.
- [x] Document residual privacy risks, including linkable hashes/IDs/scores, plugin-generated artifacts/diagnostics, no automatic retention scheduler, no at-rest encryption and no secure erasure.

## Packaging and release engineering

- [x] Build wheel and source distributions from a clean checkout; validate metadata and SHA-256 checksums in [run #52156231924](https://github.com/AB772K/VoxRigor/actions/runs/52156231924).
- [x] Install wheel and sdist in fresh isolated environments and run `pip check`, package metadata/import checks and core CLI `--help` smoke tests on Ubuntu and Windows with Python 3.11–3.13; see [run #52156231924](https://github.com/AB772K/VoxRigor/actions/runs/52156231924).
- [ ] Run optional model-extra import/integration tests against the final supported package set where real model assets are available.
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
