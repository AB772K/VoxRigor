# Changelog

All notable VoxRigor changes are documented here.

## Unreleased — Phase 7 Linux-first scope completion and Phase 8 kickoff

- Closed Phase 7 under the approved Linux-first isolated-plugin scope (37/37 in-scope acceptance criteria).
- Explicitly deferred Windows isolated-plugin execution and the proposed Hyper-V backend to a separate optional platform milestone; Windows execution remains unsupported and fail-closed.
- Started Phase 8 reliability review with an acceptance checklist, implementation plan and known-limitations register.
- Added the supported environment matrix and direct dependency/build inventory.
- Added a privacy/data-handling review covering audio, embeddings, scores, hashes, protocol reports, plugin staging, artifacts, consent and operator-managed deletion; added regression assertions for raw-path/waveform/embedding exclusion.
- Added a six-profile Python SBOM, OSV vulnerability-audit and package-license inventory workflow; post-remediation run #52107705709 passed all six profiles after fixing two setuptools advisories.
- Added a checksum-verified Syft/Grype pipeline to produce CycloneDX/SPDX SBOMs and scan the exact worker OCI image; release-candidate scan results remain pending.
- Pinned existing GitHub Actions dependencies to verified full commit SHAs in the reviewed workflows.
- No stable 1.0 release or stable plugin API guarantee is implied.

## 0.2.0.dev0 — Phase 3 biometric model integrations

- Added optional ECAPA-TDNN speaker embedding and cosine-similarity adapter.
- Added AASIST-L ONNX anti-spoofing adapter using a pinned model artifact revision.
- Added local audio decoding, duration limits, mono conversion, resampling and source hashing.
- Added model discovery, fetch and single-file scoring CLI commands.
- Kept heavyweight ML runtimes out of the base installation.
- Added model provenance notices, optional dependency groups and Phase 3 acceptance gates.
- Added deterministic adapter tests with fake runtimes and synthetic audio.

Real pretrained-checkpoint inference validation remains pending.
