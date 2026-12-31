# ASVspoof 5 Track 1 — Implementation and Research Progress

**Prepared:** 31 December 2026  
**Repository baseline:** VoxRigor main at 81913e6abbd5ea2ebbfd6dc48ef0157e99f8450a  
**Status:** score-only adapter implementation proposed in PR; dataset candidate remains unapproved

## Why this work

ASVspoof 5 creates a contemporary evaluation target for standalone speech deepfake detection and spoofing-robust speaker verification. Its Track 1 and Track 2 have different tasks and metric definitions. VoxRigor's existing ASVspoof 2021 C012/min-tDCF implementation must not be reused as an ASVspoof 5 Track 1 or Track 2 implementation.

The official Track 1 reference package uses minDCF as its primary metric and EER, Cllr and actDCF as secondary metrics. Its cost model is Pspoof=0.05, Cmiss=1 and Cfa=10. Its EER uses the organizer's stepwise DET construction rather than VoxRigor's generic interpolated ASV EER. actDCF uses a fixed LLR operating threshold, while Cllr is an LLR scoring metric; arbitrary similarity scores are not automatically meaningful for either metric.

## Engineering additions

This PR introduces:
- a Track 1-only score evaluator, separate from ASVspoof 2021 and generic PAD reporting;
- official cost-model values and stepwise, stable DET/EER behavior including tie-order handling;
- score-direction normalization and class/count checks;
- opt-in actDCF/Cllr that records the operator's LLR assertion and does not claim it has authenticated calibration;
- machine-readable metric provenance pinning the organizer evaluation-package commit;
- synthetic tests for separation, score-direction equivalence, LLR metrics, ties, empty/single-class input, labels and non-finite values;
- an ASVspoof 5 candidate registry record that remains not-reviewed, permission-required and not approved for redistribution;
- a research protocol draft for a future Track 1 study.

## Research interpretation

The adapter is a score-only evaluation component. It does not decode audio, train or run a baseline model, download the ASVspoof 5 archive, authenticate source files, verify dataset or checkpoint terms, or generate real benchmark results. The tests are synthetic hand-checked mechanics. Source-level consistency with the organizer's reference code does not equal real-data numerical parity.

The dataset package license distinguishes database rights from individual audio-content rights and notes that privacy/personality/data-protection rights may require separate permissions. The candidate record therefore remains unapproved pending qualified rights/privacy review and confirmation of the official access route. The official challenge's open-condition speaker/utterance overlap rules and evaluation isolation remain mandatory.

## Remaining acceptance work

1. Review the code and tests, then compare every Track 1 metric on authorized real challenge scores against the pinned organizer package, including tied scores and sample counts.
2. Confirm model source/checkpoint revisions, weight hashes, preprocessing, dependency licenses and training-data terms for each baseline.
3. Obtain qualified review of dataset database and audio-content rights, privacy/consent conditions and intended research use.
4. Run one authorized official-split baseline only after the rights/access gate is cleared; preserve exact split, speaker/utterance separation and evaluation isolation.
5. Record condition-stratified sample counts and uncertainty without altering the official pooled metric.
6. Obtain independent research review before making performance, novelty or generalization claims.

This work advances adapter engineering but does not close Phase 9.1, 9.2, 9.3 or the Phase 8 release gates.
