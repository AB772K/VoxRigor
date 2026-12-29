# Dataset Registry — Phase 9

**Schema:** `schemas/dataset-registry-entry-0.1.schema.json`  
**Model:** `voxrigor.benchmarking.registry.DatasetRegistryEntry`  
**Status:** Registry metadata model and validation added; no external dataset has yet been approved by this registry.

## Purpose

The registry records provenance, access conditions, license review state, protocol/split definitions and privacy/consent declarations for one exact dataset release. It is metadata only. It does not download, extract, open, bundle, publish or redistribute dataset files.

A dataset being publicly downloadable is not evidence of permission to use it for a particular purpose or redistribute it. Unknown or unreviewed rights remain explicit in the record.

## Required record fields

- Dataset identity: stable ID, dataset name, exact release/version and intended task (ASV, PAD or both).
- Source: official source URL when applicable, access method, access date and immutable release revision.
- License: license/terms name and URL, review status, allowed-use declaration, redistribution status and supporting reviewer record.
- Protocols: protocol ID/version, official protocol URL, split names and optional split-manifest path plus SHA-256.
- Privacy: whether raw audio and identifiable voice data are present, consent status and retention policy.

## Review-state rules

- `not_reviewed`, `owner_reviewed`, `qualified_reviewed` and `restricted` are separate states. An owner review is not represented as an independent or qualified review.
- `redistribution: permitted` and `use_permission: commercial_allowed` are rejected unless the record includes a qualified review status, reviewer identity, qualifications, review date and exact reviewed artifact revision.
- The validator records reviewer declarations; it does not authenticate the reviewer or determine whether their qualifications are sufficient.
- `not_assumed`, `permission_required` and `unknown` are valid conservative values. Do not replace them with permissive values for convenience.
- A split-manifest file and its SHA-256 must be declared together. Protocol IDs and split names must be unique within the record.

## Example metadata record

The following is a schema example only. The `example.invalid` URL is deliberately non-operational and does not identify a real dataset or grant permission.

```json
{
  "schema_version": "0.1",
  "dataset_id": "example-asv-dataset",
  "dataset_name": "Example ASV research dataset",
  "dataset_version": "release-1",
  "task": "asv",
  "source": {
    "source_url": "https://example.invalid/dataset",
    "access_method": "signed_agreement",
    "accessed_on": "2026-12-30",
    "release_revision": "release-1"
  },
  "license": {
    "license_name": "Terms pending review",
    "terms_url": "https://example.invalid/terms",
    "review_status": "not_reviewed",
    "use_permission": "permission_required",
    "redistribution": "not_assumed"
  },
  "protocols": [
    {
      "protocol_id": "official-evaluation",
      "protocol_version": "1",
      "split_names": ["train", "development", "evaluation"],
      "official_protocol_url": "https://example.invalid/protocol"
    }
  ],
  "privacy": {
    "contains_raw_audio": true,
    "contains_identifiable_voice": true,
    "consent_status": "not_verified",
    "retention_policy": "Access-controlled local storage; delete when the authorized experiment ends."
  }
}
```

## Programmatic validation

```python
import json
from pathlib import Path

from voxrigor.benchmarking.registry import DatasetRegistryEntry

payload = json.loads(Path("dataset-registry-entry.json").read_text(encoding="utf-8"))
entry = DatasetRegistryEntry.model_validate(payload)
print(entry.dataset_id, entry.license.review_status)
```

The JSON Schema can be applied with any Draft 2020-12 validator. The Pydantic model and schema tests are part of the Phase 9 CI suite.

## Current registry state

No real dataset entry is approved yet. Candidate datasets remain listed in [Dataset, Model and Artifact Policy](DATASET_AND_MODEL_POLICY.md), with their permission cautions. The first Phase 9 dataset must be selected only after its exact release, official terms, access method, protocol and consent/privacy requirements have been verified. Dataset files remain outside the repository unless their terms explicitly allow redistribution.


## First candidate record — In-The-Wild

The initial candidate metadata record is `docs/datasets/in-the-wild-candidate.json`. It is deliberately **not approved for use or redistribution**.

