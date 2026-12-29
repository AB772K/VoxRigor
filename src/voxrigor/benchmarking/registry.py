"""Permission-aware metadata records for external research datasets.

This module validates registry metadata only. It does not download, open, copy,
or redistribute dataset files and it does not grant legal permission to use them.
"""

from __future__ import annotations

from datetime import date
from enum import StrEnum
from pathlib import PurePosixPath, PureWindowsPath
from typing import Literal
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class DatasetTask(StrEnum):
    ASV = "asv"
    PAD = "pad"
    ASV_AND_PAD = "asv_and_pad"


class DatasetAccessMethod(StrEnum):
    OFFICIAL_DOWNLOAD = "official_download"
    ACCOUNT_REQUIRED = "account_required"
    CLICK_THROUGH = "click_through"
    SIGNED_AGREEMENT = "signed_agreement"
    LOCAL_CONSENT = "local_consent"
    USER_SUPPLIED = "user_supplied"


class LicenseReviewStatus(StrEnum):
    NOT_REVIEWED = "not_reviewed"
    OWNER_REVIEWED = "owner_reviewed"
    QUALIFIED_REVIEWED = "qualified_reviewed"
    RESTRICTED = "restricted"


class DatasetUsePermission(StrEnum):
    UNKNOWN = "unknown"
    RESEARCH_ONLY = "research_only"
    ACADEMIC_NONCOMMERCIAL = "academic_noncommercial"
    COMMERCIAL_ALLOWED = "commercial_allowed"
    PERMISSION_REQUIRED = "permission_required"
    PROHIBITED = "prohibited"


class DatasetRedistributionPermission(StrEnum):
    NOT_ASSUMED = "not_assumed"
    PERMISSION_REQUIRED = "permission_required"
    PERMITTED = "permitted"
    PROHIBITED = "prohibited"


