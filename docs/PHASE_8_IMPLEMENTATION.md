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

Completed in the Phase 8 release-candidate work:
- Six-environment core CI (Ubuntu/Windows, Python 3.11–3.13) and the live Linux rootless-Podman worker suite.
- Six-profile Python SBOM, exact dependency resolution, license metadata and OSV audit; all six profile import/metadata smoke checks passed.
- Worker OCI image CycloneDX/SPDX/Syft SBOMs, Grype triage and recorded scope-limited disposition for the remaining standard-library findings.
- Internal privacy/data-handling source and test review.
- Wheel/sdist builds, checksums, clean installation, metadata/import and CLI smoke tests across the supported core OS/Python matrix.
- ECAPA-TDNN and AASIST-L non-human-audio runtime smoke tests.
- End-to-end walkthroughs and a manually dispatched, gated draft-only release workflow.

Still open:
- Human review and approval of exact package/native-library/model/checkpoint/dataset license and redistribution terms.
- GitHub tag protection, and a first tag-triggered validation plus draft-release dispatch.
- Documentation final pass over the complete repository.
- Independent security, reproducibility and release-claims review.
- Manual release approval; no stable v1.0 or PyPI publication is enabled.

No stable 1.0 release should be created until [Phase 8 acceptance criteria](PHASE_8_ACCEPTANCE.md) pass.


## 5. Phase 8 implementation record (2026-12-27)

