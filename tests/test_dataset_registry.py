from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest
from pydantic import ValidationError

from voxrigor.benchmarking.registry import (
    DatasetAccessMethod,
    DatasetLicenseRecord,
    DatasetPrivacyRecord,
    DatasetProtocolRecord,
    DatasetRedistributionPermission,
    DatasetRegistryEntry,
    DatasetUsePermission,
    LicenseReviewStatus,
)

VALID_ENTRY = {
    "schema_version": "0.1",
    "dataset_id": "example-asv-dataset",
    "dataset_name": "Example consented ASV dataset",
    "dataset_version": "release-1",
    "task": "asv",
    "source": {
        "source_url": "https://example.org/dataset",
        "access_method": "signed_agreement",
        "accessed_on": "2026-12-30",
        "release_revision": "release-1-sha256-abc123",
    },
    "license": {
        "license_name": "Research agreement",
        "terms_url": "https://example.org/terms",
        "review_status": "not_reviewed",
        "use_permission": "permission_required",
        "redistribution": "not_assumed",
    },
    "protocols": [
        {
            "protocol_id": "official-eval",
            "protocol_version": "1.0",
            "split_names": ["train", "dev", "eval"],
            "official_protocol_url": "https://example.org/protocol",
        }
    ],
    "privacy": {
        "contains_raw_audio": True,
        "contains_identifiable_voice": True,
        "consent_status": "not_verified",
        "retention_policy": "Keep only in access-controlled local storage.",
    },
    "citation": "Example dataset citation.",
}


def test_registry_entry_accepts_complete_candidate_record() -> None:
    entry = DatasetRegistryEntry.model_validate(VALID_ENTRY)

    assert entry.dataset_id == "example-asv-dataset"
    assert entry.license.redistribution is DatasetRedistributionPermission.NOT_ASSUMED
    assert entry.source.access_method is DatasetAccessMethod.SIGNED_AGREEMENT
    assert entry.privacy.contains_identifiable_voice is True


def test_registry_entry_rejects_unverified_redistribution_permission() -> None:
    payload = {
        **VALID_ENTRY,
        "license": {
            **VALID_ENTRY["license"],
            "redistribution": "permitted",
        },
    }

    with pytest.raises(ValidationError, match="qualified review evidence"):
        DatasetRegistryEntry.model_validate(payload)


def test_registry_entry_requires_qualified_review_evidence_before_permission() -> None:
    payload = {
        **VALID_ENTRY,
        "license": {
            **VALID_ENTRY["license"],
            "review_status": "qualified_reviewed",
        },
    }

    with pytest.raises(ValidationError, match="reviewer identity"):
        DatasetRegistryEntry.model_validate(payload)


def test_registry_entry_accepts_a_qualified_review_with_exact_revision() -> None:
    license_record = DatasetLicenseRecord.model_validate(
        {
            "license_name": "Example research license",
            "terms_url": "https://example.org/license",
            "review_status": "qualified_reviewed",
            "use_permission": "academic_noncommercial",
            "redistribution": "permitted",
            "reviewer_name": "Reviewer Example",
            "reviewer_qualifications": "Documented software licensing qualifications.",
            "reviewed_on": date(2026, 12, 30),
            "reviewed_artifact_revision": "dataset-release-1",
        }
    )

    assert license_record.redistribution is DatasetRedistributionPermission.PERMITTED


def test_remote_access_requires_a_source_url() -> None:
    payload = {
        **VALID_ENTRY,
        "source": {
            "source_url": None,
            "access_method": "official_download",
            "release_revision": "1",
        },
    }

    with pytest.raises(ValidationError, match="source_url is required"):
        DatasetRegistryEntry.model_validate(payload)


def test_local_consent_entry_can_omit_remote_source_url() -> None:
    payload = {
        **VALID_ENTRY,
        "source": {
            "source_url": None,
            "access_method": "local_consent",
            "release_revision": "consented-recording-session-1",
        },
        "privacy": {
            "contains_raw_audio": True,
            "contains_identifiable_voice": True,
            "consent_status": "documented",
            "retention_policy": "Delete after the local experiment is complete.",
        },
    }

    entry = DatasetRegistryEntry.model_validate(payload)

    assert entry.source.source_url is None


def test_registry_entry_rejects_duplicate_protocol_ids() -> None:
    payload = {
        **VALID_ENTRY,
        "protocols": VALID_ENTRY["protocols"] * 2,
    }

    with pytest.raises(ValidationError, match="protocol_ids must be unique"):
        DatasetRegistryEntry.model_validate(payload)


