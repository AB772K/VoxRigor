# ASVspoof 2021 Countermeasure Score Import

VoxRigor can import operator-supplied ASVspoof 2021 countermeasure (CM) score files for the LA, PA and DF tracks into its normalized score-trial format.

This adapter is an **offline format importer**, not a dataset downloader, challenge certification or implementation of the official ASVspoof min t-DCF evaluator.

## Input files

Provide the track's official `trial_metadata.txt` and the corresponding two-column CM `score.txt` file.

The protocol file is whitespace-separated and uses a track-specific field layout:

| Track | Protocol fields |
|---|---|
| LA | speaker, trial, codec, transmission, attack, label, trim, subset |
| PA | speaker, trial, ASV room, ASV microphone, distance, attacker room, attacker microphone, attacker device, attacker-to-talker distance, label, trim, subset |
| DF | speaker, trial, compression, source, attack, label, trim, subset, vocoder, task, team, gender pair, language |

The score file contains the trial ID and one numeric CM score per row. The importer joins by trial ID rather than relying on row order. The two files must contain exactly the same unique trial IDs. Missing scores, extra scores, duplicate IDs, invalid labels, malformed rows and non-finite values are rejected.

The importer preserves the official subset, speaker ID, attack code and available condition metadata. The PA track is explicitly labelled as a physical-access condition; the importer does not claim to reproduce a physical setup or recording path.

## Command

Install VoxRigor and run the command using the local paths supplied by the dataset operator:

```powershell
voxrigor benchmark import-asvspoof2021-cm .\keys\LA\CM\trial_metadata.txt .\scores\score.txt --track LA --subset eval --threshold 0.0 --score-direction higher_is_genuine --threshold-selection-split progress --access-date 2026-12-30 --output-dir .\runs\asvspoof2021-la
```

For another track, change `--track` to `PA` or `DF` and use that track's matching protocol and score files.

- `--threshold` is required. It must be declared in the score's original scale.
- `--score-direction` is required and must match the producer's actual score semantics: `higher_is_genuine` or `lower_is_genuine`. Do not infer this from the track name. The official reference tooling exposes score inversion for some LA/PA evaluation paths, so verify the scoring convention for the system that produced the file.
- `--threshold-selection-split` is optional. When supplied, it must differ from the evaluation subset and contain both bona-fide and spoof trials. This records development-split threshold provenance; it does not select the threshold automatically.
- Without `--threshold-selection-split`, the threshold is recorded as externally supplied.
- `--access-date` is optional and records the date the operator actually accessed/obtained the files. It is never inferred by the importer.
- The output directory must not already contain `scores.csv` or `benchmark.json`.

The importer produces:
- `scores.csv`: normalized VoxRigor score-trial records;
- `benchmark.json`: manifest containing source/protocol details, score hash, threshold provenance and the operator-supplied access date (when provided).

Then run the normal PAD evaluator:

```powershell
voxrigor benchmark validate .\runs\asvspoof2021-la\benchmark.json
voxrigor benchmark run .\runs\asvspoof2021-la\benchmark.json --output .\runs\benchmarks
```

## Interpretation and limitations

The ASVspoof 2021 evaluator and protocol definitions are challenge-specific. This adapter imports countermeasure scores and retains the track metadata; it does **not** currently reproduce the official challenge's min t-DCF pipeline, its ASV-score/C012 coefficient handling, or every challenge-specific aggregation rule. Do not compare VoxRigor's generic PAD report directly with official challenge leaderboard values unless the protocol, metric definition, trial population and operating-point assumptions have been reconciled.

The threshold and score direction are explicit inputs. VoxRigor does not select a threshold from the evaluation subset, and it does not assume that every system's raw CM scores share one orientation. The operator must select the direction documented by the score producer; the manifest records that choice. The official ASVspoof evaluation tooling and baseline code include score-inversion handling, so direction must be checked rather than inferred from LA, PA or DF alone.

## Rights, privacy and data handling

The command reads local files only. It does not fetch keys, metadata, scores or audio; it does not verify account agreements, dataset terms, participant consent, permitted research use or redistribution rights. The generated manifest deliberately identifies the dataset terms as requiring operator verification.

Before using ASVspoof files, read the current official challenge terms and obtain the files through an authorized channel. Do not commit score files, protocol metadata containing sensitive identifiers, raw audio or derived participant data to the public repository. Do not redistribute any of those materials unless the applicable terms permit it.

## Reference sources

- [ASVspoof 2021 official evaluation package](https://github.com/asvspoof-challenge/2021/tree/main/eval-package)
- [ASVspoof challenge website](https://www.asvspoof.org/index2021.html)
