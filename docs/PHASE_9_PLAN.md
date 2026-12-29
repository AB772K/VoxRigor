# Phase 9 — Empirical Validation and Research Expansion

**Status:** Active — P9.1 approval is blocked; P9.2 CM importer and score-direction hardening are merged with passing PR CI; P9.3 blocker path is documented and accepted.  
**Started:** 30 December 2026  
**Authorization:** Repository-owner direction recorded in [v1.0 Candidate Scope Acceptance](V1_0_SCOPE_ACCEPTANCE.md).  
**Release relationship:** Phase 9 internal research may proceed in parallel with Phase 8 publication gates. It does not authorize a version tag, stable release, package-index publication or redistribution of restricted third-party materials.

## Goal

Move VoxRigor from a technically tested framework with score-level research fixtures toward a more empirically validated research platform. The phase prioritizes approved datasets, compatible protocols, reproducible model comparisons, cross-dataset analysis and a clearly separated physical presentation/capture path.

Phase 9 addresses documented gaps carried forward from Phases 2–6. It does not silently relabel those earlier deferred items as complete.

## Workstreams

### 9.1 Dataset and protocol governance

- Maintain a dataset registry with exact release/version, source, access method, license/terms, permitted use, split definition, sample accounting and integrity hashes.
- Do not download, bundle, publish or redistribute a dataset unless its terms permit the intended operation.
- Distinguish public availability from permission to use, modify or redistribute.
- Record consent, privacy restrictions and permitted retention for any locally collected audio.
- Define protocol compatibility before comparing scores across datasets or challenge releases.

### 9.2 Benchmark-format and reference validation

- Extend the current normalized CSV score/trial path with documented import adapters only when a target format and reference behavior are available.
- Test malformed records, duplicate trials, identity overlap, split contamination, score direction, missing samples and per-condition sample accounting.
- Compare each implemented adapter against hand-calculated fixtures or an authoritative reference implementation.
- Add challenge-specific metrics only with formal definitions, validated fixtures and explicit protocol assumptions.

### 9.3 Empirical model and cross-dataset evaluation

- Run reproducible baseline evaluations using approved datasets and model/checkpoint revisions whose terms permit the intended use.
- Evaluate speaker verification and presentation-attack detection separately; do not treat ASV scores as PAD evidence or vice versa.
- Record preprocessing, sample exclusions, model hashes, seeds, thresholds, operating points and confidence intervals.
- Study cross-dataset transfer, calibration and condition-stratified behavior. Report negative and inconclusive results as well as improvements.
- Require compatible protocols before comparing results with published baselines. Do not claim generalization from generated smoke audio or a single dataset.

### 9.4 Audio robustness and physical capture path

- Preserve the distinction between digital injection and physical presentation.
- Specify a controlled playback/microphone/room capture protocol, equipment metadata, calibration, consent and repeatability before implementation.
- A physical rig is a separately gated optional workstream. Do not claim it complete without live capture evidence and safe handling of recorded voice data.

### 9.5 Reproducibility and research reporting

- Produce experiment manifests that bind dataset release, protocol, code revision, environment lock, model/checkpoint hash, seed and output artifacts.
- Keep raw audio, embeddings and identity-bearing data out of public artifacts unless explicitly authorized and lawfully shareable.
- Provide machine-readable result tables and human-readable reports with sample counts, uncertainty and limitations.
- Make independent replication possible without publishing restricted datasets or model weights.

## Milestones and exit criteria

- [ ] **P9.1 — Dataset registry:** model/schema/tests and candidate metadata records for In-The-Wild plus ASVspoof 2021 LA, PA and DF are present. LA and PA list ODC-By 1.0 at the database-record level, but individual audio-content rights/consent remain unverified; DF has an ODC-By vs ODbL metadata discrepancy. No candidate audio archive has been downloaded or hash-pinned. P9.1 stays incomplete until a specific exact release has verified access, content-level permission, privacy/consent and protocol evidence.
- [ ] **P9.2 — Reference adapters:** the ASVspoof 2021 LA/PA/DF CM score importer and explicit score-direction hardening are merged in PRs #89 and #92. Both PR heads passed six CI environments, six SBOM profiles and thirteen distribution build/install jobs. P9.2 remains pending an actual organizer-reference comparison, ASV-score/C012 inputs and challenge-specific metric parity; official min t-DCF is not implemented.
- [x] **P9.3 — Empirical baseline or documented blocker:** no dataset is currently approved for real-data use, so no baseline was run. The permitted alternative in the exit criterion is fulfilled by [Phase 9 Empirical Readiness and Blocker Register](PHASE_9_EMPIRICAL_READINESS.md), which documents the exact dataset-rights, consent, key-access and metric-input blockers. This does not claim empirical performance.
- [ ] **P9.4 — Cross-dataset study:** blocked until at least two datasets and their protocols are approved for compatible use and real-data baseline results exist. Do not run or claim cross-dataset transfer/calibration results on the current unapproved candidates.
- [ ] **P9.5 — Capture-path study (optional/deferred):** no live physical-capture experiment has been authorized or evidenced. Keep deferred until an equipment inventory, controlled protocol, participant consent and safe data-handling approval exist.
- [ ] **P9.6 — Reproducibility package:** manifests, hashes and report tooling exist, but a full Phase 9 replication package remains incomplete until a permitted real-data result and its environment/provenance artifacts exist.
- [ ] **P9.7 — Independent research review:** external feedback is recorded and material methodological findings are resolved before making broad performance claims.

## First execution order

1. Audit the repository's existing dataset/model policy and score/trial schemas.
2. Select candidate datasets based on permission, provenance and protocol compatibility—not convenience.
3. Implement the dataset registry and protocol manifest before adding dataset-specific loaders.
4. Validate one end-to-end ASV or PAD baseline before expanding to more models or datasets.
5. Keep all results explicitly scoped to their dataset, protocol and operating point.

## Non-goals

- No unrestricted remote-target scanning.
- No bundling of external voice datasets or pretrained checkpoints without rights.
- No biometric accuracy or security certification claims.
- No weakening of the Phase 8 licensing, tag-protection or release checks to make a release appear complete.
- No automatic public upload of audio, embeddings or private research artifacts.

## Progress accounting

The Phase 9 registry model/schema/tests and candidate records for In-The-Wild and ASVspoof LA/PA/DF are merged. None is approved for research execution or redistribution; no candidate audio archive or ASVspoof keys/C012 package has been downloaded or hashed. P9.1 remains incomplete pending qualified rights/privacy/consent clearance and exact permitted protocol evidence. P9.2's CM importer and explicit score-direction requirement are merged; PR #89 and #92 passed their complete PR CI/build/SBOM matrices. It still requires comparison against organizer reference outputs and validated LA/PA C012 or ASV-score handling before official min t-DCF parity can be claimed. P9.3 is satisfied only through its explicitly permitted documented-blocker route; no real-data baseline exists. P9.4, P9.6 and P9.7 remain open/blocked; P9.5 is deferred optional work. Phase 9 acceptance is **1/7**, not a release-readiness score.
