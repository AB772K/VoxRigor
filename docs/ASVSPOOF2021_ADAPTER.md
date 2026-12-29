# ASVspoof 2021 Countermeasure Score Import and Pooled min t-DCF

VoxRigor imports operator-supplied ASVspoof 2021 countermeasure (CM) score files for the LA, PA and DF tracks into its normalized score-trial format. It also provides a narrowly scoped pooled normalized min t-DCF evaluator for LA and PA when the operator supplies matching C012 coefficients and their provenance.

This is not a dataset downloader, challenge certification or a complete reproduction of the official decomposed evaluation tables.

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

VoxRigor currently supports the **pooled** LA/PA metric only. It does not compute C012 from ASV scores, fetch official keys, or implement the official condition-decomposed LA/PA tables. For every run, the supplied coefficients must match the exact track, subset, pooled condition, official ASV setup and cost model.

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

### Important validation boundary

The algorithm is tested against hand-calculated fixtures derived from the pinned official reference semantics. This is not yet a real-data parity claim. Exact organizer-score/reference-output reconciliation, protocol-specific C012 provenance, and the condition-decomposed outputs remain pending. VoxRigor checks the hashes and consistency of operator-provided values; it cannot independently prove that a coefficient file is authentic or that a coefficient set is correct for an experiment. Do not call a result an official leaderboard result until those checks are complete.

## Rights, privacy and data handling

The commands read local files only. They do not fetch keys, metadata, scores or audio; they do not verify account agreements, dataset terms, participant consent, permitted research use or redistribution rights. The dataset registry therefore keeps each candidate unapproved until its terms, content rights, protocol and privacy conditions are reviewed.

Before using ASVspoof files, read the current official challenge terms and obtain the files through an authorized channel. Do not commit score files, protocol metadata containing sensitive identifiers, raw audio or derived participant data to the public repository. Do not redistribute these materials unless the applicable terms permit it.

## Reference sources

- ASVspoof 2021 official evaluation package: https://github.com/asvspoof-challenge/2021/tree/9b33f5eca887bd3bf629e3fb79428cd9bb7ac972/eval-package
- ASVspoof challenge website: https://www.asvspoof.org/index2021.html
