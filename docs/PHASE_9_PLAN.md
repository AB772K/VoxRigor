# Phase 9 — Empirical Validation and Research Expansion

**Status:** Active — P9.1 dataset approval is blocked; P9.2's LA/PA/DF importer and pooled LA/PA min t-DCF implementation are merged and CI-validated. Exact official score/C012 parity and empirical baseline work remain pending.  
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

- [ ] **P9.1 — Dataset registry:** model/schema/tests and candidate metadata records for In-The-Wild plus ASVspoof 2021 PA and DF are present. PA has a database-level ODC-By declaration, but individual audio-content rights/consent remain unverified; DF has an ODC-By vs ODbL metadata discrepancy. No candidate audio archive has been downloaded or hash-pinned. P9.1 stays incomplete until a specific exact release has verified access, content-level permission, privacy/consent and protocol evidence.
- [ ] **P9.2 — Reference adapters:** the ASVspoof 2021 LA/PA/DF CM score importer and pooled LA/PA normalized min t-DCF evaluator are merged in PR #93 (`1afff4dcd109c4986356caa68bf9020087813947`). The evaluator follows the organizer's pinned stepwise DET and C0/C1/C2 semantics; DF is deliberately excluded because the official 2021 configuration is EER-only for DF. Its coefficient manifest binds track, subset, pooled condition, protocol ID and the exact normalized score-file hash, and the CLI verifies the original coefficient-artifact hash. Synthetic hand-calculated regression fixtures are included. PR #93 passed 25/25 checks on its exact head and the post-merge main commit also passed 25/25 checks; Linux/Python 3.11 and 3.13 test runs each passed 804 tests and the 90% core logic coverage gate at 90.17%. The condition-decomposed LA/PA evaluator implements the official 112-cell LA and 475-cell PA factor grids, stepwise EER, per-cell sample counts and min t-DCF when a complete C012 triple is supplied. The decomposed command accepts an explicit JSON transcription and verifies the original coefficient artifact hash without unpickling it. This remains engineering implementation, not real-data parity: operator-supplied coefficient authenticity is not established, C012 generation from ASV scores is not implemented, and official score/C012 outputs have not yet been reconciled. P9.2 remains pending exact official reference parity and independent methodological review; see issue #94.
- [ ] **P9.3 — Empirical baseline:** at least one approved ASV dataset/protocol and one approved PAD dataset/protocol have reproducible baseline results, or a documented blocker if suitable permissions/data are unavailable.
- [ ] **P9.4 — Cross-dataset study:** compatible experiments quantify transfer/calibration/condition effects with uncertainty and complete sample accounting.
- [ ] **P9.5 — Capture-path study:** publish a controlled physical-presentation protocol and prototype only when suitable equipment, consent and safe data handling are available. Otherwise retain this as a deferred optional extension.
- [ ] **P9.6 — Reproducibility package:** a third party can reconstruct the experiment configuration and reproduce the reported metrics without receiving restricted raw data.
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

The Phase 9 registry model/schema/tests are merged. In-The-Wild and ASVspoof 2021 PA/DF candidate metadata records are documented, but none is approved for research execution or redistribution. PA's ODC-By database-level licence does not clear individual audio-content rights/consent; DF has an official-index/Zenodo licence discrepancy. No dataset audio was downloaded or hashed. P9.1 remains incomplete pending qualified rights/privacy clearance and an exact permitted protocol; see issue #87. P9.2's LA/PA/DF CM importer and pooled LA/PA min t-DCF implementation are merged in PR #93. The exact PR head and post-merge main commit each passed 25/25 checks; 804 tests passed in both canonical Linux runs, and core business-logic coverage measured 90.17% against the 90% requirement. The pooled and decomposed evaluators have synthetic hand-calculated fixtures but no real official score/C012 dataset comparison yet. DF remains EER-only; C012 generation from ASV score files remains unimplemented. P9.2's remaining reference-parity work is tracked in issue #94. No Phase 9 milestone is accepted complete yet; milestone acceptance remains **0/7**.
