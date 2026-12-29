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
- [x] Enforce at least 90% core business-logic line coverage on the canonical Ubuntu/Python 3.11–3.13 CI matrix. PR #74 [run #52284716626](https://github.com/AB772K/VoxRigor/actions/runs/52284716626) passed all six OS/Python jobs; each Ubuntu job measured 90.40% (5,111/5,654 executable lines across 43 modules). Windows keeps the full test matrix and existing 85% combined branch-aware coverage gate; the Linux-only worker paths are not included in a Windows-only 90% metric.

## Dependency, security and licensing review

- [x] Inventory direct and resolved transitive Python dependencies for the core package, each optional extra, the example plugin and the development profile; see six-profile run [#52158823202](https://github.com/AB772K/VoxRigor/actions/runs/52158823202).
- [x] Commit and validate exact-version reference locks for all six canonical Ubuntu/Python 3.11 profiles. The tag/pull-request validation passed for all six in [dependency SBOM/OSV run #52287713529](https://github.com/AB772K/VoxRigor/actions/runs/52287713529): exact lock matches were 14 core, 19 audio, 36 PAD/ONNX, 14 example-plugin, 36 dev and 50 speaker packages; each OSV audit reported no known vulnerability for the exact queried versions. Scope is a reference version lock, not a wheel-hash or universal cross-platform lock. The same PR passed the six-job CI matrix [#52287713506](https://github.com/AB772K/VoxRigor/actions/runs/52287713506), distribution build and all 12 wheel/sdist installation combinations [#52287713482](https://github.com/AB772K/VoxRigor/actions/runs/52287713482), and live rootless-Podman integration [#52287713494](https://github.com/AB772K/VoxRigor/actions/runs/52287713494).
- [x] Inventory the worker image's OS packages and exact base/image digests from the retained OCI-image SBOM, Syft inventory and APK package listing in artifact `17993959540`.
- [x] Produce and review CycloneDX 1.7 SBOMs for all six Python profiles; retain their artifacts from [run #52156231906](https://github.com/AB772K/VoxRigor/actions/runs/52156231906).
- [x] Produce and review CycloneDX, SPDX and Syft SBOMs for the exact worker image; scan it with Grype and retain all-severity results in artifact `17993959540`.
- [x] Run strict OSV dependency vulnerability checks for all six Python profiles; triage the two setuptools advisories found in the baseline, raise the build-tool floor to `>=84.1.0`, and verify no advisory was returned for the exact third-party versions scanned in [run #52156231906](https://github.com/AB772K/VoxRigor/actions/runs/52156231906).
- [x] Run the worker-image vulnerability scan and document the disposition of all 10 Grype findings (7 Medium, 2 Low, 1 Negligible) in [SUPPLY_CHAIN_REVIEW.md](SUPPLY_CHAIN_REVIEW.md). The no-High/Critical threshold passed; remaining findings are accepted only for the experimental network-disabled Linux worker and are not described as fixed.
- [x] Generate per-profile package-license JSON inventories; all six retained `pip-licenses` reports had no blank or `UNKNOWN` license fields. This is metadata inventory only.
- [x] Capture embedded license/notice documents for all six locked Python profiles, with package/version-preserving paths and per-file SHA-256 indexes. [Run #52479840755](https://github.com/AB772K/VoxRigor/actions/runs/52479840755) passed all six profiles; archive inspection confirmed 581 files across 169 profile-to-distribution records and no Python source/bytecode false positives. `sentencepiece 0.2.3` has an Apache-2.0 SPDX expression but no license file embedded in its installed distribution; a separately sourced copy of its upstream `v0.2.3` Apache-2.0 `LICENSE` is recorded in `docs/third_party_notices/sentencepiece-0.2.3/` and is included in the release notice archive. Its source/binary provenance and any bundled-component obligations remain for qualified human review. This collector does not establish legal completeness or redistribution rights.
- [x] Validate imports for all six dependency profiles, confirm the core-only profile excludes optional ML frameworks, and validate example-plugin entry-point metadata without importing plugin code; [run #52157651761](https://github.com/AB772K/VoxRigor/actions/runs/52157651761) passed all six jobs.
- [x] Run the optional real ECAPA-TDNN and AASIST-L checkpoint smoke workflow on the release-candidate code; [run #52157651727](https://github.com/AB772K/VoxRigor/actions/runs/52157651727) passed both jobs with generated non-human audio. This validates runtime execution only, not biometric accuracy.
- [ ] Complete the human review of exact license texts, bundled native-library notices, transitive package terms, optional model/runtime terms, checkpoints, datasets, base image and redistribution requirements. A reviewer-prepared memorandum received on 2026-12-29 gives **conditional approval** for Apache-2.0 in principle; see [LICENSE_REVIEW_2026-12-29.md](LICENSE_REVIEW_2026-12-29.md). Its outstanding conditions remain open and it is not blanket redistribution clearance.
- [x] Review all current GitHub Actions workflows: workflow-level token permission is limited to `contents: read` except separately scoped release work; used first-party actions are pinned to full commit SHAs and artifact retention is explicit.
- [ ] Configure and verify the two active GitHub tag rulesets for `refs/tags/v*` before creating a version tag: maintainer-only creation, plus update/deletion protection with no bypass actors. Importable templates and the required manual bypass-list review are documented in [Release Process](RELEASE_PROCESS.md); the repository query still reports no active rulesets as of 2026-12-29.
- [x] Decide package-index publishing scope: PyPI/package-index publication is deferred and is not part of the current Phase 8 release path. The implemented workflow creates GitHub drafts only; no package-index credentials or publisher are configured.

## Privacy and data handling

- [x] Audit raw-audio, derived-embedding, staged-input, report, log and artifact handling against the privacy model; see [Privacy and Data Handling](PRIVACY_AND_DATA_HANDLING.md) and the source/test review.
- [x] Verify that the protocol report excludes access tokens, Authorization headers and fixture proofs, and that default inference/benchmark artifacts exclude raw audio paths, waveform arrays and embedding vectors; regression tests cover these guarantees. Plugin stderr is only size-limited, not content-redacted.
- [x] Make consent, provenance, operator-managed retention and deletion guidance visible in [Getting Started](GETTING_STARTED.md) and the privacy review.
- [x] Document residual privacy risks, including linkable hashes/IDs/scores, plugin-generated artifacts/diagnostics, no automatic retention scheduler, no at-rest encryption and no secure erasure.

## Packaging and release engineering

- [x] Build wheel and source distributions from a clean checkout; validate metadata and SHA-256 checksums in [run #52156231924](https://github.com/AB772K/VoxRigor/actions/runs/52156231924).
- [x] Install wheel and sdist in fresh isolated environments and run `pip check`, package metadata/import checks and core CLI `--help` smoke tests on Ubuntu and Windows with Python 3.11–3.13; see [run #52156231924](https://github.com/AB772K/VoxRigor/actions/runs/52156231924).
- [x] Complete the six-profile optional dependency import/metadata matrix. All six profiles passed on the current merged `main` commit in [run #52160217431](https://github.com/AB772K/VoxRigor/actions/runs/52160217431); the earlier release-candidate import/metadata run also passed in [run #52157651761](https://github.com/AB772K/VoxRigor/actions/runs/52157651761).
- [x] Implement a manually dispatched, draft-only release workflow that requires five successful tag-specific workflows (core CI, six-profile SBOM/OSV, package validation, live Podman and real-model smoke) before rebuilding assets; only the draft-creation job receives `contents: write`. See [draft-release.yml](../.github/workflows/draft-release.yml) and [Release Process](RELEASE_PROCESS.md). A first tag-based end-to-end execution remains pending.
- [x] Refuse to build release assets when the PEP 440 tag version differs from `pyproject.toml`.
- [x] Define release provenance metadata, SHA-256 asset checksums, semantic version/pre-release tagging, and rollback/retraction policy in [Release Process](RELEASE_PROCESS.md). The provenance manifest is not a cryptographic attestation.
- [x] Bundle all six tag-specific Python dependency profiles' SBOMs, exact resolutions, package-license metadata, OSV reports and the six committed Ubuntu/Python 3.11 reference locks into the draft release assets, with SHA-256 checksums.
- [x] Draft release notes include links to the known-limitations register and release process; publishing remains a manual maintainer action.

## Documentation and independent validation

- [x] Review installation, getting-started, platform support, plugin security, research workflows and known limitations for consistency. The December 28, 2026 pass reconciled the README, roadmap, getting-started guide, supported-environment matrix, known-limitations register, end-to-end examples and plugin worker security-boundary wording.
- [x] Add end-to-end examples for score evaluation, audio robustness, local protocol testing and the experimental Linux isolated-plugin path in [END_TO_END_EXAMPLES.md](END_TO_END_EXAMPLES.md).
- [ ] Obtain independent review of the security boundary, reproducibility and release claims; record feedback and resolutions.
- [x] Repository owner explicitly accepted the candidate v1.0 supported scope and limitations on 2026-12-30; see [V1.0 Scope Acceptance](V1_0_SCOPE_ACCEPTANCE.md). This closes the owner scope-decision item only; it is not legal clearance, independent security review or release authorization.

- [ ] Run the first end-to-end draft-release workflow with an authorized pre-release tag after the tag-triggered gate workflows pass.

## Exit gate

Phase 8 is complete only when every applicable item above is checked, release artifacts are reproducibly built, the supported platform matrix is accurate, high-severity supply-chain/privacy issues are resolved or explicitly accepted, and independent review finds no unsupported security or compliance claims.


## Current main-branch validation (2026-12-28)

The latest merged main commit at this historical evidence point was `5e5cf3d43b920c7e0bd277b51b4fc75d92114e53`. Its completed push workflows report:
- Core CI, all six Ubuntu/Windows × Python 3.11–3.13 jobs: [run #52160217464](https://github.com/AB772K/VoxRigor/actions/runs/52160217464).
- Six-profile dependency SBOM/OSV and import/metadata checks: [run #52160217431](https://github.com/AB772K/VoxRigor/actions/runs/52160217431).
- Wheel/sdist packaging and clean installation checks: [run #52160217486](https://github.com/AB772K/VoxRigor/actions/runs/52160217486).
- Live Linux rootless-Podman worker integration: [run #52160217474](https://github.com/AB772K/VoxRigor/actions/runs/52160217474).

The optional real-model smoke workflow passed both ECAPA-TDNN and AASIST-L jobs on the release-candidate PR head in [run #52159673277](https://github.com/AB772K/VoxRigor/actions/runs/52159673277), using generated non-human audio. This is runtime-only evidence; it does not establish biometric accuracy or generalization. The run's PR head was subsequently merged through PR #72.

The remaining unchecked items at this historical evidence point were deliberate release gates, not known failing CI: exact human license/redistribution review; repository tag protection; independent review; final v1.0 requirement confirmation; and the first tag-specific gate plus draft-release execution. No stable release or package-index publication is authorized by these passing checks.


## Current merged-main evidence after PRs #74 and #75 (2026-12-28)

The current main branch includes the documentation reconciliation, the 90% core-coverage gate and its regression tests, and the third-party license review register:
- PR #73 — [reconcile Phase 8 release status](https://github.com/AB772K/VoxRigor/pull/73), merged as `d17e62bae886f5d7fba4a3b905f826fdc9b7a8db`.
- PR #74 — [enforce 90% core business-logic line coverage](https://github.com/AB772K/VoxRigor/pull/74), merged as `74ac583e59ee48422b960a90cb5ef896cc2f9521`. All six Ubuntu/Windows × Python 3.11–3.13 jobs passed in [run #52284716626](https://github.com/AB772K/VoxRigor/actions/runs/52284716626). The three Ubuntu jobs each measured 90.40% (5,111/5,654 executable lines across 43 modules); the full project suite reported 723 passed and 25 skipped per Ubuntu job. Windows jobs passed the full tests and existing combined coverage threshold.
- PR #75 — [add the third-party license review register](https://github.com/AB772K/VoxRigor/pull/75), merged as `f2dede2b508f2cbafefc6bb626f0c26bde6d3b2c`. Its six-job CI matrix passed in [run #52284870134](https://github.com/AB772K/VoxRigor/actions/runs/52284870134). The register inventories 71 unique Python distributions across six installation profiles and highlights native-library, model/checkpoint, dataset and container notice review. Human approval remains outstanding.

The latest repository commit is `f2dede2b508f2cbafefc6bb626f0c26bde6d3b2c`. Phase 8 remains in progress. The remaining release blockers are human license/redistribution approval, a `refs/tags/v*` repository ruleset, independent security/reproducibility review, final v1.0-scope confirmation and the first successful tag-specific validation followed by a manually dispatched draft release. Package-index publication is deferred; no stable release is authorized.


## Dependency lock validation evidence (2026-12-28)

PR #77 passed all four workflows on the same head commit: [CI #52287713506](https://github.com/AB772K/VoxRigor/actions/runs/52287713506), [six-profile dependency SBOM/OSV #52287713529](https://github.com/AB772K/VoxRigor/actions/runs/52287713529), [distribution build and 12 fresh-install combinations #52287713482](https://github.com/AB772K/VoxRigor/actions/runs/52287713482), and [live Linux rootless-Podman integration #52287713494](https://github.com/AB772K/VoxRigor/actions/runs/52287713494). The six Ubuntu/Python 3.11 profile locks matched the installed third-party package set exactly; all six OSV queries returned no known vulnerability for the exact versions scanned. The Ubuntu/Python 3.11–3.13 CI jobs also passed the 90% core business-logic line-coverage gate; Python 3.11 measured 90.44% (5,134/5,677 executable lines across 44 modules), with the standard combined project coverage at 86.26% and 730 tests passed / 25 skipped. The remaining Phase 8 exit blockers are human legal/redistribution review, tag ruleset protection, independent review, final v1.0 scope confirmation and the first authorized tag-specific draft release.

## Audited implementation and dependency baseline (2026-12-28)

The last implementation/dependency change for this release candidate is `93fe4d96ea329824ad25804ba1c72b712f05eecf`. Its four post-merge workflows all completed with `success` on this exact commit:
- Six-environment Ubuntu/Windows × Python 3.11–3.13 CI: [run #52289100364](https://github.com/AB772K/VoxRigor/actions/runs/52289100364).
- Six-profile dependency lock, SBOM, license-metadata and OSV audit: [run #52289100496](https://github.com/AB772K/VoxRigor/actions/runs/52289100496).
- Wheel/sdist build and fresh-environment package validation: [run #52289100358](https://github.com/AB772K/VoxRigor/actions/runs/52289100358).
- Live Linux rootless-Podman worker integration, including the real isolation boundary probe: [run #52289100375](https://github.com/AB772K/VoxRigor/actions/runs/52289100375).

The Ubuntu/Python 3.11 core-logic report measured 90.44% (5,134/5,677 executable lines across 44 modules); Ubuntu/Python 3.11–3.13 all passed the dedicated 90% gate. The six committed Ubuntu/Python 3.11 reference profiles matched their exact installed third-party package sets and the six OSV scans succeeded.

## Documentation-only follow-up validation (2026-12-28)

PR #78 ([status-documentation refresh](https://github.com/AB772K/VoxRigor/pull/78)) was merged as `455c1826303ebff750092ceccf053cab845751ff`. It changed only `README.md`, `docs/ROADMAP.md`, this acceptance record and the Phase 8 implementation record. It did not change runtime source, tests, dependency locks or workflow definitions. All three fresh push workflows completed successfully on that exact main commit:
- Six-environment Ubuntu/Windows × Python 3.11–3.13 CI: [run #52331789592](https://github.com/AB772K/VoxRigor/actions/runs/52331789592).
- Wheel/sdist build and fresh-environment package validation, including all 12 installation combinations: [run #52331789437](https://github.com/AB772K/VoxRigor/actions/runs/52331789437).
- Live Linux rootless-Podman worker integration and actual boundary probe: [run #52331789448](https://github.com/AB772K/VoxRigor/actions/runs/52331789448).

The dependency/SBOM/OSV run was not repeated on this documentation-only commit because no dependency, package, source or supply-chain workflow input changed; the latest exact lock audit remains [run #52289100496](https://github.com/AB772K/VoxRigor/actions/runs/52289100496) on the implementation/dependency baseline.

These green runs complete the automated validation work for the current documentation follow-up. They do **not** close the human release gates: license/redistribution approval, repository tag protection, independent review, final v1.0 scope acceptance and the first authorized immutable tag-specific validation plus draft-release dispatch remain unchecked. No version tag, public release or package-index publication has been created. Phase 9 remains blocked until the Phase 8 exit criteria are closed.


## Conditional licensing assessment received (2026-12-29)

A reviewer-prepared repository licensing assessment was supplied to the project owner. It concludes that Apache-2.0 is appropriate in principle for original VoxRigor code and project-authored materials, subject to Apache-2.0 conditions and third-party notices. It explicitly leaves package/native-library notices, model and checkpoint redistribution, dataset terms, independently licensed plugins and worker-image operating-system package notices for further verification. The assessment copy did not provide reviewer identity/qualifications or exact artifact revision identifiers. The license acceptance item remains unchecked pending resolution of those conditions. No model, dataset or third-party artifact redistribution permission is inferred from this conditional decision.


## Post-merge validation of PR #81 (2026-12-29)

PR #81 merged as `569fca7336097f3c66ced83760533fbbd4301dd1`. The post-merge six-environment CI matrix passed in [run #52373257995](https://github.com/AB772K/VoxRigor/actions/runs/52373257995), and the live Linux rootless-Podman image/SBOM/Grype/isolation-boundary workflow passed in [run #52373258039](https://github.com/AB772K/VoxRigor/actions/runs/52373258039). The release-gate verifier fix is merged and validated.

These results do not close the remaining release-gate items. The third-party licensing conditions in the conditional assessment, `refs/tags/v*` tag protection, independent security/reproducibility review, explicit final v1.0 scope acceptance, and the first immutable tag-specific validation plus manual draft-release inspection remain open. No version tag, public release or package-index publication has been created. Phase 9 remains blocked.


## Embedded dependency notice capture — engineering complete (2026-12-29)

The six-profile notice-capture implementation is complete and merged. The pull-request run [#52479840755](https://github.com/AB772K/VoxRigor/actions/runs/52479840755) completed successfully for all six profiles. Inspection of the retained profile archives found 581 license/notice files across 169 profile-to-distribution records; 168 distributions had an embedded notice file. The sole distribution without an embedded notice was `sentencepiece 0.2.3` in the speaker profile. Its separately sourced upstream `v0.2.3` Apache-2.0 `LICENSE`, source tag and blob metadata are retained under `docs/third_party_notices/sentencepiece-0.2.3/` and packaged separately as a manual notice. This does not prove that the installed PyPI wheel was built from that upstream source tag.

- PR #83 merged as `c5c812582fb998e69d5f93acb820b257c6c98122`. Its post-merge CI [#52481119879](https://github.com/AB772K/VoxRigor/actions/runs/52481119879), six-profile dependency/SBOM [#52481119807](https://github.com/AB772K/VoxRigor/actions/runs/52481119807), package validation [#52481119823](https://github.com/AB772K/VoxRigor/actions/runs/52481119823) and live rootless-Podman integration [#52481119819](https://github.com/AB772K/VoxRigor/actions/runs/52481119819) all passed on the same merge commit.
- PR #84 merged as `955708ed332d348151da8f4c8f7201e93a4c3c2f`. Its post-merge CI [#52483129031](https://github.com/AB772K/VoxRigor/actions/runs/52483129031) and live rootless-Podman integration [#52483129084](https://github.com/AB772K/VoxRigor/actions/runs/52483129084) both passed on that exact commit.
- The current documentation-only main commit is `ecf4a08eb81635e9121e60fb1d3110228aaae394`; its six-environment CI [#52484393759](https://github.com/AB772K/VoxRigor/actions/runs/52484393759) passed. The comparison from `955708e` to this commit contains documentation changes only.

**Boundary:** the machine-capture engineering subtask is complete. The separate human license/redistribution acceptance item remains unchecked. Captured files and hashes do not establish native-binary component mapping, legal completeness, model/checkpoint rights, dataset permissions, plugin terms or worker-image redistribution permission. A qualified reviewer must resolve those exact items against the artifacts intended for release.

## Remaining Phase 8 exit gates (verified 2026-12-29)

- Qualified human license/redistribution review with reviewer identity/qualifications, exact artifact revisions, item-level findings and resolved notice/permission obligations.
- Configure and verify the repository ruleset for `refs/tags/v*`; the current GitHub ruleset query returned no rulesets.
- Independent security/reproducibility review with findings and resolutions recorded.
- Explicit owner acceptance of the supported v1.0 scope and its documented limitations.
- Only after those gates: create an authorized immutable pre-release tag, validate all five tag-specific workflows on its exact SHA, then manually dispatch and inspect the unpublished draft release.

No version tag or GitHub release exists. PyPI/package-index publication remains deferred. Phase 9 remains blocked until the Phase 8 exit gates are closed.


## Owner scope decision and Phase 9 authorization (2026-12-30)

The repository owner approved the candidate v1.0 scope and documented limitations in [V1_0_SCOPE_ACCEPTANCE.md](V1_0_SCOPE_ACCEPTANCE.md), based on main commit `b3dd3e8abe30865286fe1f728be2130aad51f214`. The explicit scope-acceptance checkbox above is therefore complete.

The owner also authorized internal Phase 9 research/engineering to proceed in parallel with the remaining Phase 8 publication gates. This changes the previous internal-development sequencing rule only. It does not close the qualified third-party licensing review, activate tag protection, replace independent security/reproducibility review, or authorize version tagging or public release.

The latest merged-main post-merge checks both passed on that base commit: six-environment CI [#52492602212](https://github.com/AB772K/VoxRigor/actions/runs/52492602212) and live Linux rootless-Podman integration [#52492602076](https://github.com/AB772K/VoxRigor/actions/runs/52492602076).