class DatasetLicenseRecord(BaseModel):
    """Explicitly record license review status without inferring permission."""

    model_config = ConfigDict(extra="forbid")

    license_name: str = Field(min_length=1, max_length=160)
    terms_url: str | None = Field(default=None, max_length=1000)
    review_status: LicenseReviewStatus = LicenseReviewStatus.NOT_REVIEWED
    use_permission: DatasetUsePermission = DatasetUsePermission.UNKNOWN
    redistribution: DatasetRedistributionPermission = DatasetRedistributionPermission.NOT_ASSUMED
    reviewer_name: str | None = Field(default=None, max_length=160)
    reviewer_qualifications: str | None = Field(default=None, max_length=1000)
    reviewed_on: date | None = None
    reviewed_artifact_revision: str | None = Field(default=None, max_length=200)
    notes: str | None = Field(default=None, max_length=2000)

    @field_validator("license_name")
    @classmethod
    def normalize_license_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("license_name must not be blank")
        return cleaned

    @field_validator("reviewer_name", "reviewer_qualifications", "reviewed_artifact_revision")
    @classmethod
    def normalize_review_identity(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("review identity fields must not be blank")
        return cleaned

    @field_validator("terms_url")
    @classmethod
    def validate_terms_url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        parsed = urlparse(value)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("terms_url must be an http or https URL")
        return value

    @model_validator(mode="after")
    def validate_review_evidence(self) -> DatasetLicenseRecord:
        if self.review_status is LicenseReviewStatus.QUALIFIED_REVIEWED:
            if self.license_name.lower() == "unspecified" or self.terms_url is None:
                raise ValueError("qualified review requires an identified license and terms URL")
            required = {
                "reviewer_name": self.reviewer_name,
                "reviewer_qualifications": self.reviewer_qualifications,
                "reviewed_on": self.reviewed_on,
                "reviewed_artifact_revision": self.reviewed_artifact_revision,
            }
            missing = [name for name, value in required.items() if value is None or value == ""]
            if missing:
                raise ValueError(
                    "qualified review requires reviewer identity, qualifications, "
                    "review date and exact artifact revision: " + ", ".join(missing)
                )
        if (
            self.redistribution is DatasetRedistributionPermission.PERMITTED
            and self.review_status is not LicenseReviewStatus.QUALIFIED_REVIEWED
        ):
            raise ValueError(
                "redistribution cannot be marked permitted without qualified review evidence"
            )
        if (
            self.use_permission is DatasetUsePermission.COMMERCIAL_ALLOWED
            and self.review_status is not LicenseReviewStatus.QUALIFIED_REVIEWED
        ):
            raise ValueError(
                "commercial use cannot be marked allowed without qualified review evidence"
            )
        return self


class DatasetSourceRecord(BaseModel):
    """Source and acquisition provenance for one exact dataset release."""

    model_config = ConfigDict(extra="forbid")

    source_url: str | None = Field(default=None, max_length=1000)
    access_method: DatasetAccessMethod
    accessed_on: date | None = None
    release_revision: str = Field(min_length=1, max_length=200)
    archive_sha256: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")

    @field_validator("source_url")
    @classmethod
    def validate_source_url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        parsed = urlparse(value)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("source_url must be an http or https URL")
        return value

    @field_validator("release_revision")
    @classmethod
    def normalize_release_revision(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("release_revision must not be blank")
        return cleaned

    @model_validator(mode="after")
    def require_source_for_remote_access(self) -> DatasetSourceRecord:
        local_methods = {
            DatasetAccessMethod.LOCAL_CONSENT,
            DatasetAccessMethod.USER_SUPPLIED,
        }
        if self.access_method not in local_methods:
            if self.source_url is None:
                raise ValueError("source_url is required for non-local dataset access methods")
            if self.accessed_on is None:
                raise ValueError("accessed_on is required for non-local dataset access methods")
        return self


class DatasetProtocolRecord(BaseModel):
    """An explicit protocol/split definition associated with the dataset release."""

    model_config = ConfigDict(extra="forbid")

    protocol_id: str = Field(min_length=1, max_length=120)
    protocol_version: str = Field(min_length=1, max_length=80)
    split_names: list[str] = Field(min_length=1, max_length=32)
    split_manifest_file: str | None = Field(default=None, min_length=1, max_length=500)
    split_manifest_sha256: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    official_protocol_url: str | None = Field(default=None, max_length=1000)
    notes: str | None = Field(default=None, max_length=2000)

    @field_validator("protocol_id", "protocol_version")
    @classmethod
    def normalize_protocol_fields(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("protocol identifiers and versions must not be blank")
        return cleaned

    @field_validator("split_names")
    @classmethod
    def validate_split_names(cls, values: list[str]) -> list[str]:
        normalized = [value.strip() for value in values]
        if any(not value for value in normalized):
            raise ValueError("split_names must not contain blank values")
        if len(set(normalized)) != len(normalized):
            raise ValueError("split_names must not contain duplicates")
        return normalized

    @field_validator("official_protocol_url")
    @classmethod
    def validate_protocol_url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        parsed = urlparse(value)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("official_protocol_url must be an http or https URL")
        return value

    @field_validator("split_manifest_file")
    @classmethod
    def require_relative_split_manifest_path(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.replace("\\", "/")
        if (
            not normalized.strip()
            or "\x00" in normalized
            or PurePosixPath(normalized).is_absolute()
            or PureWindowsPath(normalized).is_absolute()
            or PureWindowsPath(value).drive
            or ".." in PurePosixPath(normalized).parts
        ):
            raise ValueError("split_manifest_file must be a safe relative path")
        return normalized

    @model_validator(mode="after")
    def validate_split_manifest_pair(self) -> DatasetProtocolRecord:
        if (self.split_manifest_file is None) != (self.split_manifest_sha256 is None):
            raise ValueError("split manifest file and SHA-256 must be provided together")
        return self


class DatasetPrivacyRecord(BaseModel):
    """Privacy/consent metadata; this is a declaration, not proof of consent."""

    model_config = ConfigDict(extra="forbid")

    contains_raw_audio: bool
    contains_identifiable_voice: bool
    consent_status: str = Field(pattern=r"^(not_applicable|not_verified|required|documented)$")
    retention_policy: str = Field(min_length=1, max_length=1000)
    privacy_notes: str | None = Field(default=None, max_length=2000)

    @field_validator("retention_policy")
    @classmethod
    def normalize_retention_policy(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("retention_policy must not be blank")
        return cleaned

    @model_validator(mode="after")
    def validate_identifiable_voice_consent(self) -> DatasetPrivacyRecord:
        if self.contains_identifiable_voice and self.consent_status == "not_applicable":
            raise ValueError("identifiable voice data cannot use consent_status='not_applicable'")
        return self


class DatasetRegistryEntry(BaseModel):
    """Versioned registry entry for one dataset release and its protocols."""

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["0.1"] = "0.1"
    dataset_id: str = Field(pattern=r"^[a-z0-9][a-z0-9._-]{2,79}$")
    dataset_name: str = Field(min_length=1, max_length=160)
    dataset_version: str = Field(min_length=1, max_length=80)
    task: DatasetTask
    source: DatasetSourceRecord
    license: DatasetLicenseRecord
    protocols: list[DatasetProtocolRecord] = Field(min_length=1, max_length=64)
    privacy: DatasetPrivacyRecord
    citation: str | None = Field(default=None, max_length=2000)
    bibtex: str | None = Field(default=None, max_length=10000)
    registry_notes: str | None = Field(default=None, max_length=4000)

    @field_validator("dataset_name", "dataset_version")
    @classmethod
    def normalize_dataset_identity(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("dataset identity fields must not be blank")
        return cleaned

    @model_validator(mode="after")
    def require_unique_protocol_ids(self) -> DatasetRegistryEntry:
        protocol_ids = [protocol.protocol_id for protocol in self.protocols]
        if len(set(protocol_ids)) != len(protocol_ids):
            raise ValueError("protocol_ids must be unique within a dataset registry entry")
        return self