Completed in the current release-candidate branch:
- Recorded the latest six-environment core regression result (#52103473531) and documented the supported environment boundaries in [SUPPORTED_ENVIRONMENTS.md](SUPPORTED_ENVIRONMENTS.md).
- Added a direct-dependency/build inventory in [DEPENDENCY_INVENTORY.md](DEPENDENCY_INVENTORY.md), including the optional extras, example plugin and the current worker-image build boundary.
- Added a per-profile Python dependency workflow for `core`, `audio`, `speaker`, `pad-onnx`, `dev` and `example-plugin`. The workflow uses pinned scanner versions, produces CycloneDX 1.7 JSON SBOMs, and runs strict `pip-audit` scans against the isolated profile environments.
- Pinned the existing GitHub Actions checkout, Python setup and artifact upload actions used by the CI, Podman, model-smoke and deferred Hyper-V workflows to verified full commit SHAs. Workflow permissions remain read-only where those jobs need only repository contents.
- Expanded the Podman integration path filters so release-candidate documentation/workflow changes also trigger a fresh live Linux worker run.

Historical planning snapshot from the initial Phase 8 implementation (2026-12-27). Its pending bullets were subsequently superseded by Sections 8–12 and the current status snapshot at the end of this document: the six-profile SBOM/import checks, worker-image SBOM/Grype scan, privacy review, package validation and draft-only release automation have since been implemented and passed their documented checks. Human license/redistribution review, tag protection, first tag-specific draft-release execution and independent review remain open.


## 6. Phase 8 privacy and data-handling review (2026-12-27)

Completed a repository source and test review for local audio decoding, ECAPA/AASIST inference outputs, digital-condition generation, benchmark/report serialization, loopback protocol requests/reports and isolated-worker staging/artifact handling.

The review is documented in [PRIVACY_AND_DATA_HANDLING.md](PRIVACY_AND_DATA_HANDLING.md). It records the data flow for raw recordings, embeddings, scores, hashes, pseudonymous IDs, condition WAVs, caches, protocol tokens, worker staging, diagnostics and exported plugin artifacts. It explicitly distinguishes local audio processing from explicit network fetches used for model/package/container dependencies.

Regression coverage was strengthened so the inference sidecar and generated benchmark report are asserted not to contain source audio paths, the full local input directory, waveform data or embedding arrays. Existing protocol tests assert that serialized and written reports omit access tokens, fixture proofs and Authorization-header content; existing audio-condition tests assert that the condition sidecar omits original source paths and waveform data, and existing failure-path tests check temporary output cleanup.

Privacy acceptance items are marked complete for the reviewed implementation and documented controls. This is an internal code-path review, not an external privacy audit or legal compliance determination. Residual limitations remain: consent/legal authority are not technically enforced; scores, IDs and hashes can remain linkable; plugin stderr is capped but not universally content-redacted; operator-selected outputs/caches persist until deleted; no automatic retention scheduler, at-rest encryption or secure-erasure feature is provided.


## 7. Phase 8 supply-chain implementation and evidence (2026-12-27)

### Python dependency profiles
- Added direct dependency and resolved environment inventory for six isolated profiles: core, audio, speaker, PAD/ONNX, dev and example plugin.
- Each profile now runs `pip check`, generates a CycloneDX 1.7 SBOM, captures exact installed versions, exports a `pip-licenses` JSON inventory and audits the exact third-party package versions against OSV without re-resolving the environment.
- Initial scans identified two distinct setuptools issues in `79.0.1`: CVE-2026-59890 (fixed in 83.0.0) and GHSA-xmj3-9gf7-h52w (fixed in 84.1.0). The duplicated CVE alias in pip-audit's output was not counted as a third distinct issue.
- The project, example-plugin build requirements and every scanner profile now require/upgrade `setuptools>=84.1.0`.
- Post-remediation profile scan [#52107705709](https://github.com/AB772K/VoxRigor/actions/runs/52107705709) passed all six environments. The six artifacts resolve setuptools 84.2.1, report no OSV advisories for the exact third-party versions scanned, and include CycloneDX SBOMs and pip-licenses inventories with no blank or UNKNOWN license fields among pip-managed packages.
- The profile artifacts are evidence of those exact resolutions/advisory results at scan time, not a guarantee that no vulnerabilities exist.

### GitHub Actions workflow security review
- Reviewed the seven current workflows under `.github/workflows`.
- The CI, dependency-audit, package-validation, Podman and model-smoke workflows use explicit least-privilege read permissions; the draft-release workflow scopes `contents: write` to its final draft-creation job.
- First-party checkout, setup-python and artifact actions are pinned to full commit SHAs, and artifact retention is explicit where artifacts are uploaded.
- No PyPI or other package-index publisher, credential or publication step is configured. The draft workflow creates an unpublished GitHub draft only.
- A `refs/tags/v*` repository ruleset is still absent and must be configured by a repository maintainer before the first release tag.

### Worker image SBOM and vulnerability pipeline
- Extended the Linux rootless-Podman release-candidate workflow to save the exact worker image as an OCI archive and capture base-image and image digests.
- Added checksum-verified Syft 1.58.0 and Grype 0.124.0 scanners, CycloneDX, SPDX and Syft JSON SBOM generation, and a Grype scan gate for high/critical findings.
- Full Grype JSON and image SBOM outputs are retained as a 30-day CI artifact even when the severity gate fails. The image scan and live worker tests must complete successfully for the release-candidate Podman acceptance item to be closed. Medium/low findings also require review from the full report.

### License review
- Per-profile package-license metadata is now retained, but it is not legal clearance. NumPy wheel license text identifies bundled OpenBLAS/LAPACK components and GCC runtime libraries with their own license/exception terms. The Torch metadata includes multiple license expressions. A human must review exact upstream notices and redistribution conditions, as well as model, checkpoint, dataset and base-image terms.


## 8. Release-candidate supply-chain, packaging and regression evidence (2026-12-27)

Release-candidate implementation evidence (the relevant source code is unchanged by the latest documentation/release-workflow commits):
- Core CI [#52156231944](https://github.com/AB772K/VoxRigor/actions/runs/52156231944): all six Ubuntu/Windows × Python 3.11–3.13 jobs passed.
- Python SBOM and OSV audit [#52156231906](https://github.com/AB772K/VoxRigor/actions/runs/52156231906): all six profiles passed and retained per-profile CycloneDX, license and exact-resolution artifacts.
- Clean distribution build/install [#52156231924](https://github.com/AB772K/VoxRigor/actions/runs/52156231924): wheel and sdist built from checkout, metadata and checksums validated, then installed into clean environments on Ubuntu and Windows with Python 3.11–3.13. Each install ran `pip check`, import/metadata verification and CLI help smoke.
- Linux worker integration [#52156231952](https://github.com/AB772K/VoxRigor/actions/runs/52156231952): the current job has passed the image build, non-root smoke, explicit worker protocol bootstrap, all SBOM/Grype steps and the real isolation suite; the workflow completed successfully, including the 19 live rootless-Podman integration probes. The retained current-head artifact is `17993959540`.

The worker SBOM report contains 10 CPython 3.13.18 matches (7 Medium, 2 Low, 1 Negligible) and no High/Critical finding. The Linux-only applicability assessment and scope-limited residual-risk disposition are recorded in [SUPPLY_CHAIN_REVIEW.md](SUPPLY_CHAIN_REVIEW.md) and [DEPENDENCY_INVENTORY.md](DEPENDENCY_INVENTORY.md). This disposition applies only to the experimental worker with network egress disabled; it is not a claim that CPython is patched or that the worker is production-safe.

The new `Build and validate Python distributions` workflow checks the source distribution as well as the wheel; it verifies the checksums and tests the installed CLI. The package workflow's clean install checks do not replace optional real-model evaluation or independent release review.

Remaining exit blockers include exact license/redistribution review, release tag/credential permissions, optional model integration coverage, a reviewed release workflow/provenance/rollback plan, documentation consistency, and an independent security/reproducibility review. Stable v1.0 remains blocked.


## 9. End-to-end examples and optional profile import checks

Added [END_TO_END_EXAMPLES.md](END_TO_END_EXAMPLES.md) with copyable workflows for:
- synthetic offline ASV/PAD score fixture evaluation and the correct interpretation boundary;
- local audio trial scoring and benchmark reporting;
- digital audio condition generation, scoring and condition-stratified reporting;
- loopback-only protocol/API assessment against the fixed reference fixture; and
- demo plugin metadata discovery and the experimental native-Linux isolated worker.

The Python dependency-profile workflow now also runs `scripts/validate_dependency_profile.py` after installing each isolated profile. This verifies imports for core, audio, speaker, PAD/ONNX and development modules, confirms heavyweight ML packages are absent from core-only installation, and verifies the demo plugin's entry-point metadata without loading plugin code. The six-profile run [#52157651761](https://github.com/AB772K/VoxRigor/actions/runs/52157651761) passed all six import/metadata checks.


## 10. Model, profile and release automation validation

- Added the pinned optional real-model smoke workflow to pull-request and version-tag triggers. On release-candidate commit `3c1598ca94b9d8346418a372c0362daf0fdea4a8`, [run #52157651727](https://github.com/AB772K/VoxRigor/actions/runs/52157651727) completed successfully for both ECAPA-TDNN and AASIST-L. It uses generated non-human audio and verifies runtime execution only; it does not validate biometric accuracy.
- Added `scripts/validate_dependency_profile.py` and a matrix step in the six-profile dependency workflow. It imports the required modules for each profile, verifies optional ML packages are absent from core-only installation, and reads example plugin entry-point metadata without loading plugin code. The six-profile matrix [run #52157651761](https://github.com/AB772K/VoxRigor/actions/runs/52157651761) subsequently completed successfully for all six profiles; the current merged-main rerun is [#52160217431](https://github.com/AB772K/VoxRigor/actions/runs/52160217431).
- Added [RELEASE_PROCESS.md](RELEASE_PROCESS.md) and `.github/workflows/draft-release.yml`. Version-tag pushes trigger the required validation workflows. A manually dispatched draft-release run checks completed success for all five workflows on the exact tag name and commit SHA, rebuilds wheel/sdist, writes `SHA256SUMS` and `BUILD_PROVENANCE.json`, and creates an unpublished GitHub draft. The build manifest is metadata only, not a signed attestation; there is no PyPI publication step.
- The repository currently has no tag ruleset. Authorized maintainers must configure protection for `refs/tags/v*` before creating a release tag. The first tag-triggered end-to-end release workflow run has not been performed, so the release workflow acceptance remains provisional.


## 11. Validation of optional profiles and draft release workflow

- Six-profile dependency audit [#52157651761](https://github.com/AB772K/VoxRigor/actions/runs/52157651761) completed successfully. The added profile validation step passed for core, audio, speaker, PAD/ONNX, dev and example-plugin; core confirmed no optional ML runtimes were installed, and plugin metadata was checked without importing the plugin package.
- Optional real-model smoke run [#52157651727](https://github.com/AB772K/VoxRigor/actions/runs/52157651727) passed both ECAPA-TDNN and AASIST-L jobs on release-candidate commit `3c1598ca94b9d8346418a372c0362daf0fdea4a8`, using generated non-human audio. This remains runtime-smoke evidence only.
- Added a manual draft-release workflow [`.github/workflows/draft-release.yml`](../.github/workflows/draft-release.yml) and its [release procedure](RELEASE_PROCESS.md). Five tag-specific workflows are required before a draft can be created; the workflow rebuilds wheel/sdist and uploads checksums and a build provenance metadata record, not a signed attestation.
- Version tags now trigger core CI, six-profile SBOM/OSV, package validation, live Podman and model smoke workflows. A first real version-tag run and draft-release dispatch remain untested; the repository has no tag ruleset, so tag protection remains an owner-side prerequisite.


The draft-release workflow also parses the selected tag and the package's `pyproject.toml` version with `packaging.version.Version`. It fails closed if the tag does not match the package version, preventing a draft whose GitHub tag and wheel/sdist metadata disagree.


The tag verification gate now selects the latest run attempt for each required workflow on the exact tag/commit and fails when the latest attempt is not completed successfully; an older successful run cannot satisfy the gate after a later failure. The build phase also compares the PEP 440 version in the tag with the version declared in `pyproject.toml` before building the release assets.


The draft release asset workflow now downloads the six dependency-profile artifacts from the exact successful tag-specific SBOM run. It verifies one resolution file, CycloneDX SBOM, license inventory and OSV report for each profile, then packages all profile evidence in `VOXRIGOR_PYTHON_PROFILE_EVIDENCE.zip`. The wheel, sdist, profile-evidence ZIP and `BUILD_PROVENANCE.json` are covered by the release `SHA256SUMS` file. This retains the scanned exact dependency sets with the draft, beyond the 30-day GitHub Actions artifact retention window.


## 12. Latest PR-head verification (2026-12-27)

On PR head `72a7489ffa95857aa6930e5f28e515ed0001fd7d`, all five required workflows passed:
- Core CI [#52158823177](https://github.com/AB772K/VoxRigor/actions/runs/52158823177): six Ubuntu/Windows × Python 3.11–3.13 jobs passed.
- Python dependency SBOM/OSV [#52158823202](https://github.com/AB772K/VoxRigor/actions/runs/52158823202): all six profiles passed, including module import and plugin entry-point metadata checks.
- Model smoke [#52158823199](https://github.com/AB772K/VoxRigor/actions/runs/52158823199): ECAPA-TDNN and AASIST-L jobs passed.
- Package validation [#52158823190](https://github.com/AB772K/VoxRigor/actions/runs/52158823190): clean wheel/sdist builds, metadata, checksums and all 12 OS/Python install combinations passed.
- Live rootless Podman [#52158823170](https://github.com/AB772K/VoxRigor/actions/runs/52158823170): image rebuild, non-root smoke, protocol bootstrap, SBOM generation, Grype gate and actual isolation tests all passed.

The release workflow now packages all six tag-specific Python dependency profile artifacts into `VOXRIGOR_PYTHON_PROFILE_EVIDENCE.zip` and includes it in the release SHA-256 manifest. The workflow's first real tag-specific run/draft dispatch is still pending.


The release gate now explicitly requires tag-push event runs (`event == push`) for all five required workflows, in addition to matching tag ref name and exact commit SHA. Pull-request, manual and unrelated branch runs cannot satisfy the tag gate.


## 13. Main-branch status before PRs #74 and #75 (2026-12-28)

Phase 8 remains active. PR #72 was merged to `main` as commit `5e5cf3d43b920c7e0bd277b51b4fc75d92114e53`. Current main-branch validation is green:
- Core CI: [#52160217464](https://github.com/AB772K/VoxRigor/actions/runs/52160217464).
- Six-profile dependency SBOM/OSV and import/metadata validation: [#52160217431](https://github.com/AB772K/VoxRigor/actions/runs/52160217431).
- Wheel/sdist packaging and fresh installation validation: [#52160217486](https://github.com/AB772K/VoxRigor/actions/runs/52160217486).
- Live rootless-Podman integration: [#52160217474](https://github.com/AB772K/VoxRigor/actions/runs/52160217474).
- Optional ECAPA-TDNN and AASIST-L runtime smoke: [#52159673277](https://github.com/AB772K/VoxRigor/actions/runs/52159673277), passed on the release-candidate PR head with generated non-human audio. It is not biometric-accuracy evidence.

The current remaining gates are:
- Human review of exact package, native-library, model/checkpoint, dataset and base-image license texts and redistribution terms.
- A repository ruleset protecting `refs/tags/v*`; none was present during the December 28 review.
- Independent security/reproducibility review and recorded findings/resolutions.
- Final confirmation that each applicable v1.0 requirement passes and that the public release claims stay within tested scope.
- The first authorized version-tag validation run followed by a manual draft-release dispatch.

The project has deliberately deferred PyPI/package-index publishing. The release workflow remains draft-only, and no stable release is created by this phase until all applicable acceptance gates pass. Do not start Phase 9 while these Phase 8 exit gates remain open.


## 14. Coverage gate and license-review register (2026-12-28)

### Core business-logic coverage

PR #74 added `scripts/check_core_line_coverage.py`, a dedicated line-only coverage gate for supported core business logic. It runs on the canonical Ubuntu matrix for Python 3.11, 3.12 and 3.13. CLI entry-point wrappers and the unregistered, fail-closed Windows isolation prototypes are excluded from this *core logic* metric; all source remains in the ordinary project-wide test/coverage report. The existing 85% combined branch-aware project coverage floor is unchanged and continues to run across Ubuntu and Windows.

On PR #74 [CI run #52284716626](https://github.com/AB772K/VoxRigor/actions/runs/52284716626), all six Ubuntu/Windows × Python 3.11–3.13 jobs passed. The three Ubuntu reports each measured 90.40% (5,111/5,654 executable lines across 43 modules). Each Ubuntu run reported 723 passed, 25 skipped and 14 warnings; the existing whole-repository combined coverage result was 86.21–86.22%. Windows jobs passed the full suite and project-wide coverage floor. This platform split reflects the supported product boundary: the experimental isolated worker is Linux-only, and Windows isolation remains unsupported and fail-closed.

### License inventory and human review boundary

PR #75 [CI run #52284870134](https://github.com/AB772K/VoxRigor/actions/runs/52284870134) passed all six Ubuntu/Windows × Python 3.11–3.13 jobs and merged the new [Third-Party License and Redistribution Review Register](THIRD_PARTY_LICENSE_INVENTORY.md). It inventories 71 unique Python distributions from 176 profile-to-distribution records across the six dependency profiles, preserves the package-license metadata and identifies higher-priority review subjects, including NumPy/SciPy bundled native libraries, PyTorch's composite license expression, MPL/composite-license packages, optional models/checkpoints, datasets and the worker base image.

The register remains the item-level evidence index. A reviewer-prepared assessment received on 2026-12-29 gives **conditional approval** for Apache-2.0 in principle for original VoxRigor materials; the full memorandum is recorded in [LICENSE_REVIEW_2026-12-29.md](LICENSE_REVIEW_2026-12-29.md). It does not verify or authorize redistribution of the exact third-party wheels/native components, model checkpoints, datasets, third-party plugins or worker-image OS packages. The supplied copy did not identify the reviewer or exact artifact revisions, and those details are not inferred. The acceptance item therefore remains unchecked pending resolution of the individual conditions.

### Current remaining Phase 8 gates

- Complete human license and redistribution approval using the new register.
- Configure and verify a repository ruleset protecting `refs/tags/v*`; no ruleset was present in the December 28 review.
- Obtain independent security/reproducibility review and record findings/resolutions.
- Confirm all requirements applicable to the declared v1.0 scope pass and public claims remain within tested limits.
- Run the five tag-specific validation workflows on an authorized immutable pre-release tag, then dispatch and inspect the draft-release workflow.
- PyPI/package-index publication remains intentionally deferred. The existing automation is draft-only and does not publish packages.

Phase 8 remains active until the applicable exit gates are closed. No Phase 9 implementation is started while the stable-release phase remains incomplete.


## 15. Audited dependency reference locks (2026-12-28)

Six exact-version third-party reference locks are added under `requirements/locks/ubuntu-py311` for `core`, `audio`, `speaker`, `pad-onnx`, `dev` and `example-plugin`. The initial versions derive from the successful profile resolutions retained in [run #52160217431](https://github.com/AB772K/VoxRigor/actions/runs/52160217431). The lock files omit first-party VoxRigor distributions because the tag-specific workflow builds those wheels from the exact source checkout and installs them separately with `--no-deps`.

The supply-chain workflow now installs the locked third-party versions without re-resolving dependencies, installs the first-party wheels, runs `pip check`, validates profile imports/entry-point metadata and runs `scripts/validate_dependency_lock.py` to compare every installed third-party package name/version with the committed lock before generating SBOM, license and OSV evidence. A missing package, unexpected package, unpinned entry or version mismatch fails the job. The speaker profile uses the exact CPU-only PyTorch/TorchAudio versions from the official CPU index.

These are reference version locks for Ubuntu Linux x86_64 / CPython 3.11. They are not wheel-hash locks and do not force identical transitive resolutions on Windows, macOS, Python 3.12 or Python 3.13. Those environments remain covered by the full CI/package-install compatibility matrix. The tag-specific draft-release evidence archive includes the six locks with the exact per-tag SBOM/resolution/license/OSV outputs. The scope and update procedure are documented in [requirements/locks/README.md](../requirements/locks/README.md).

The lock-validation acceptance item passed in [six-profile dependency SBOM/OSV run #52287713529](https://github.com/AB772K/VoxRigor/actions/runs/52287713529); all six exact lock comparisons and OSV scans succeeded. The same PR passed [six-environment CI #52287713506](https://github.com/AB772K/VoxRigor/actions/runs/52287713506), [package validation #52287713482](https://github.com/AB772K/VoxRigor/actions/runs/52287713482) and [live Podman integration #52287713494](https://github.com/AB772K/VoxRigor/actions/runs/52287713494).


## 16. Locked profile validation and release-candidate checks (2026-12-28)

PR #77 completed the committed reference-lock workflow. All six reference locks matched the exact third-party resolution in [run #52287713529](https://github.com/AB772K/VoxRigor/actions/runs/52287713529): core 14 packages, audio 19, PAD/ONNX 36, example plugin 14, dev 36 and speaker 50. Each job generated its CycloneDX SBOM and license report; all six OSV audits returned no known vulnerability for the exact queried versions. This is time-scoped scanner evidence, not a guarantee against future advisories.

All four validation workflows passed on the same PR head: six-platform CI [#52287713506](https://github.com/AB772K/VoxRigor/actions/runs/52287713506), wheel/sdist build plus 12 fresh-install combinations [#52287713482](https://github.com/AB772K/VoxRigor/actions/runs/52287713482), and live rootless-Podman image/scan/boundary validation [#52287713494](https://github.com/AB772K/VoxRigor/actions/runs/52287713494), in addition to the dependency audit. Ubuntu/Python 3.11–3.13 each passed the 90% core line-coverage threshold. Python 3.11 measured 90.44% (5,134/5,677 lines across 44 modules) and the standard whole-project combined coverage was 86.26%; its suite reported 730 passed and 25 skipped. The added lock parser now lives in `src/voxrigor/dependency_lock.py`, with its CLI wrapper in `scripts/validate_dependency_lock.py` and direct unit tests.

Phase 8 remains active solely for release-governance and human-review gates: exact license/redistribution approval, the `refs/tags/v*` tag ruleset, independent security/reproducibility review, final v1.0-scope acceptance, and the first immutable tag-based validation followed by a manual draft-release dispatch. The project has not published stable v1.0 and has not started Phase 9.

## 17. Audited implementation and dependency baseline (2026-12-28)

The last implementation/dependency change for this release candidate is `93fe4d96ea329824ad25804ba1c72b712f05eecf`. All four push-triggered validation workflows completed successfully against this exact SHA:
- [Core CI #52289100364](https://github.com/AB772K/VoxRigor/actions/runs/52289100364) — all six Ubuntu/Windows × Python 3.11–3.13 jobs.
- [Dependency SBOM/OSV #52289100496](https://github.com/AB772K/VoxRigor/actions/runs/52289100496) — all six locked profiles.
- [Package build/install #52289100358](https://github.com/AB772K/VoxRigor/actions/runs/52289100358) — wheel and source distribution validation.
- [Linux rootless-Podman integration #52289100375](https://github.com/AB772K/VoxRigor/actions/runs/52289100375) — live worker boundary and cleanup validation.

The Ubuntu/Python 3.11 run measured 90.44% core business-logic line coverage (5,134/5,677 executable lines across 44 modules); Ubuntu/Python 3.11–3.13 all passed the 90% threshold. The lock audit revalidated the six exact-version Ubuntu/Python 3.11 reference profiles.

## 18. Documentation-only follow-up verification (2026-12-28)

PR #78 was merged as `455c1826303ebff750092ceccf053cab845751ff`, changing only four documentation files. No runtime source, tests, dependency locks or workflow definitions changed. The fresh main-branch checks all passed on that exact commit:
- [Core CI #52331789592](https://github.com/AB772K/VoxRigor/actions/runs/52331789592) — all six Ubuntu/Windows × Python 3.11–3.13 jobs.
- [Package build/install #52331789437](https://github.com/AB772K/VoxRigor/actions/runs/52331789437) — all 12 wheel/sdist installation combinations.
- [Linux rootless-Podman integration #52331789448](https://github.com/AB772K/VoxRigor/actions/runs/52331789448) — image build, SBOM, Grype scan and live boundary probe.

The six-profile SBOM/OSV validation was not repeated for this documentation-only update; the latest exact lock audit remains [run #52289100496](https://github.com/AB772K/VoxRigor/actions/runs/52289100496) on the unchanged implementation/dependency baseline.

These automated checks do not close the human gates. Phase 8 remains open for license/redistribution review, the `refs/tags/v*` ruleset, independent security/reproducibility review, final v1.0-scope acceptance and the first authorized immutable tag validation followed by draft-release inspection. PyPI publication remains deferred. Do not start Phase 9 or create a release tag before those gates are closed.


## 19. Release-gate verifier hardening and conditional licensing assessment (2026-12-29)

Review of the draft-release workflow found that its GitHub API projection omitted `head_branch`, although the downstream selection logic required that field. The workflow could therefore stop with a missing-key error before evaluating otherwise successful tag-specific runs.

The verification logic is now isolated in `scripts/verify_release_gate_runs.py`. The workflow explicitly includes `head_branch` in its evidence projection and calls the helper to select the latest completed run for each of the five required workflows. Selection requires all of the following to match: workflow name, `push` event, exact tag branch and exact tag commit SHA. A newer failed or in-progress run is not masked by an earlier success. The helper writes the selected evidence JSON and the dependency-audit run ID used to collect the release SBOM artifacts.

Regression tests exercise successful selection, missing branch identity, wrong tag/SHA/event, a latest failed run, malformed evidence and the workflow's explicit branch-field projection. PR #81 was merged to `main` as `569fca7336097f3c66ced83760533fbbd4301dd1` after all six pre-merge CI jobs and the live Podman boundary workflow passed. Fresh post-merge validation on that exact merge commit also passed: [CI #52373257995](https://github.com/AB772K/VoxRigor/actions/runs/52373257995) (all six Ubuntu/Windows × Python 3.11–3.13 jobs) and [rootless Podman integration #52373258039](https://github.com/AB772K/VoxRigor/actions/runs/52373258039) (worker build, SBOM/Grype and live isolation-boundary probe).

The licensing assessment received on this date is conditional, not a final release clearance. The exact third-party verification and redistribution conditions remain outstanding. No release tag or public release is authorized by this workflow change.


## 20. Post-merge verification of PR #81 (2026-12-29)

PR #81 merged the conditional licensing review record and the corrected tag-specific release-gate verifier into `main` as `569fca7336097f3c66ced83760533fbbd4301dd1`.

Both fresh push-triggered checks passed on that exact commit:
- [CI #52373257995](https://github.com/AB772K/VoxRigor/actions/runs/52373257995) — all six Ubuntu/Windows × Python 3.11–3.13 jobs succeeded.
- [Linux rootless Podman integration #52373258039](https://github.com/AB772K/VoxRigor/actions/runs/52373258039) — digest-pinned worker image build, non-root runtime smoke, worker protocol bootstrap, CycloneDX/SPDX/Syft SBOM generation, Grype scan and actual isolation-boundary probe succeeded.

The release-gate helper and its regression tests are therefore merged and validated. This does not mean the draft-release process itself has been executed: no version tag has been created, the repository tag ruleset is still unconfigured, and the first tag-specific five-workflow validation plus manual draft-release inspection remain pending.

The conditional licensing assessment is recorded in [LICENSE_REVIEW_2026-12-29.md](LICENSE_REVIEW_2026-12-29.md). Its unresolved third-party verification conditions remain open. Independent security/reproducibility review and explicit v1.0 scope acceptance are also still required. Phase 8 remains active; Phase 9 has not started.


## 21. Distribution-embedded license material capture (2026-12-29)

The licensing assessment recommends consolidating upstream notices. To make the remaining human review more evidence-based, this follow-up adds `scripts/collect_distribution_licenses.py`. It inspects the installed Python environment for each locked dependency profile, captures license-like files inside the distribution file lists, and writes a per-profile manifest containing distribution identity, version, license metadata, source/archive paths, sizes and SHA-256 values. It explicitly records distributions where no matching license file was captured instead of treating that absence as approval.

The six-profile supply-chain workflow is extended to retain the capture folder with each profile artifact. The draft-release builder is extended to require six per-profile indexes and package the captured materials as `THIRD_PARTY_LICENSE_MATERIALS.zip`, with the archive included in `SHA256SUMS` and the provenance manifest. The original six-profile evidence archive will also retain these files.

This is an evidence-collection improvement only. It does not establish completeness for native-library notices, source distributions, pretrained models, datasets, plugins or the worker image, and it does not grant redistribution rights. Keep the human licensing gate open until the exact outputs are reviewed and the conditional assessment's outstanding conditions are resolved.


## 22. Separately sourced SentencePiece upstream license notice (2026-12-29)

The speaker-profile capture records `sentencepiece 0.2.3` as the only distribution without an embedded license document. The package metadata reports the SPDX expression `Apache-2.0`. The upstream `google/sentencepiece` tag `v0.2.3` declares project version `0.2.3` and license `Apache-2.0` in `python/pyproject.toml`; its `LICENSE` file was retrieved at Git blob SHA-1 `d645695673349e3947e8e5ae42332d0ac3164cd7`.

A byte-for-byte copy of that upstream `LICENSE` and a provenance note are stored in `docs/third_party_notices/sentencepiece-0.2.3/`. The draft-release workflow places them in the explicitly named `manual-notices/sentencepiece-0.2.3/` directory and includes them in `THIRD_PARTY_LICENSE_MATERIALS.zip`, its SHA-256 manifest and the profile-evidence archive. This copy supplements the missing wheel-embedded notice; it is not described as part of the installed wheel.

The PyPI 0.2.3 release page reports no provenance metadata. The source tag therefore provides an upstream license reference, not cryptographic proof that the exact binary wheel in the lockfile was built from that source tag. The exact wheel/source relationship and any bundled native-component notices remain in the qualified human review scope. No redistribution clearance is inferred from this engineering change.


## 23. License capture and upstream notice follow-up merged and verified (2026-12-29)

PR #83 added the per-distribution license-material collector and release-evidence archive integration. It merged to `main` as `c5c812582fb998e69d5f93acb820b257c6c98122`. All four post-merge workflows on that exact SHA passed:
- [Six-environment CI #52481119879](https://github.com/AB772K/VoxRigor/actions/runs/52481119879).
- [Six-profile dependency/SBOM capture #52481119807](https://github.com/AB772K/VoxRigor/actions/runs/52481119807).
- [Distribution build and 12 wheel/sdist installation checks #52481119823](https://github.com/AB772K/VoxRigor/actions/runs/52481119823).
- [Linux rootless-Podman worker and isolation-boundary validation #52481119819](https://github.com/AB772K/VoxRigor/actions/runs/52481119819).

The six-profile notice capture comprises 169 profile-to-distribution records and 581 captured embedded license/notice files. Inspection confirmed the collector omitted Python source and bytecode. The one distribution without an embedded notice is `sentencepiece 0.2.3` in the speaker profile.

PR #84 added the separately sourced upstream SentencePiece `v0.2.3` Apache-2.0 `LICENSE`, with source tag/blob metadata and an explicit warning that the PyPI binary's build provenance is not established. The draft-release builder places this file and its README under a separate `manual-notices` path inside `THIRD_PARTY_LICENSE_MATERIALS.zip`; it does not represent the file as embedded in the installed wheel. PR #84 merged as `955708ed332d348151da8f4c8f7201e93a4c3c2f`. Both post-merge workflows on that exact SHA passed:
- [Six-environment CI #52483129031](https://github.com/AB772K/VoxRigor/actions/runs/52483129031).
- [Linux rootless-Podman integration and actual boundary probe #52483129084](https://github.com/AB772K/VoxRigor/actions/runs/52483129084).

These changes improve notice collection and draft-release evidence only. The conditional licensing assessment's remaining native-component, exact wheel/source, model/checkpoint, dataset, plugin and worker-image obligations still require qualified human review. The `refs/tags/v*` ruleset, independent security/reproducibility review and explicit v1.0 scope acceptance remain open. No version tag or release exists; Phase 9 remains blocked by the Phase 8 exit gates.


## Owner scope decision and Phase 9 sequencing (2026-12-30)

The repository owner explicitly accepted the candidate v1.0 supported scope and documented limitations in [V1_0_SCOPE_ACCEPTANCE.md](V1_0_SCOPE_ACCEPTANCE.md), based on merged main commit `b3dd3e8abe30865286fe1f728be2130aad51f214`. Internal Phase 9 research and engineering are authorized to proceed in parallel; see [PHASE_9_PLAN.md](PHASE_9_PLAN.md).

This owner decision closes the candidate-scope approval item only. The qualified third-party licensing review remains conditional, the GitHub ruleset query still reports no active `refs/tags/v*` controls, and independent security/reproducibility review remains outstanding. The manual draft-release workflow continues to require active layered tag protection. No version tag or release was created.
