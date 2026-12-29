from __future__ import annotations

import json
from pathlib import Path

from jsonschema import Draft202012Validator

from voxrigor.benchmarking.registry import DatasetRegistryEntry

ROOT = Path(__file__).parents[1]


def test_dataset_registry_schema_is_valid_and_accepts_model_output() -> None:
    schema = json.loads(
        (ROOT / "schemas/dataset-registry-entry-0.1.schema.json").read_text(encoding="utf-8")
    )
    Draft202012Validator.check_schema(schema)
    record = {
        "schema_version": "0.1",
        "dataset_id": "example-dataset",
        "dataset_name": "Example research dataset",
        "dataset_version": "release-1",
        "task": "asv",
        "source": {
            "source_url": "https://example.org/dataset",
            "access_method": "official_download",
            "accessed_on": "2026-12-30",
            "release_revision": "release-1",
        },
        "license": {
            "license_name": "Terms to be reviewed",
            "review_status": "not_reviewed",
            "use_permission": "unknown",
            "redistribution": "not_assumed",
        },
        "protocols": [
            {
                "protocol_id": "evaluation",
                "protocol_version": "1",
                "split_names": ["train", "dev", "eval"],
            }
        ],
        "privacy": {
            "contains_raw_audio": True,
            "contains_identifiable_voice": True,
            "consent_status": "not_verified",
            "retention_policy": "Access-controlled local storage only.",
        },
    }
    model = DatasetRegistryEntry.model_validate(record)
    Draft202012Validator(schema).validate(model.model_dump(mode="json"))


def test_dataset_registry_schema_rejects_permitted_redistribution_without_review() -> None:
    schema = json.loads(
        (ROOT / "schemas/dataset-registry-entry-0.1.schema.json").read_text(encoding="utf-8")
    )
    record = {
        "schema_version": "0.1",
        "dataset_id": "example-dataset",
        "dataset_name": "Example research dataset",
        "dataset_version": "1",
        "task": "pad",
        "source": {
            "source_url": "https://example.org/dataset",
            "access_method": "official_download",
            "release_revision": "1",
        },
        "license": {
            "license_name": "Unknown",
            "review_status": "not_reviewed",
            "redistribution": "permitted",
        },
        "protocols": [
            {
                "protocol_id": "official",
                "protocol_version": "1",
                "split_names": ["eval"],
            }
        ],
        "privacy": {
            "contains_raw_audio": False,
            "contains_identifiable_voice": False,
            "consent_status": "not_applicable",
            "retention_policy": "Keep metadata only.",
        },
    }
    assert list(Draft202012Validator(schema).iter_errors(record))


def test_in_the_wild_candidate_file_validates_against_schema() -> None:
    schema = json.loads(
        (ROOT / "schemas/dataset-registry-entry-0.1.schema.json").read_text(encoding="utf-8")
    )
    candidate = json.loads(
        (ROOT / "docs/datasets/in-the-wild-candidate.json").read_text(encoding="utf-8")
    )
    model = DatasetRegistryEntry.model_validate(candidate)

    assert model.license.review_status == "not_reviewed"
    assert model.license.redistribution == "not_assumed"
    Draft202012Validator(schema).validate(model.model_dump(mode="json"))


def test_asvspoof_candidate_records_validate_conservatively() -> None:
    schema = json.loads(
        (ROOT / "schemas/dataset-registry-entry-0.1.schema.json").read_text(encoding="utf-8")
    )
    validator = Draft202012Validator(schema)
    for name in (
        "asvspoof2021-pa-candidate.json",
        "asvspoof2021-df-candidate.json",
    ):
        candidate = json.loads(
            (ROOT / "docs/datasets" / name).read_text(encoding="utf-8")
        )
        model = DatasetRegistryEntry.model_validate(candidate)
        assert model.license.review_status == "not_reviewed"
        assert model.license.use_permission == "permission_required"
        assert model.license.redistribution == "not_assumed"
        assert model.privacy.consent_status == "not_verified"
        assert model.source.archive_sha256 is None
        validator.validate(model.model_dump(mode="json"))
