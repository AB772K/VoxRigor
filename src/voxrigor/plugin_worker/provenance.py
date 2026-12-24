"""Host-authored provenance records for isolated plugin-worker executions.

The record intentionally stores declared identifiers and content digests, not
host file paths, credentials, raw audio or worker stderr. Its SHA-256 digest
detects accidental modification; it is not a signature or trusted attestation.
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from voxrigor.plugin_worker.isolation import IsolationPolicy
from voxrigor.plugin_worker.protocol import StagedInputReference, WorkerArtifactReference

_SHA256_PATTERN = r"^[a-f0-9]{64}$"


class WorkerProvenanceError(RuntimeError):
    """Raised when a worker provenance record cannot be safely written or read."""


class WorkerExecutionProvenance(BaseModel):
    """Versioned, host-generated audit metadata for one isolated worker execution."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal["0.1"] = "0.1"
    run_id: UUID
    describe_request_id: UUID
    execute_request_id: UUID
    started_at: datetime
    finished_at: datetime | None = None
    status: Literal["started", "succeeded", "failed", "cancelled", "timed_out"]
    failure_stage: str | None = Field(default=None, max_length=64)
    failure_type: str | None = Field(default=None, max_length=120)

    framework_version: str = Field(min_length=1, max_length=64)
    host_python_version: str = Field(min_length=1, max_length=64)
    host_platform: str = Field(min_length=1, max_length=200)

    backend_id: str = Field(min_length=1, max_length=80)
    backend_runtime_version: str | None = Field(default=None, max_length=120)
    backend_verified: bool = False
    enforced_controls: tuple[str, ...] = Field(default=(), max_length=64)
    worker_image: str = Field(min_length=1, max_length=500)
    worker_container_id_sha256: str | None = Field(default=None, pattern=_SHA256_PATTERN)

    project_name: str = Field(min_length=1, max_length=200)
    plugin_id: str = Field(min_length=3, max_length=80)
    test_id: str = Field(min_length=3, max_length=80)
    plugin_name: str | None = Field(default=None, max_length=120)
    plugin_version: str | None = Field(default=None, max_length=64)
    plugin_publisher: str | None = Field(default=None, max_length=120)
    granted_permissions: tuple[str, ...] = Field(default=(), max_length=32)
    policy: IsolationPolicy
    staged_inputs: tuple[StagedInputReference, ...] = Field(default=(), max_length=128)

    worker_protocol_version: str | None = Field(default=None, max_length=32)
    worker_version: str | None = Field(default=None, max_length=64)
    plugin_api_version: str | None = Field(default=None, max_length=32)

    result_status: (
        Literal[
            "vulnerable",
            "no_issue_observed",
            "inconclusive",
            "unsupported",
            "execution_error",
        ]
        | None
    ) = None
    result_sha256: str | None = Field(default=None, pattern=_SHA256_PATTERN)
    declared_artifacts: tuple[WorkerArtifactReference, ...] = Field(default=(), max_length=32)
    published_artifacts: tuple[WorkerArtifactReference, ...] = Field(default=(), max_length=32)
    exit_code: int | None = Field(default=None, ge=0, le=255)

    record_sha256: str | None = Field(default=None, pattern=_SHA256_PATTERN)

    @model_validator(mode="after")
    def validate_lifecycle_and_digest(self) -> WorkerExecutionProvenance:
        for timestamp in (self.started_at, self.finished_at):
            if timestamp is not None and (
                timestamp.tzinfo is None or timestamp.utcoffset() is None
            ):
                raise ValueError("worker provenance timestamps must be timezone-aware")

        if self.finished_at is not None and self.finished_at < self.started_at:
            raise ValueError("finished_at must not precede started_at")

        if self.status == "started":
            if self.finished_at is not None or self.failure_type is not None:
                raise ValueError("started provenance must not contain completion fields")
        else:
            if self.finished_at is None:
                raise ValueError("completed provenance must include finished_at")

        if self.status == "succeeded":
            if (
                self.result_status is None
                or self.result_sha256 is None
                or self.exit_code != 0
                or self.failure_type is not None
                or self.failure_stage is not None
            ):
                raise ValueError("successful provenance requires a validated result and zero exit")
        elif self.status in {"failed", "cancelled", "timed_out"} and (
            self.failure_type is None or self.failure_stage is None
        ):
            raise ValueError("failed provenance requires a failure type and stage")

        if self.record_sha256 is not None:
            expected = _record_digest(self.model_dump(mode="json", exclude={"record_sha256"}))
            if self.record_sha256 != expected:
                raise ValueError("worker provenance record SHA-256 does not match its contents")
        return self


