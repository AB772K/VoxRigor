# Phase 9 — Empirical Readiness and Blocker Register

**Review date:** 2026-12-30  
**Owner direction:** internal Phase 9 work is authorized under `docs/V1_0_SCOPE_ACCEPTANCE.md`.  
**Current empirical state:** no real-world dataset has been approved for use by the VoxRigor registry; no audio or evaluation-key archive has been downloaded; no real-dataset performance result is claimed.

## 1. Decision for P9.3

The P9.3 exit criterion allows either reproducible baselines on approved datasets **or a documented blocker when suitable permissions/data are unavailable**. The second path is met by this register.

**P9.3 status: blocker documented; no baseline run.**

This is a workflow/decision record, not a performance result and not an approval to use any candidate dataset. P9.3 does not claim EER, APCER, BPCER, min t-DCF, minDCF, a-DCF, or cross-dataset generalization on real recordings.

## 2. Dataset candidates and current permissions state

| Candidate | Public source metadata checked | Current registry state | Blocking issue |
|---|---|---|---|
| In-The-Wild | Fraunhofer original and a later Hugging Face repackage | `not_reviewed`; `permission_required`; redistribution `not_assumed` | Original source page and repackage expose different licence statements; source-audio provenance, file-level hashes, content rights and consent have not been reconciled. |
| ASVspoof 2021 LA | Zenodo 4837263, version 1.1; official challenge index | `not_reviewed`; `permission_required`; redistribution `not_assumed` | ODC-By is database-level evidence, not confirmation of rights/consent in each voice recording. No archive downloaded. |
| ASVspoof 2021 PA | Zenodo 4834716, version 1.0; official challenge index | `not_reviewed`; `permission_required`; redistribution `not_assumed` | Same content-rights/consent limitation. No archive downloaded. |
| ASVspoof 2021 DF | Zenodo 4835108, version 1.0; official challenge index | `not_reviewed`; `permission_required`; redistribution `not_assumed` | Official index says ODC Attribution while the DF Zenodo metadata lists ODbL 1.0. The controlling licence for this exact release is unresolved; content rights/consent are also not established. |

Candidate record files:

- `docs/datasets/in-the-wild-candidate.json`
- `docs/datasets/asvspoof2021-la-candidate.json`
- `docs/datasets/asvspoof2021-pa-candidate.json`
- `docs/datasets/asvspoof2021-df-candidate.json`

The ASVspoof 2021 official index links the three track databases and states an Open Data Commons Attribution licence for the databases. The LA and PA Zenodo records separately show ODC-By 1.0. The DF Zenodo record's ODbL metadata conflicts with the official index's blanket ODC Attribution statement. This discrepancy is preserved, not silently resolved.

An ODC database licence does not itself establish individual audio-content rights, participant consent, publicity/personality rights, data-protection compliance, permitted research purposes or permitted redistribution. A public download endpoint also does not establish those matters. All four records remain metadata candidates only.

## 3. Metric and protocol dependency

The ASVspoof 2021 tracks must not be treated as if they shared one evaluation metric:

- **LA and PA:** the challenge's primary metric is minimum tandem Detection Cost Function (min t-DCF), based on a CM gated in front of an ASV system. It requires CM bona-fide/spoof scores plus the relevant ASV operating-point error rates, cost/priors, and track/subset-specific C012 coefficients or the compatible ASV trial metadata and ASV scores needed to recompute those coefficients.
- **DF:** there is no ASV system in this sub-challenge; the challenge metric is EER. Do not report DF as an ASV-tandem min t-DCF track.

The official evaluation package uses the full challenge keys and metadata and calculates pooled and decomposed metrics over declared conditions. Its guide supports organizer-provided C012 or recomputation with official/own ASV scores. The VoxRigor adapter currently imports only local CM score files and track metadata. It does not yet import/reconcile ASV score files, reproduce C012 generation, calculate official min t-DCF, or reproduce all challenge-specific decomposed aggregation.