def test_protocol_split_manifest_requires_file_and_hash_together() -> None:
    with pytest.raises(ValidationError, match="must be provided together"):
        DatasetProtocolRecord.model_validate(
            {
                "protocol_id": "eval",
                "protocol_version": "1",
                "split_names": ["eval"],
                "split_manifest_file": "split.json",
            }
        )


def test_protocol_split_names_must_be_unique_and_nonblank() -> None:
    base = {
        "protocol_id": "eval",
        "protocol_version": "1",
        "split_names": ["eval", "eval"],
    }

    with pytest.raises(ValidationError, match="must not contain duplicates"):
        DatasetProtocolRecord.model_validate(base)

    with pytest.raises(ValidationError, match="must not contain blank"):
        DatasetProtocolRecord.model_validate({**base, "split_names": ["eval", "  "]})


def test_identifiable_voice_data_requires_explicit_consent_state() -> None:
    with pytest.raises(ValidationError, match="cannot use consent_status"):
        DatasetPrivacyRecord.model_validate(
            {
                "contains_raw_audio": True,
                "contains_identifiable_voice": True,
                "consent_status": "not_applicable",
                "retention_policy": "local",
            }
        )


def test_registry_entry_rejects_unknown_fields() -> None:
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        DatasetRegistryEntry.model_validate({**VALID_ENTRY, "redistribution_allowed": True})


def test_commercial_use_requires_qualified_review_evidence() -> None:
    with pytest.raises(ValidationError, match="qualified review evidence"):
        DatasetLicenseRecord.model_validate(
            {
                "license_name": "Example terms",
                "use_permission": "commercial_allowed",
                "review_status": "owner_reviewed",
            }
        )


def test_review_identity_fields_must_not_be_whitespace_only() -> None:
    with pytest.raises(ValidationError, match="review identity fields"):
        DatasetLicenseRecord.model_validate(
            {
                "license_name": "Example terms",
                "review_status": "qualified_reviewed",
                "reviewer_name": "Reviewer",
                "reviewer_qualifications": "  ",
                "reviewed_on": "2026-12-30",
                "reviewed_artifact_revision": "release-1",
            }
        )


def test_remote_access_requires_an_access_date() -> None:
    payload = {
        **VALID_ENTRY,
        "source": {
            "source_url": "https://example.org/dataset",
            "access_method": "official_download",
            "release_revision": "release-1",
        },
    }

    with pytest.raises(ValidationError, match="accessed_on is required"):
        DatasetRegistryEntry.model_validate(payload)


@pytest.mark.parametrize(
    "split_path",
    ["/private/split.json", "../split.json", "C:\\\\private\\\\split.json"],
)
def test_protocol_split_manifest_path_must_be_relative(split_path: str) -> None:
    with pytest.raises(ValidationError, match="safe relative path"):
        DatasetProtocolRecord.model_validate(
            {
                "protocol_id": "eval",
                "protocol_version": "1",
                "split_names": ["eval"],
                "split_manifest_file": split_path,
                "split_manifest_sha256": "a" * 64,
            }
        )


def test_qualified_license_review_requires_terms_url() -> None:
    with pytest.raises(ValidationError, match="identified license and terms URL"):
        DatasetLicenseRecord.model_validate(
            {
                "license_name": "Example license",
                "review_status": "qualified_reviewed",
                "reviewer_name": "Reviewer Example",
                "reviewer_qualifications": "Licensing qualification record",
                "reviewed_on": "2026-12-30",
                "reviewed_artifact_revision": "release-1",
            }
        )


def test_split_manifest_path_rejects_blank_value() -> None:
    with pytest.raises(ValidationError, match="safe relative path"):
        DatasetProtocolRecord.model_validate(
            {
                "protocol_id": "eval",
                "protocol_version": "1",
                "split_names": ["eval"],
                "split_manifest_file": " ",
                "split_manifest_sha256": "a" * 64,
            }
        )


def test_in_the_wild_candidate_is_conservatively_unapproved() -> None:
    candidate_path = Path(__file__).parents[1] / "docs" / "datasets" / "in-the-wild-candidate.json"
    candidate = DatasetRegistryEntry.model_validate_json(candidate_path.read_text(encoding="utf-8"))

    assert candidate.license.review_status is LicenseReviewStatus.NOT_REVIEWED
    assert candidate.license.use_permission is DatasetUsePermission.PERMISSION_REQUIRED
    assert (
        candidate.license.redistribution is DatasetRedistributionPermission.NOT_ASSUMED
    )
    assert "CONFLICT" in candidate.license.license_name
