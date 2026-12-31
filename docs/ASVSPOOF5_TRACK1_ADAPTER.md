# ASVspoof 5 Track 1 Score Adapter

VoxRigor provides a score-only implementation of the ASVspoof 5 Track 1 metric set. It is deliberately separate from the ASVspoof 2021 importer and its C012/min-tDCF logic.

## Scope and metric boundary

Track 1 evaluates standalone speech deepfake countermeasures. The adapter computes:
- **minDCF** for arbitrary finite bona-fide/spoof scores using the Track 1 cost model;
- **EER** using the organizer's stable stepwise DET curve and first minimum absolute FRR/FAR difference;
- **actDCF** and **Cllr** only when the operator explicitly declares that the normalized scores are log-likelihood ratios.

The challenge Track 1 cost model is Pspoof=0.05, Cmiss=1 and Cfa=10. Score direction is normalized so larger scores indicate bona-fide speech. The organizer reference package sorts concatenated bona-fide then spoof scores with a stable sort and uses a minimum-score-minus-0.001 sentinel threshold; the adapter preserves these details, including the reference tie-order behavior.

The metric reference is pinned to organizer repository commit fe23d3053a0889b305d98c9e4cadf418c213d972. It is a source-level implementation reference, not a claim of real-data numerical parity. The output includes the reference commit and score-semantic assertion.

## Usage

Create a generic PAD score dataset manifest from an authorized Track 1 score CSV using the usual voxrigor benchmark init --task pad command. Use exact labels bonafide and spoof, and set the evaluation split and source/protocol metadata truthfully.

Run:

~~~text
voxrigor benchmark asvspoof5-track1 path/to/benchmark.json
~~~

For scores that are already calibrated log-likelihood ratios in the normalized higher-is-bona-fide direction, and only when the score producer supports that assertion:

~~~text
voxrigor benchmark asvspoof5-track1 path/to/benchmark.json --scores-are-llr
~~~

An operator flag is an assertion, not automatic proof of calibration. Without the flag, VoxRigor reports minDCF and EER and leaves actDCF/Cllr null with an explanation. It does not silently treat arbitrary similarity scores or logits as LLRs.

Add --output report.json to write a new JSON file. Existing files are never overwritten.

## Input and limits

The command loads a VoxRigor PAD score manifest and verifies its score-file hash. It does not decode audio, run RawNet2/AASIST, download challenge data, authenticate the dataset source or verify rights. It does not replace the organizer's evaluation package, reproduce hidden challenge infrastructure, or establish official leaderboard parity.

Synthetic regression fixtures check formula mechanics, cost normalization, score direction, non-finite inputs, class requirements and stable tie handling. Authorized real-data comparison and independent methodology review remain open.

## Dataset and protocol rights

The registry entry docs/datasets/asvspoof5-track1-candidate.json is unapproved. The challenge database license covers database rights, not automatically every recording or a participant's privacy/personality rights. No archive has been downloaded, and no permission or consent is inferred. The official challenge's speaker/utterance overlap and evaluation-isolation requirements remain mandatory. Keep raw audio, keys and identity-bearing metadata out of public Git and CI.

## References

- ASVspoof 5 evaluation plan, Phase 2: https://www.asvspoof.org/file/ASVspoof5___Evaluation_Plan_Phase2.pdf
- Organizer evaluation package: https://github.com/asvspoof-challenge/asvspoof5/tree/fe23d3053a0889b305d98c9e4cadf418c213d972/evaluation-package
- Dataset record: https://zenodo.org/records/14498691
- ASVspoof 5 resource paper: https://doi.org/10.1016/j.csl.2025.101825
