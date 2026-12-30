# ASVspoof 2021 Countermeasure Score Import and Decomposed Metrics

VoxRigor imports operator-supplied ASVspoof 2021 countermeasure (CM) score files for the LA, PA and DF tracks into its normalized score-trial format. It provides pooled LA/PA min t-DCF and a condition-decomposed LA/PA evaluator using the official factor layouts. The decomposed evaluator accepts a complete, hash-bound JSON transcription of the corresponding C012 coefficients.

This is not a dataset downloader, challenge certification, model-inference pipeline or a claim of real-data parity with the organizer's complete evaluation package.

## Input files

Provide the track's official trial_metadata.txt and corresponding two-column CM score.txt file.

The protocol file is whitespace-separated and uses a track-specific field layout:

| Track | Protocol fields |
|---|---|
| LA | speaker, trial, codec, transmission, attack, label, trim, subset |
| PA | speaker, trial, ASV room, ASV microphone, distance, attacker room, attacker microphone, attacker device, attacker-to-talker distance, label, trim, subset |
| DF | speaker, trial, compression, source, attack, label, trim, subset, vocoder, task, team, gender pair, language |

The score file contains the trial ID and one numeric CM score per row. The importer joins by trial ID rather than relying on row order. The two files must contain exactly the same unique trial IDs. Missing scores, extra scores, duplicate IDs, invalid labels, malformed rows and non-finite values are rejected.

The importer preserves the official subset, speaker ID, attack code and available condition metadata. The PA track is explicitly labelled as a physical-access condition; the importer does not claim to reproduce a physical setup or recording path.

## Import command

Install VoxRigor and use local paths supplied by the dataset operator:

    voxrigor benchmark import-asvspoof2021-cm .\keys\LA\CM\trial_metadata.txt .\scores\score.txt --track LA --subset eval --score-direction higher_is_genuine --output-dir .\runs\asvspoof2021-la

For another track, change --track to PA or DF and use that track's matching protocol and score files.

- --score-direction is required and must match the score producer: higher_is_genuine or lower_is_genuine.
- --threshold is optional during import. Supply it when you also want VoxRigor's generic PAD operating-point report. Omit it for a threshold-free ASVspoof min t-DCF workflow.
- --threshold-selection-split is optional and requires --threshold. It records the distinct development split from which an operator selected the threshold; it does not select a threshold automatically.
- --access-date records the date the operator actually obtained/accessed the files. It is never inferred.
- The output directory must not already contain scores.csv or benchmark.json.

The importer produces scores.csv and benchmark.json. The normalized score file is SHA-256-bound to the manifest.

## Pooled LA/PA min t-DCF

The official ASVspoof 2021 evaluation package computes normalized min t-DCF from the organizer's C0/C1/C2 coefficients and a stepwise detection curve. The official configuration enables this metric for LA and PA; DF is EER-only. VoxRigor pins the reference semantics to organizer repository commit 9b33f5eca887bd3bf629e3fb79428cd9bb7ac972.

VoxRigor supports both pooled and condition-decomposed LA/PA metrics when the operator supplies the matching C012 coefficients and provenance. Neither command computes C012 from ASV scores or fetches official keys. For the pooled command, the supplied coefficients must match the exact track, subset, pooled condition, official ASV setup and cost model.

Create a C012 provenance JSON using schema schemas/asvspoof2021-c012-provenance-0.1.schema.json. It must include:
- track (LA or PA), subset (eval or progress), condition Pooled and exact protocol_id;
- SHA-256 of the imported scores.csv;
- C0, C1 and C2 copied from the matching official C012 record;
- how the coefficients were obtained, source name and URL;
- the exact coefficient artifact filename and its SHA-256; and
- the pinned official evaluation-package commit.

The original C012 artifact must be retained locally. Do not substitute a checksum of the JSON file for the checksum of the original coefficient artifact. The CLI checks that the artifact on disk has the declared SHA-256 and binds the provenance record to the manifest's exact score-file hash.

Run the evaluator:

    voxrigor benchmark asvspoof2021-min-tdcf .\runs\asvspoof2021-la\benchmark.json .\keys\LA\LA-C012-eval-provenance.json .\keys\LA\LA-C012-eval.npy --output .\runs\asvspoof2021-la\min-tdcf.json