The importer also requires the score-producing system's direction to be supplied explicitly. A challenge track name must not be used to guess whether a particular system's raw scores are higher-is-genuine or lower-is-genuine.

## 4. What has actually been implemented

- Dataset registry Pydantic model, JSON Schema, and conservative validation tests are merged.
- In-The-Wild, ASVspoof LA, PA and DF metadata candidates are recorded. All are unapproved.
- The ASVspoof 2021 CM score importer supports LA/PA/DF local score/protocol formats, strict trial-ID joins, malformed/duplicate/missing/extra trial rejection, split selection, threshold provenance, and operator-declared score direction.
- Importer regression tests use synthetic protocol/score fixtures. Those tests validate parsing and error handling only; they are not recordings, an empirical biometric baseline, or a comparison against organizer reference outputs.
- PR #89 (importer) and PR #92 (score-direction hardening) are merged. Their PR validation passed: six CI environments, six dependency/SBOM profiles, and thirteen build/install jobs on the relevant final PR heads. PR #91 (PA/DF registry candidates) passed its six-environment CI and is merged.

No dataset archive, raw audio, keys archive, or reference C012 array was downloaded or committed by this work. No real-dataset score output was produced.

## 5. Unblocking requirements

Do not start a real-data run until the following have been recorded for the exact dataset release and intended research scope:

1. Written confirmation from the data publisher/organizer or a qualified rights review that covers the intended use of individual audio contents, not only database rights. Record any restrictions and whether local analysis, derived scores, and publication of aggregate results are allowed.
2. A documented lawful basis/consent position, privacy safeguards, retention period and deletion process for identifiable voice recordings.
3. Exact release revision, official protocol revision, verified archive integrity hashes, authorized access date and trial/split accounting.
4. For LA/PA min t-DCF, a compatible official C012 set or the ASV trial metadata/score files and cost-model inputs used to derive it. Preserve track, subset, condition and coefficient provenance. For DF, use the challenge EER methodology rather than min t-DCF.
5. A reference comparison against organizer outputs on the same score data, labels, subset, score orientation and condition aggregation before claiming challenge-metric parity.

When these prerequisites are met, reopen P9.1/P9.2 as appropriate and run the smallest reproducible baseline first. Keep audio and restricted keys outside the public repository and ordinary CI.

## 6. Dependent workstreams

- **P9.4 cross-dataset study:** blocked until at least two approved, protocol-compatible datasets and reproducible baselines exist. Do not combine results across non-equivalent protocols or operating points.
- **P9.5 physical capture path:** remains a deferred optional extension until an actual equipment inventory, controlled capture protocol, participant consent and data-handling process are approved. Digital score/import fixtures are not physical capture evidence.
- **P9.6 reproducibility package:** the existing manifests, score hashes and report machinery provide a foundation, but a complete third-party reproduction package for a real Phase 9 empirical result is not yet possible because there is no approved result to reproduce.
- **P9.7 independent research review:** remains open for a genuine external methodological review. Owner approval and the earlier conditional first-party code/documentation assessment are not independent research review.

## References checked

- ASVspoof 2021 official index: https://www.asvspoof.org/index2021.html
- ASVspoof 2021 evaluation-package README: https://github.com/asvspoof-challenge/2021/blob/main/eval-package/README.md
- ASVspoof 2021 evaluation plan: https://www.asvspoof.org/asvspoof2021/asvspoof2021_evaluation_plan.pdf
- LA Zenodo record, version 1.1: https://zenodo.org/records/4837263
- PA Zenodo record, version 1.0: https://zenodo.org/records/4834716
- DF Zenodo record, version 1.0: https://zenodo.org/records/4835108
- ODC-By 1.0 legal text: https://opendatacommons.org/licenses/by/1-0/

**Status discipline:** this register records blockers and implementation evidence. It is not a legal opinion, consent determination, security audit, third-party certification, official challenge score, or independent review.
