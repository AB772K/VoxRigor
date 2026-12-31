# ASVspoof 5 Track 1 — Research Protocol Draft

**Status:** research design draft; not preregistered and not an empirical result  
**Prepared:** 31 December 2026  
**Framework target:** VoxRigor score-only ASVspoof 5 Track 1 adapter  
**Dataset status:** candidate only; use permission and audio-content rights not approved

## 1. Research question

How do selected speech deepfake countermeasures perform on the official ASVspoof 5 Track 1 evaluation protocol, and how does error distribution vary across the official attack and signal-condition metadata?

This protocol is limited to standalone presentation-attack/deepfake countermeasure (CM) score evaluation. It does not assess speaker verification, full authentication protocols, physical capture security or the entire voice-authentication system.

## 2. Planned hypotheses

- **H1:** pooled Track 1 performance will conceal meaningful variation across attack and signal-condition groups.
- **H2:** a model's ranking and error profile may differ across attack families and signal conditions.
- **H3:** calibrated likelihood-ratio outputs will be required to interpret actDCF and Cllr; arbitrary similarity/logit scores will be reported only with metrics that do not require an LLR interpretation.

These are hypotheses to test, not findings. No expected score, improvement or leaderboard position is asserted.

## 3. Dataset and access gate

Primary candidate: ASVspoof 5 Track 1. The candidate record is docs/datasets/asvspoof5-track1-candidate.json.

Do not begin an empirical run until all of the following are recorded:
1. Exact archive release and protocol/key revision, obtained through the authorized source route.
2. Qualified review of database terms and individual audio-content, privacy, consent and data-protection rights.
3. Confirmation that intended academic/research use is permitted and any organizer registration or agreement conditions are met.
4. Exact file inventory and hashes in local-only provenance.
5. Compliance with the official split, open-condition speaker/utterance overlap rules and evaluation-isolation requirements.

Raw recordings, keys and identity-bearing protocol metadata stay outside the public repository and CI. Public metadata availability is not permission to use or redistribute audio.

## 4. Planned systems

Evaluate the official Track 1 baseline implementations first, subject to separate review of source code, checkpoints, training-data terms and dependency notices. An implementation name alone is insufficient: each run must pin the immutable source revision, checkpoint SHA-256, inference backend, preprocessing and score semantics.

A second system may be included only if it is evaluated on the same official trials under the same protocol and its artifact provenance is recorded. Do not combine ASV and PAD scores or describe a PAD model as a speaker verifier.

## 5. Evaluation and metrics

Primary metric: official Track 1 normalized minDCF using the challenge cost model.

Secondary metrics:
- EER using the organizer's stepwise DET and threshold-selection convention.
- actDCF only when the submitted score values are explicitly declared to be log-likelihood ratios and the score producer/calibration provenance supports that interpretation.
- Cllr only when scores satisfy the log-likelihood-ratio interpretation; otherwise mark it not computed.

VoxRigor implements the Track 1 score-level calculations in src/voxrigor/benchmarking/asvspoof5.py. The adapter is pinned to the organizer evaluation-package commit recorded in its output. Synthetic tests are software fixtures, not challenge-data parity.

Report class counts, exclusions, score direction, score semantics, selected thresholds, cost model, protocol hash, score hash, model/checkpoint hash, source revision and software environment. Preserve the distinction between the official challenge metrics and VoxRigor's generic EER/ROC/APCER/BPCER reporting.

## 6. Condition analysis and uncertainty

Where official metadata and permitted access allow, report results by official attack and signal-condition fields without changing the official pooled evaluation.

For exploratory condition comparisons:
- Publish per-condition bona-fide/spoof counts and mark cells with a missing class as not computable.
- Do not pool condition scores to create a new threshold unless the official metric specifically requires it.
- Use speaker/source-cluster resampling for uncertainty only when the protocol permits it and cluster identifiers are available and valid.
- Report the number of clusters, seed, replicates, confidence level and failed bootstrap replicates.
- Treat small or non-independent condition cells as descriptive; do not overstate inferential certainty.

No subgroup or condition result may be presented as representative when its sample accounting is incomplete.

## 7. Leakage and evaluation isolation

Keep train, development and evaluation partitions unchanged. Use development data only for choices explicitly allowed by the official protocol. Do not use evaluation scores/labels to fit a calibrator, choose a threshold, normalise scores, select a model or tune hyperparameters. Enforce speaker and utterance disjointness according to the challenge plan. Preserve official test utterance identity correspondence when joining score files, but do not publish raw identity-bearing identifiers.

## 8. Reproducibility package

A completed study should include:
- protocol and data manifest with exact revision and local hashes;
- software commit, environment lock and invocation;
- model source commit, checkpoint hashes and preprocessing configuration;
- score-file hashes and class/condition sample accounting;
- machine-readable metric output and human-readable report;
- deviations, exclusions, limitations and negative/inconclusive results.

The public package should contain code, schemas, manifests with non-sensitive metadata, synthetic tests and aggregate results permitted for publication. It should not contain challenge keys, raw recordings, identity-bearing metadata or restricted model/data artifacts.

## 9. Acceptance criteria

The study is ready for external research review only after the permission gate is satisfied, at least one model has been evaluated on the authorized official split, the score-level result is reconciled against the pinned organizer evaluator, all deviations and counts are recorded, and the run can be reconstructed from the provenance package.

A passing CI suite alone does not satisfy any empirical acceptance criterion.
