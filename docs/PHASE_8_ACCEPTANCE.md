# Phase 8 Acceptance Criteria — Reliability Review and Stable Release

**Status:** In progress  
**Started:** 2026-12-27  
**Release target:** Supportable v1.0, subject to the gates below.

Phase 8 reviews the reliability and release quality of the approved Linux-first product scope. It does not add a native Windows plugin sandbox requirement. Windows core-framework testing remains in the environment matrix; Windows isolated-plugin execution remains unsupported and fail-closed.

## Scope and baseline

- [x] Approve and document the Linux-first isolated-plugin support boundary; keep Windows isolated execution and Hyper-V as deferred optional platform work.
- [x] Record the initial green baseline: main CI run [#51996701832](https://github.com/AB772K/VoxRigor/actions/runs/51996701832) and Linux rootless-Podman integration run [#51935256142](https://github.com/AB772K/VoxRigor/actions/runs/51935256142).
- [x] Create a known-limitations register covering plugin execution, platform support, biometric evidence, audio presentation, protocol testing, privacy and pre-alpha status.
- [x] Verify the complete regression suite on every supported core environment: Ubuntu and Windows with Python 3.11, 3.12 and 3.13. Latest release-candidate CI [#52158823177](https://github.com/AB772K/VoxRigor/actions/runs/52158823177) passed all six jobs.
- [x] Rerun the real Linux rootless-Podman worker integration with worker-image SBOM/Grype gates and the real boundary suite; see [run #52158823170](https://github.com/AB772K/VoxRigor/actions/runs/52158823170) and its current-head OCI SBOM/Grype artifact.
- [x] Document a release environment matrix that distinguishes core framework support from isolated-worker support and optional ML extras in [SUPPORTED_ENVIRONMENTS.md](SUPPORTED_ENVIRONMENTS.md).

## Dependency, security and licensing review

- [x] Inventory direct and resolved transitive Python dependencies for the core package, each optional extra, the example plugin and the development profile; see six-profile run [#52158823202](https://github.com/AB772K/VoxRigor/actions/runs/52158823202).
- [x] Inventory the worker image's OS packages and exact base/image digests from the retained OCI-image SBOM, Syft inventory and APK package listing in artifact `17993959540`.
- [x] Produce and review CycloneDX 1.7 SBOMs for all six Python profiles; retain their artifacts from [run #52156231906](https://github.com/AB772K/VoxRigor/actions/runs/52156231906).
- [x] Produce and review CycloneDX, SPDX and Syft SBOMs for the exact worker image; scan it with Grype and retain all-severity results in artifact `17993959540`.
- [x] Run strict OSV dependency vulnerability checks for all six Python profiles; triage the two setuptools advisories found in the baseline, raise the build-tool floor to `>=84.1.0`, and verify no advisory was returned for the exact third-party versions scanned in [run #52156231906](https://github.com/AB772K/VoxRigor/actions/runs/52156231906).
- [x] Run the worker-image vulnerability scan and document the disposition of all 10 Grype findings (7 Medium, 2 Low, 1 Negligible) in [SUPPLY_CHAIN_REVIEW.md](SUPPLY_CHAIN_REVIEW.md). The no-High/Critical threshold passed; remaining findings are accepted only for the experimental network-disabled Linux worker and are not described as fixed.
- [x] Generate per-profile package-license JSON inventories; all six retained `pip-licenses` reports had no blank or `UNKNOWN` license fields. This is metadata inventory only.
- [x] Validate imports for all six dependency profiles, confirm the core-only profile excludes optional ML frameworks, and validate example-plugin entry-point metadata without importing plugin code; [run #52157651761](https://github.com/AB772K/VoxRigor/actions/runs/52157651761) passed all six jobs.
- [x] Run the optional real ECAPA-TDNN and AASIST-L checkpoint smoke workflow on the release-candidate code; [run #52157651727](https://github.com/AB772K/VoxRigor/actions/runs/52157651727) passed both jobs with generated non-human audio. This validates runtime execution only, not biometric accuracy.
- [ ] Complete the human review of exact license texts, bundled native-library notices, transitive package terms, optional model/runtime terms, checkpoints, datasets, base image and redistribution requirements.
- [x] Review all current GitHub Actions workflows: workflow-level token permission is limited to `contents: read` except separately scoped release work; used first-party actions are pinned to full commit SHAs and artifact retention is explicit.
- [ ] Configure and review GitHub tag protection for `refs/tags/v*`, and decide whether a future package-index publisher is needed. The draft workflow scopes `contents: write` to its final draft-creation job; PyPI credentials and publication are not configured.

## Privacy and data handling

- [x] Audit raw-audio, derived-embedding, staged-input, report, log and artifact handling against the privacy model; see [Privacy and Data Handling](PRIVACY_AND_DATA_HANDLING.md) and the source/test review.
- [x] Verify that the protocol report excludes access tokens, Authorization headers and fixture proofs, and that default inference/benchmark artifacts exclude raw audio paths, waveform arrays and embedding vectors; regression tests cover these guarantees. Plugin stderr is only size-limited, not content-redacted.
- [x] Make consent, provenance, operator-managed retention and deletion guidance visible in [Getting Started](GETTING_STARTED.md) and the privacy review.
- [x] Document residual privacy risks, including linkable hashes/IDs/scores, plugin-generated artifacts/diagnostics, no automatic retention scheduler, no at-rest encryption and no secure erasure.

## Packaging and release engineering

- [x] Build wheel and source distributions from a clean checkout; validate metadata and SHA-256 checksums in [run #52156231924](https://github.com/AB772K/VoxRigor/actions/runs/52156231924).
- [x] Install wheel and sdist in fresh isolated environments and run `pip check`, package metadata/import checks and core CLI `--help` smoke tests on Ubuntu and Windows with Python 3.11–3.13; see [run #52156231924](https://github.com/AB772K/VoxRigor/actions/runs/52156231924).
- [ ] Complete the six-profile optional dependency import/metadata matrix after the new `validate_dependency_profile.py` workflow step finishes on the current head. Real checkpoint smoke tests passed separately.
- [x] Implement a manually dispatched, draft-only release workflow that requires five successful tag-specific workflows (core CI, six-profile SBOM/OSV, package validation, live Podman and real-model smoke) before rebuilding assets; only the draft-creation job receives `contents: write`. See [draft-release.yml](../.github/workflows/draft-release.yml) and [Release Process](RELEASE_PROCESS.md). A first tag-based end-to-end execution remains pending.
- [x] Refuse to build release assets when the PEP 440 tag version differs from `pyproject.toml`.
- [x] Refuse to build release assets when the PEP 440 tag version differs from `pyproject.toml`.
- [x] Define release provenance metadata, SHA-256 asset checksums, semantic version/pre-release tagging, and rollback/retraction policy in [Release Process](RELEASE_PROCESS.md). The provenance manifest is not a cryptographic attestation.
- [x] Bundle all six tag-specific Python dependency profiles' SBOMs, exact resolutions, package-license metadata and OSV reports into the draft release assets, with SHA-256 checksums.
- [x] Draft release notes include links to the known-limitations register and release process; publishing remains a manual maintainer action.

## Documentation and independent validation

- [ ] Review installation, getting-started, platform support, plugin security, research workflows and known limitations for consistency.
- [x] Add end-to-end examples for score evaluation, audio robustness, local protocol testing and the experimental Linux isolated-plugin path in [END_TO_END_EXAMPLES.md](END_TO_END_EXAMPLES.md).
- [ ] Obtain independent review of the security boundary, reproducibility and release claims; record feedback and resolutions.
- [ ] Confirm all requirements applicable to the declared v1.0 scope pass and that deferred capabilities are not represented as supported.

- [ ] Run the first end-to-end draft-release workflow with an authorized pre-release tag after the tag-triggered gate workflows pass.

## Exit gate

Phase 8 is complete only when every applicable item above is checked, release artifacts are reproducibly built, the supported platform matrix is accurate, high-severity supply-chain/privacy issues are resolved or explicitly accepted, and independent review finds no unsupported security or compliance claims.
