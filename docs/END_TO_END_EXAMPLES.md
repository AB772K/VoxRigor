# VoxRigor end-to-end research workflows

This guide joins the implemented commands into complete, reproducible workflows. Commands use PowerShell syntax unless stated otherwise. Replace local paths and identifiers with your own authorized, consented research data. Do not commit recordings, identity mappings, model caches, tokens or assessment artifacts to source control.

## 1. Offline score evaluation (ASV or PAD)

Start with the synthetic fixtures to validate the installation and report pipeline. The fixture scores are fabricated and are not model results.

From the repository root:

```powershell
voxrigor benchmark run .\examples\fixtures\asv_benchmark.json --output .\runs\fixture-asv
voxrigor benchmark run .\examples\fixtures\pad_benchmark.json --output .\runs\fixture-pad
```

The manifests point to their accompanying synthetic CSV score files and declare the held-out split, score direction and an externally supplied operating threshold. The output is a reproducible report from the fixture data. It is deliberately too small to support a statistical claim.

For real score files, create a manifest using [Benchmark Data Format](BENCHMARK_DATA_FORMAT.md). Declare the dataset source and license, exact protocol, evaluation split, score direction and threshold provenance. Use speaker/source grouping where the dataset metadata supports disjointness checks. Never select a threshold from the held-out evaluation split.

## 2. Local audio trials, model scoring and benchmark evaluation

This workflow uses explicitly selected local audio files. Before running it, prepare an audio-trial manifest following [Audio-Trial Manifest](AUDIO_TRIAL_MANIFEST.md). Use pseudonymous trial, speaker and source identifiers; place the audio under the manifest directory; and include only recordings you are authorized to process.

Install the relevant optional model adapter:

```powershell
# ECAPA-TDNN speaker verification
python -m pip install ".[speaker]"

# Or AASIST-L ONNX anti-spoofing
python -m pip install ".[pad-onnx]"
```

Run the model-to-score-to-report workflow:

```powershell
voxrigor models score-trials --manifest .\audio-trials.json --output-dir .\runs\inference\experiment-01
voxrigor benchmark run .\runs\inference\experiment-01\benchmark.json --output .\runs\benchmarks\experiment-01
```

The scoring workflow writes a Phase 2-compatible `scores.csv`, a benchmark manifest and an inference provenance sidecar. The sidecar records input/model hashes and preprocessing information without storing raw audio paths, waveform arrays or embedding vectors. The evaluator verifies the score and provenance hashes before producing metrics.

ECAPA returns a raw cosine similarity; AASIST-L returns a raw bona-fide logit. Neither is a calibrated probability. A smoke test confirms checkpoint loading and adapter execution, not biometric accuracy or cross-dataset generalization.

## 3. Controlled digital audio robustness conditions

Prepare a condition manifest with an in-scope clean baseline and the desired deterministic transformations. The current generator supports resampling, seeded Gaussian noise, 8 kHz μ-law companding and reverberation with a local impulse response.

```powershell
python -m pip install ".[audio]"
voxrigor audio conditions generate --manifest .\condition-experiment.json --output-dir .\runs\conditions\experiment-01
voxrigor models score-trials --manifest .\runs\conditions\experiment-01\audio-trials.json --output-dir .\runs\conditions\scored-01
voxrigor benchmark run .\runs\conditions\scored-01\benchmark.json --output .\runs\conditions\reports-01
```

The generated trial manifest retains condition labels and provenance so reports can compare clean and transformed trials. Digital signal transformations are not physical replay or acoustic-presentation tests; hardware, speaker, microphone, room and capture-path effects require a separately controlled physical experiment.

## 4. Local protocol/API security assessment

The current protocol engine is limited to loopback IP targets and the fixed local reference service. It does not scan remote hosts or DNS names. Open a first PowerShell terminal and start the fixed fixture:

```powershell
voxrigor protocol serve --fixture-profile fixed --port 8765 --challenge-ttl-seconds 3
```

In a second terminal, create an explicit local scope and run the checks:

```powershell
voxrigor protocol init-scope --target-url http://127.0.0.1:8765 --i-authorize-local-target --output .\protocol-scope.json
voxrigor protocol run --scope .\protocol-scope.json --output .\runs\protocol-fixed
```

The fixture uses disposable in-memory accounts and a deterministic synthetic assertion. It does not implement voice recognition, PAD or liveness detection. The intentionally vulnerable profile is only a controlled local demonstration:

```powershell
voxrigor protocol demo --fixture-profile vulnerable --output .\runs\protocol-vulnerable
```

Never point that vulnerable fixture at a real service. The scanner disables proxies and redirects and bounds requests, response sizes, timeouts and total request count. Reports omit request/response bodies, bearer tokens and fixture proofs.

## 5. Example plugin: metadata discovery and isolated execution

Install the core development package and the separate example plugin from the repository root:

```powershell
python -m pip install -e .
python -m pip install .\examples\plugins\demo-voice
```

Create `voxrigor.plugins.json` with an explicit no-permission allow-list:

```json
{
  "schema_version": "0.1",
  "enabled_plugins": [
    {
      "plugin_id": "demo.voice",
      "granted_permissions": []
    }
  ]
}
```

Metadata discovery and validation do not import plugin code:

```powershell
voxrigor plugins list
voxrigor plugins validate .\voxrigor.plugins.json
```

The ordinary `voxrigor run --plugin-config` path imports and runs trusted third-party code in the host process; it is not sandboxed. For the isolated path, use native Linux with rootless Podman, seccomp, cgroups v2 and an image identified by an immutable digest. Windows isolated execution is unsupported and fails closed.

On a supported Linux host, after preparing the project manifest, set the digest of the reviewed worker image and run one test:

```bash
export VOXRIGOR_PODMAN_WORKER_IMAGE="sha256:REPLACE_WITH_THE_64_HEX_IMAGE_DIGEST"
mkdir -p runs
provenance="$(pwd)/runs/demo-voice-provenance.json"
voxrigor plugins run-isolated \
  --project ./voxrigor.json \
  --plugin-config ./voxrigor.plugins.json \
  --plugin-id demo.voice \
  --test-id demo.voice.sdk-diagnostic \
  --provenance "$provenance" \
  --output ./runs \
  --worker-image "$VOXRIGOR_PODMAN_WORKER_IMAGE"
```

The provenance path must be absolute, new and unused. The image digest must refer to the worker image actually built and reviewed for your deployment. This demo plugin reports SDK wiring only; it does not test audio, biometrics or a security control. The worker is experimental and is not a production multi-tenant sandbox.

## Interpreting results

Keep the evidence boundary explicit in reports and papers:
- synthetic score fixtures are parser/metric fixtures, not a performance evaluation;
- real-model smoke tests validate execution, not accuracy;
- digital audio transformations are not physical replay tests;
- the Phase 5 reference service is a local synthetic fixture, not production authentication;
- the in-process plugin path is trusted-code execution;
- the isolated plugin path is experimental Linux rootless Podman only.

For data handling, consent, pseudonymization, retention and deletion expectations, read [Privacy and Data Handling](PRIVACY_AND_DATA_HANDLING.md). For supported operating systems and optional extras, see [Supported Environments](SUPPORTED_ENVIRONMENTS.md) and [Known Limitations](KNOWN_LIMITATIONS.md).