Use the corresponding PA artifacts and manifest for PA. DF is intentionally rejected for this command. The output records normalized min t-DCF, the selected normalized score threshold, stepwise EER, class counts, coefficient provenance, score/manifest hashes and limitations.

The score orientation is normalized so larger values mean bona fide, but the declared orientation must still match the model's real score semantics. The reference package uses a stable, stepwise DET curve and an initial minimum-score-minus-0.001 sentinel threshold; VoxRigor mirrors those conventions for the pooled computation.

## Condition-decomposed LA/PA tables

The command `voxrigor benchmark asvspoof2021-decomposed` implements the condition groups declared in the organizer's pinned `eval-package/config.py`:

- **LA:** attack-code rows (A07–A19 plus Pooled) and codec columns (none, alaw, pstn, g722, ulaw, gsm, opus plus Pooled), for 112 cells.
- **PA:** ASV-room, ASV-microphone and bona-fide distance rows plus Pooled; attacker-room, attacker-microphone, attacker-to-talker distance, attacker-device and spoof distance columns plus Pooled, for 475 cells.

The official class applicability is retained: LA attack codes filter spoof trials only; PA ASV environment factors filter bona-fide trials as specified by the challenge, while attacker factors filter spoof trials. The evaluator derives each cell from the imported trial metadata, records bona-fide/spoof counts, and computes the organizer-style stepwise EER. It computes normalized min t-DCF only when a complete C0/C1/C2 triple is provided for that cell. A null triple explicitly marks unavailable coefficients; partial triples are rejected.

Create a JSON provenance sidecar conforming to `schemas/asvspoof2021-decomposed-c012-0.1.schema.json`. It must contain every official row/column pair exactly once, the exact imported `scores.csv` SHA-256, track/subset/protocol, coefficient source details, the pinned evaluation-package commit, and the SHA-256 of the original C012 artifact. Use the official factor labels verbatim (for example `A07` / `none` for LA or `R1` / `r1` for PA). The JSON `cells` entries contain `row_factor`, `column_factor`, and `c0`, `c1`, `c2`; set all three coefficient values to null only when that official cell has no usable coefficient triple.

Example invocation:

    voxrigor benchmark asvspoof2021-decomposed .\\runs\\asvspoof2021-la\\benchmark.json .\\keys\\LA\\decomposed-c012-provenance.json .\\keys\\LA\\LA-C012-eval.npy --output .\\runs\\asvspoof2021-la\\decomposed-report.json

The original coefficient artifact is required as a hash witness. VoxRigor does not load or unpickle the NumPy `.npy` file; this avoids executing pickle-backed object data in the framework. The operator must produce the JSON transcription from a trusted official artifact or an authorized recomputation, and record the exact method and source. Hash matching proves only that the supplied artifact is the one named by the sidecar; it does not prove the source or coefficient values are authentic or correct.

The decomposed output is an engineering implementation of the published factor layout. It does not yet generate C012 from ASV trial scores, and actual organizer score/C012 reconciliation remains pending. Do not describe synthetic fixture results as ASVspoof benchmark results.

### Important validation boundary

The pooled and decomposed algorithms are tested against synthetic hand-calculated fixtures derived from the pinned official reference semantics. This is not yet a real-data parity claim. Exact organizer-score/reference-output reconciliation and protocol-specific C012 provenance remain pending. VoxRigor checks the hashes and consistency of operator-provided values; it cannot independently prove that a coefficient file is authentic or that a coefficient set is correct for an experiment. Do not call a result an official leaderboard result until those checks are complete.

## Rights, privacy and data handling

The commands read local files only. They do not fetch keys, metadata, scores or audio; they do not verify account agreements, dataset terms, participant consent, permitted research use or redistribution rights. The dataset registry therefore keeps each candidate unapproved until its terms, content rights, protocol and privacy conditions are reviewed.

Before using ASVspoof files, read the current official challenge terms and obtain the files through an authorized channel. Do not commit score files, protocol metadata containing sensitive identifiers, raw audio or derived participant data to the public repository. Do not redistribute these materials unless the applicable terms permit it.

## Reference sources

- ASVspoof 2021 official evaluation package: https://github.com/asvspoof-challenge/2021/tree/9b33f5eca887bd3bf629e3fb79428cd9bb7ac972/eval-package
- ASVspoof challenge website: https://www.asvspoof.org/index2021.html