The source check found conflicting license statements: Fraunhofer's original dataset page labels the dataset and associated documentation CC BY-NC 4.0, while the later `SpeechAntiSpoofingBenchmarks/InTheWild` Hugging Face repackaging labels that repository Apache-2.0. A repackaging license does not, by itself, resolve rights in the original audio. Treat use as permission-required and redistribution as not-assumed until exact audio provenance, original source terms, repackaging contributions and any additional rights are reconciled.

The candidate record pins the visible repackaging commit `a957f25`, but the original archive provenance and file-level content hashes have not been independently established. The dataset has not been downloaded, loaded or added to the repository. Do not start a benchmark run until the source, access conditions, protocol and privacy/consent requirements are resolved.

Public source pages:
- Original Fraunhofer dataset page: https://deepfake-demo.aisec.fraunhofer.de/in_the_wild
- Repackaged Hugging Face dataset card: https://huggingface.co/datasets/SpeechAntiSpoofingBenchmarks/InTheWild
- Repackaged dataset revision/file tree: https://huggingface.co/datasets/SpeechAntiSpoofingBenchmarks/InTheWild/tree/a957f25


## ASVspoof 2021 track-specific candidates

Three track-specific candidate records were added after checking the challenge index, evaluation-package documentation and their respective Zenodo records:

- `docs/datasets/asvspoof2021-la-candidate.json` — LA database, Zenodo record 4837263 / DOI 10.5281/zenodo.4837263, version 1.1.
- `docs/datasets/asvspoof2021-pa-candidate.json` — PA database, Zenodo record 4834716 / DOI 10.5281/zenodo.4834716.
- `docs/datasets/asvspoof2021-df-candidate.json` — DF database, Zenodo record 4835108 / DOI 10.5281/zenodo.4835108.

All three records are **candidates only**. Each keeps `review_status=not_reviewed`, `use_permission=permission_required`, `redistribution=not_assumed` and `consent_status=not_verified`. The metadata pages were checked on 2026-12-30; no audio archive was downloaded, and no record has an archive SHA-256. The recorded date is not a claim that the audio files were downloaded or that the operator has participant consent.

### LA and PA licence and audio-content limitation

The ASVspoof challenge page describes its LA, PA and DF databases as available under an Open Data Commons Attribution Licence. The LA Zenodo record (version 1.1) and PA Zenodo record (version 1.0) also identify ODC-By v1.0. That is useful database-level evidence, but ODC-By does not itself grant rights in individual audio contents, and it identifies privacy, data-protection and personality rights as potentially separate. The PA record therefore does not approve raw-voice research or redistribution on its own. Keep the candidate blocked until content-level rights, applicable consent/legal requirements and permitted research use are resolved.

### DF licence discrepancy

The ASVspoof challenge index says ODC Attribution for the databases, while the DF Zenodo record lists ODbL v1.0. These are distinct Open Data Commons licences. Do not assume one metadata value silently overrides the other; resolve the controlling licence for that exact DF release with the publisher before use. Individual audio-content rights and consent remain unverified regardless.

### References checked

- Official ASVspoof 2021 index and dataset/keys links: https://www.asvspoof.org/index2021.html
- Official evaluation-package README and track protocol metadata: https://github.com/asvspoof-challenge/2021/blob/main/eval-package/README.md
- LA Zenodo record (version 1.1): https://zenodo.org/records/4837263
- PA Zenodo record (version 1.0): https://zenodo.org/records/4834716
- DF Zenodo record (version 1.0): https://zenodo.org/records/4835108
- ODC-By 1.0 legal text: https://opendatacommons.org/licenses/by/1-0/

The registry model is not a legal opinion or access-control mechanism. Public download availability and a database licence do not establish permission for every voice file or every research purpose.


The P9.3 empirical baseline decision is recorded in [Phase 9 Empirical Readiness and Blocker Register](PHASE_9_EMPIRICAL_READINESS.md). The blocker document explains why the current candidate records do not authorize a real-data benchmark and distinguishes the LA/PA ASV-tandem min t-DCF requirements from DF's EER metric.
