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