def _canonical_json_bytes(value: object) -> bytes:
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")


def _record_digest(payload: object) -> str:
    return hashlib.sha256(_canonical_json_bytes(payload)).hexdigest()


def seal_worker_execution_provenance(
    provenance: WorkerExecutionProvenance,
) -> WorkerExecutionProvenance:
    """Return a validated record whose digest covers every field except itself."""

    payload = provenance.model_dump(mode="json", exclude={"record_sha256"})
    return WorkerExecutionProvenance.model_validate(
        {**payload, "record_sha256": _record_digest(payload)}
    )


def write_worker_execution_provenance(
    path: Path,
    provenance: WorkerExecutionProvenance,
    *,
    create: bool = False,
    expected_current_sha256: str | None = None,
) -> None:
    """Persist a sealed record using exclusive creation or digest-checked atomic updates."""

    if not path.is_absolute():
        raise ValueError("provenance_path must be an absolute path")
    provenance = WorkerExecutionProvenance.model_validate(provenance.model_dump(mode="json"))
    if provenance.record_sha256 is None:
        raise ValueError("worker provenance must be sealed before writing")
    if create and expected_current_sha256 is not None:
        raise ValueError("initial provenance creation must not include an expected prior digest")
    if not create and expected_current_sha256 is None:
        raise ValueError("provenance updates require the previous record SHA-256")

    payload = (
        json.dumps(
            provenance.model_dump(mode="json"),
            sort_keys=True,
            indent=2,
            ensure_ascii=False,
            allow_nan=False,
        )
        + "\n"
    ).encode("utf-8")

    temporary_path: Path | None = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        if create:
            with tempfile.NamedTemporaryFile(
                mode="wb",
                dir=path.parent,
                prefix=f".{path.name}.",
                suffix=".create.tmp",
                delete=False,
            ) as handle:
                temporary_path = Path(handle.name)
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            # A hard link publishes the fully written inode atomically and
            # fails when the destination already exists. Readers can never
            # observe an empty or partially serialized reservation record.
            os.link(temporary_path, path)
            return

        current = load_worker_execution_provenance(path)
        if current.record_sha256 != expected_current_sha256:
            raise WorkerProvenanceError(
                "The reserved worker provenance record changed since the previous host update"
            )

        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            temporary_path = Path(handle.name)
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary_path, path)
        temporary_path = None
    except FileExistsError:
        raise
    except WorkerProvenanceError:
        raise
    except OSError as exc:
        raise WorkerProvenanceError(
            f"Could not persist worker provenance to {path} ({type(exc).__name__})"
        ) from exc
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)


def load_worker_execution_provenance(path: Path) -> WorkerExecutionProvenance:
    """Load and verify a persisted worker provenance record."""

    try:
        if path.is_symlink() or not path.is_file():
            raise WorkerProvenanceError("The worker provenance path is missing or unsafe")
        provenance = WorkerExecutionProvenance.model_validate_json(path.read_text(encoding="utf-8"))
        if provenance.record_sha256 is None:
            raise WorkerProvenanceError("The worker provenance record has no integrity digest")
        return provenance
    except WorkerProvenanceError:
        raise
    except (OSError, ValueError) as exc:
        raise WorkerProvenanceError(
            f"Could not load or verify worker provenance from {path} ({type(exc).__name__})"
        ) from exc
