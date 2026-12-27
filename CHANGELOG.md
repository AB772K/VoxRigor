# Changelog

All notable VoxRigor changes are documented here.

## Unreleased — Phase 7 Linux-first scope completion and Phase 8 reliability work

- Closed Phase 7 under the approved Linux-first isolated-plugin scope (37/37 in-scope acceptance criteria).
- Explicitly deferred Windows isolated-plugin execution and the proposed Hyper-V backend to a separate optional platform milestone; Windows execution remains unsupported and fail-closed.
- Started Phase 8 reliability review with an acceptance checklist, implementation plan and known-limitations register.
- Added the supported environment matrix and direct dependency/build inventory.
- Added a privacy/data-handling review covering audio, embeddings, scores, hashes, protocol reports, plugin staging, artifacts, consent and operator-managed deletion; added regression assertions for raw-path/waveform/embedding exclusion.
- Added six Python dependency-profile SBOM, OSV vulnerability-audit, exact-resolution and package-license inventories; remediated the two setuptools advisories identified by the initial scan and reran all profiles successfully.
- Added an exact worker OCI image inventory with CycloneDX, SPDX and Syft SBOMs plus Grype full-report scanning; triaged the 10 retained CPython matches as documented, scope-limited residual risks for the experimental network-disabled Linux worker. No High/Critical Grype finding was returned.
- Added clean wheel and source-distribution build validation, SHA-256 checksums and fresh-install/import/CLI smoke tests across Ubuntu and Windows with Python 3.11–3.13.
- Added a dependency-profile import validation script and end-to-end walkthroughs for score evaluation, audio robustness, local protocol testing and experimental isolated plugins.
- Added the optional ECAPA-TDNN and AASIST-L smoke workflow to PR/version-tag validation; both jobs passed on release-candidate commit `3c1598ca94b9d8346418a372c0362daf0fdea4a8` using generated non-human audio.
- Added a manually dispatched, draft-only GitHub release workflow that requires tag-specific successful validation runs, rebuilds wheel/sdist, creates checksums and build provenance, and applies least-privilege release permissions. It does not publish to PyPI.
- Added a checksum-verified Syft/Grype pipeline to produce CycloneDX, SPDX and Syft SBOMs and scan the exact worker OCI image; successful scan and live worker evidence are recorded in the Phase 8 acceptance document.
- Pinned existing GitHub Actions dependencies to verified full commit SHAs in the reviewed workflows.
- Added a manually dispatched, draft-only version-tag release workflow that requires five successful tag-specific validation workflows, rebuilds wheel/sdist assets, requires the tag to match the project PEP 440 version, validates the latest successful tag-push attempt for every required workflow (excluding PR/manual runs), and records checksums plus unsigned build provenance metadata. The first tag dispatch and draft review remain pending.
- Phase 8 remains in progress; exact license/redistribution clearance, tag protection, the first release-workflow run and independent review remain open. No stable 1.0 release or stable plugin API guarantee is implied.

## 0.2.0.dev0 — Phase 3 biometric model integrations

- Added optional ECAPA-TDNN speaker embedding and cosine-similarity adapter.
- Added AASIST-L ONNX anti-spoofing adapter using a pinned model artifact revision.
- Added local audio decoding, duration limits, mono conversion, resampling and source hashing.
- Added model discovery, fetch and single-file scoring CLI commands.
- Kept heavyweight ML runtimes out of the base installation.
- Added model provenance notices, optional dependency groups and Phase 3 acceptance gates.
- Added deterministic adapter tests with fake runtimes and synthetic audio.

Both pinned pretrained checkpoints have passed runtime smoke tests using generated non-human audio. Representative approved-dataset comparisons, biometric accuracy, calibration and cross-dataset generalization validation remain research tasks.
