# VoxRigor — Research Readiness Audit

**Audit date:** 31 December 2026  
**Repository:** https://github.com/AB772K/VoxRigor  
**Audited baseline:** `main` commit `10b18ed7fc7f20101849b43e42d65e65100407be`  
**Main CI:** [run 52830712688](https://github.com/AB772K/VoxRigor/actions/runs/52830712688), completed successfully on the audited commit  
**Audit type:** repository and methodology review; not an independent certification, legal opinion, systematic literature review, or real-dataset performance evaluation

## Executive conclusion

VoxRigor has a substantial and CI-validated engineering base. It is **not yet a completed empirical research study, an independently validated benchmark implementation, or a public-release-cleared v1.0 product**.

The work completed is real and useful: score-dataset validation and reporting; ASV/PAD score evaluation; optional ECAPA-TDNN and AASIST-L adapters; digital audio-condition generation; a controlled loopback protocol/API engine; an experimental Linux rootless-Podman plugin worker; score-only ASV calibration and cross-dataset analysis; and ASVspoof 2021 import, pooled/decomposed min t-DCF, and operator-input C012 recomputation.

The key research distinction is that **CI success validates software behavior on the supplied tests; it does not establish biometric accuracy, attack-detection performance, cross-dataset generalization, dataset permission, or parity with an official challenge result**. The benchmark and C012 tests inspected in this audit use synthetic fixtures. The repository records that no candidate dataset audio has been downloaded or approved. No empirical performance table from a licensed, representative evaluation dataset was found in the audited repository.

### Readiness at a glance

| Area | Audit finding | Research interpretation |
|---|---|---|
| Core engineering and CI | Strong implementation evidence; six OS/Python jobs passed on the audited main commit | Software quality evidence, not scientific validation |
| ASV/PAD metric definitions | Typed task and metric separation; documented denominators and conditions | Sound direction, but each protocol still needs external reference checks |
| ASVspoof 2021 LA/PA implementation | Factor grids, score direction, stepwise DET and C0/C1/C2 equations inspected against a pinned organizer revision | Formula/layout consistency supported by source inspection and synthetic tests; real-data parity not established |
| ASVspoof 2021 real-data validation | No authorized official score/C012 reconciliation recorded | Open |
| Dataset permissions and privacy | All current candidate registry records remain unapproved | Blocked |
| Cross-dataset ASV research | Score-only calibration, threshold transfer, condition analysis and bootstrap/paired-comparison tooling exist | Framework capability; no representative empirical study reported |
| PAD cross-dataset research | Generic PAD score reporting exists; the Phase 6 research experiment runner is ASV-only | Research capability gap |
| Literature and novelty | Initial desk research and selected references exist; no reproducible systematic search/screening record | Novelty and research contribution not yet established |
| Licensing/public release | Conditional assessment exists; item-level third-party review, active tag rulesets and independent review remain open | Not release-cleared |

## 1. Audit scope and evidence examined

The audit examined the current README, project metadata, Phase 9 plan, Phase 6 methodology and acceptance records, dataset registry/candidate metadata, dataset/model policy, third-party license register, the 29 December 2026 conditional licensing assessment, standards/metrics map, references, competitor analysis, ASVspoof 2021 importer and metric implementations, research experiment/calibration/comparison code, and the associated test modules.

The audit also checked the main branch commit and its GitHub Actions result. The six Ubuntu/Windows × Python 3.11/3.12/3.13 jobs succeeded on the audited commit. The C012-generator PR also passed its exact-head six-platform CI, package build and six dependency/SBOM profiles before it was merged. These are reproducible software-validation records; they are not independent evidence that any biometric model performs well.

The audit did **not** access restricted benchmark recordings or challenge keys, run a real ASVspoof evaluation, run a newly trained model, obtain participant consent, interview external researchers, or commission independent legal/security review.

## 2. Earlier licensing report — interpretation

The file [`docs/LICENSE_REVIEW_2026-12-29.md`](LICENSE_REVIEW_2026-12-29.md) records the assessment text supplied to the project owner on 29 December 2026.

Its decision is **conditional approval** for the intended Apache-2.0 distribution model for original VoxRigor materials. The report itself states that the supplied copy does not contain the reviewer's name, professional qualifications, contact details, signature, or exact artifact revisions inspected. It also leaves third-party dependencies/notices, native libraries, pretrained checkpoints, datasets, plugins and worker-image components for individual verification.

The correct use of this report is as a record of a conditional assessment and a useful review checklist. It must not be described as:
- independent legal clearance of the entire repository;
- permission to redistribute third-party datasets or model weights;
- evidence that every binary/native dependency notice has been checked; or
- approval to make public releases containing all optional components.

The third-party register captures six Python installation profiles and their resolved package/license metadata, plus SBOM and vulnerability-scan evidence. That improves provenance and reviewability. Package metadata and automated SBOM output do not interpret every license file, identify every native component actually shipped in a wheel, or grant third-party rights. The inventory's human-review rows remain pending.

**Required next step:** a qualified reviewer should record identity/qualifications with consent, date, exact commit and artifact/profile revisions, item-level license texts and findings, required notices/attributions, binary/source distribution obligations, and a clear decision for each component. Until that is done, retain the conditional status.

## 3. ASVspoof 2021 methodology audit

### 3.1 What was implemented

The repository contains:
- CM score/protocol import for ASVspoof 2021 LA, PA and DF;
- pooled normalized min t-DCF for LA and PA;
- condition-decomposed LA and PA EER/min t-DCF tables;
- operator-supplied ASV protocol/score import and per-condition C012 recomputation;
- hash-bound score, coefficient-artifact and provenance records;
- CLI commands, schemas, documentation and synthetic regression/negative-path tests.

The decomposition factor grids inspected are 112 cells for LA (14 row values × 8 codec columns) and 475 cells for PA (19 row values × 25 attacker-condition columns). The PA factors preserve the organizer's applicability distinction: ASV-room/microphone rows apply to both bona-fide and spoof trials, ASV-distance rows apply to bona-fide trials, attacker-condition columns apply to spoof trials, and Pooled applies to both.

### 3.2 Reference implementation comparison

The code pins the organizer evaluation-package revision:

`9b33f5eca887bd3bf629e3fb79428cd9bb7ac972`

Reference: [ASVspoof 2021 evaluation package at the pinned commit](https://github.com/asvspoof-challenge/2021/tree/9b33f5eca887bd3bf629e3fb79428cd9bb7ac972/eval-package).

The inspected organizer configuration specifies:
- (P_{spoof}=0.05);
- (P_{tar}=0.9405), (P_{non}=0.0095);
- (C_{miss}=1), (C_{fa}=10), (C_{fa,spoof}=10).

The generator uses the same C012 equations as the organizer:

[
C_0=P_{tar}C_{miss}P_{miss,asv}+P_{non}C_{fa}P_{fa,asv}
]

[
C_1=P_{tar}C_{miss}-C_0
]

[
C_2=P_{spoof}C_{fa,spoof}P_{fa,spoof,asv}
]

The inspected implementation also follows the organizer's stepwise DET/EER approach: stable score sorting, the initial minimum-score-minus-0.001 threshold, nearest miss/false-accept point selection, and the corresponding ASV error-rate inequalities. The min t-DCF implementation uses the reference normalization denominator (C_0+min(C_1,C_2)) and the stepwise CM threshold sweep. The LA/PA factor names, values and class applicability were compared with the pinned organizer configuration.

**Audit finding:** the implementation is consistent with the inspected formula and condition-layout source. This is source-level methodological review plus synthetic regression evidence. It is not a numerical parity result from official challenge score files or C012 arrays.

### 3.3 Remaining limitations

1. No authorized official LA/PA score files and corresponding official C012 reference arrays were used to reconcile every pooled and decomposed value.
2. The C012 generator consumes operator-supplied ASV protocol/score files. A SHA-256 proves the bytes being referenced have not changed; it does not prove that the files are authentic challenge artifacts or that the operator has rights to use them.
3. The implemented ASV C012 input accepts `eval` and `progress`; hidden PA subsets such as `hidden1_PA` and `hidden2_PA` are not represented by this interface.
4. ASVspoof 2021 DF is EER-only in the organizer configuration used here; VoxRigor correctly does not claim DF min t-DCF support.
5. Synthetic fixtures validate the code's declared equations and edge handling, not the exact official data protocol, real trial accounting, or official benchmark results.

**Acceptance evidence still required:** authorized, exact-revision LA/PA protocol and score files plus matching official coefficient/reference outputs; machine-readable per-cell comparison of trial counts, EER thresholds, C012, min normalized t-DCF and thresholds; documented tolerances and tie-case outcomes; and independent review of the comparison procedure. Raw audio, keys and restricted protocol material must not be committed to the public repository.

## 4. Cross-dataset research and statistical methodology

The Phase 6 research runner is a **score-only ASV research workflow**, not a model-training pipeline and not an end-to-end PAD research framework.

Its positive design elements include:
- a separate declared calibration dataset and at least two evaluation datasets;
- optional score-producer provenance tying systems to model/revision/backend/score-type/artifact hashes;
- Platt calibration fitted on the calibration dataset only;
- an operating threshold selected against a declared empirical target FMR on calibration data and then transferred unchanged to evaluation datasets;
- raw EER/ROC-AUC, transferred FMR/FNMR, calibration metrics (Brier/log-loss/ECE), condition-stratified reporting and sample counts;
- optional held-out cluster bootstrap, plus a nested calibration/evaluation cluster bootstrap that refits calibration and reselects the threshold in each replicate;
- paired multi-system comparisons that require exact trial identity, labels, split, condition and group alignment, with optional paired cluster-bootstrap differences.

These are meaningful research-infrastructure capabilities. They do not imply that any particular model is accurate or generalizes.

### Methodological risks to manage in actual studies

- **Group separation is configurable, not mandatory by default.** For any open-condition or speaker-disjoint study, configure group disjointness explicitly and use the dataset's required speaker/utterance overlap checks. Missing group metadata must produce an explicit limitation, not an assumed clean split.
- **Uncertainty is conditional on the supplied sample and cluster unit.** The standard cluster bootstrap leaves the calibration map and operating threshold fixed. The nested bootstrap adds calibration and threshold-selection variability, but neither captures model-training randomness, hyperparameter search, dataset acquisition bias, or population shift beyond the available sources.
- **The Phase 6 workflow is ASV-only.** PAD cross-dataset calibration/comparison requires a separately specified protocol and metrics; the ASV calibration code should not be silently reused for PAD.
- **System comparisons are score-level.** They compare already-produced scores on paired trials. They do not retrain systems, certify checkpoints, reproduce upstream preprocessing, or establish a causal architecture advantage.
- **Operating points need context.** A target FMR such as 0.01 or 0.001 may be impossible to resolve reliably with a small impostor calibration set. Always report the actual false-match count, denominator, selected threshold and confidence interval.

## 5. Research context and positioning

### ASVspoof 5 should be the next benchmark priority

The newer ASVspoof 5 dataset paper was published in *Computer Speech & Language* in January 2026. It describes a crowdsourced corpus with roughly 2,000 speakers, diverse acoustic conditions, and 32 legacy/contemporary synthesis, voice-conversion and adversarial attack algorithms. See [Wang et al., DOI 10.1016/j.csl.2025.101825](https://doi.org/10.1016/j.csl.2025.101825).

The 2026 ASVspoof 5 challenge-results paper covers 53 participating teams and reports that performance degrades under adversarial attacks and neural encoding/compression, while also examining calibration challenges. See [Wang et al., arXiv:2601.03944](https://arxiv.org/abs/2601.03944).

This makes ASVspoof 5 a stronger next research target than expanding only the older 2021 adapter. The project should keep its ASVspoof 2021 backward-compatible import and parity work, then develop ASVspoof 5 support only after its current official protocol, terms, tracks and allowed splits are recorded. The ASVspoof 5 open-condition rules require careful speaker/utterance-overlap control and prohibit using evaluation data for adaptation or threshold selection; follow the current [official evaluation plan](https://www.asvspoof.org/file/ASVspoof5___Evaluation_Plan_Phase2.pdf).

A second recent research direction is expressive/emotional speech deepfake generalization. ProSDD was accepted at Interspeech 2026 and publishes a method, checkpoints, training/inference scripts and reported cross-benchmark experiments. It is a related-work/baseline candidate, not proof that VoxRigor has validated the method. See [ProSDD project page](https://prosdd.github.io/ProSDD_website/) and [arXiv:2604.13229](https://arxiv.org/abs/2604.13229). Its code, model weights and training-data conditions require their own license/provenance review before integration or redistribution.

### Novelty and competitors

The initial competitor analysis already identifies SEC4SR, SpeakerGuard, ASVspoof, research benchmark collections, and commercial voice-biometric testing/QA vendors. This is an appropriate preliminary landscape, but it is not a systematic literature review, patent search, independent competitor evaluation, or proof of market demand.

The defensible positioning hypothesis is an open, local-first **research harness** that brings together:
1. score-level ASV and PAD benchmark import/reporting;
2. capture-device presentation-attack and digital-injection tests as distinct categories;
3. controlled digital audio condition generation;
4. bounded, authorized protocol/API security tests;
5. provenance-rich experiment and evidence reporting.

The individual components are not novel by themselves. Any novelty claim must be based on a structured comparison showing what the integrated workflow enables that existing research platforms, official challenge packages and commercial testing tools do not.

## 6. Standards and evaluation boundaries

The standards map has the right core separation and should be applied as follows:

- **ASV performance:** ISO/IEC 19795-1:2021 (corrected 2024) is relevant to biometric performance testing/reporting. It is not a substitute for PAD testing and does not cover deliberate subversion attempts.
- **Capture-device PAD:** ISO/IEC 30107-1:2023 and ISO/IEC 30107-3:2023 are relevant to presentation-attack terminology, performance testing and reporting. A digital file injected into an API is not automatically a presentation attack at the capture device.
- **Biometric-system security:** ISO/IEC 19792:2025 provides broader biometric-system security evaluation context; non-biometric components such as databases and communication channels still need their own security assessment.
- **Biometric information protection:** ISO/IEC 24745:2022 is relevant to confidentiality, integrity, renewability/revocability, secure binding and privacy-compliant handling of biometric information.
- **NIST digital identity:** NIST SP 800-63B-4 states that voice biometric comparison SHALL NOT be used within that NIST framework. This is a boundary on that framework, not a universal statement about all commercial systems or every jurisdiction.
- **Application/API security:** OWASP API Security and WSTG are useful taxonomies/guides for the application layer; they do not define biometric performance or PAD metrics.

VoxRigor should not publish one undifferentiated “voice authentication security score”. Report ASV, PAD, audio robustness, protocol/API and end-to-end outcomes separately, with protocol-specific denominators and limitations.

## 7. Dataset and privacy status

The three current candidate records are not approved:
- ASVspoof 2021 PA: database-level metadata does not by itself establish all individual audio-content rights, consent, privacy conditions or redistribution rights.
- ASVspoof 2021 DF: the official index/Zenodo license discrepancy remains unresolved.
- In-The-Wild repackaging: the original source and repackaging report different license labels; the provenance of the actual audio files must be reconciled.

No candidate audio archive has been downloaded or hash-pinned. That is the correct conservative state. A dataset registry entry is not the same as permission to use a dataset.

## 8. Release and reproducibility status

The main-branch CI on `10b18ed7fc7f20101849b43e42d65e65100407be` passed six Ubuntu/Windows × Python 3.11–3.13 jobs ([run 52830712688](https://github.com/AB772K/VoxRigor/actions/runs/52830712688)). PR #97's exact-head CI, package build and six-profile dependency/SBOM validation also passed before merge. There are no GitHub releases or version tags recorded at the audit snapshot, and no active repository rulesets were returned by the GitHub rulesets query.

The public-release issue still requires qualified third-party licensing/redistribution review, active version-tag protection, independent security/reproducibility review, and exact-tag validation/draft-release inspection. Passing CI does not complete those governance requirements.

## 9. Prioritized next research work

1. **Official ASVspoof 2021 parity:** use authorized local LA/PA official protocol, CM score, ASV score and C012 artifacts. Compare exact trial counts and every supported pooled/decomposed output against the pinned organizer package. Keep restricted data out of Git/CI/public reports.
2. **First approved benchmark:** resolve the rights/privacy review for one exact dataset release and complete an evidence-backed registry record before running empirical baselines.
3. **ASVspoof 5 adapter design:** map Track 1 and Track 2 separately to the current official protocol and metrics; enforce speaker/utterance disjointness and evaluation-set isolation. Do not reuse the ASVspoof 2021 t-DCF profile as if it were ASVspoof 5 minDCF/a-DCF.
4. **Empirical baselines:** run at least one authorized ASV and one authorized PAD baseline with immutable model/checkpoint revisions, preprocessing and score direction, sample/condition counts, calibration/threshold policy and uncertainty.
5. **PAD research workflow:** define a PAD-specific experiment manifest and uncertainty/condition analysis; retain APCER per attack species and BPCER rather than importing ASV metrics.
6. **Independent review:** have a reviewer examine the statistical protocol, benchmark parity, dataset rights/privacy and security boundary; record exact materials and findings.
7. **Research communication:** publish an experiment card or paper only after the above results exist. State negative findings and limitations; do not infer biometric accuracy from checkpoint smoke tests or synthetic CI fixtures.

## 10. Acceptance decision

**Research readiness: infrastructure implemented; empirical research not yet accepted.**

- Engineering: substantial and CI-validated.
- ASVspoof 2021 method: consistent with the inspected pinned formula/factor source; no real-data parity result.
- Approved datasets: none.
- Real model performance/generalization results: none demonstrated by the audited repository.
- Independent research review: not recorded.
- Public release: blocked by the documented Phase 8 gates.

The project is ready for a controlled, permissioned reference-parity and baseline study. It is not ready to claim validated biometric performance, official ASVspoof leaderboard parity, broad generalization, independent scientific validation, or unrestricted third-party redistribution.
