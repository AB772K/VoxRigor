from __future__ import annotations

import json
import os
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from pydantic import ValidationError

from voxrigor.plugin_worker.isolation import IsolationPolicy
from voxrigor.plugin_worker.provenance import (
    WorkerExecutionProvenance,
    WorkerProvenanceError,
    load_worker_execution_provenance,
    seal_worker_execution_provenance,
    write_worker_execution_provenance,
)


def _record() -> WorkerExecutionProvenance:
    return WorkerExecutionProvenance(
        run_id=uuid4(),
        describe_request_id=uuid4(),
        execute_request_id=uuid4(),
        started_at=datetime.now(UTC),
        status="started",
        framework_version="0.2.0.dev0",
        host_python_version="3.12.0",
        host_platform="Linux test",
        backend_id="podman-rootless-oci",
        worker_image="sha256:" + "a" * 64,
        project_name="Provenance unit test",
        plugin_id="demo.voice",
        test_id="demo.voice.diagnostic",
        policy=IsolationPolicy(),
    )


def test_provenance_seal_and_load_round_trip(tmp_path: Path) -> None:
    path = tmp_path / "worker-provenance.json"
    started = seal_worker_execution_provenance(_record())

    write_worker_execution_provenance(path, started, create=True)
    loaded_started = load_worker_execution_provenance(path)

    assert loaded_started == started
    assert loaded_started.record_sha256 is not None
    if os.name == "posix":
        assert path.stat().st_mode & 0o777 == 0o600

    finished = seal_worker_execution_provenance(
        started.model_copy(
            update={
                "record_sha256": None,
                "finished_at": datetime.now(UTC) + timedelta(seconds=1),
                "status": "succeeded",
                "result_status": "no_issue_observed",
                "result_sha256": "b" * 64,
                "exit_code": 0,
            }
        )
    )
    write_worker_execution_provenance(path, finished, expected_current_sha256=started.record_sha256)

    loaded_finished = load_worker_execution_provenance(path)
    assert loaded_finished == finished
    assert loaded_finished.status == "succeeded"
    assert loaded_finished.result_status == "no_issue_observed"


def test_provenance_initial_create_is_exclusive(tmp_path: Path) -> None:
    path = tmp_path / "worker-provenance.json"
    record = seal_worker_execution_provenance(_record())
    write_worker_execution_provenance(path, record, create=True)

    with pytest.raises(FileExistsError):
        write_worker_execution_provenance(path, record, create=True)


def test_provenance_initial_create_publishes_only_complete_json(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    path = tmp_path / "worker-provenance.json"
    record = seal_worker_execution_provenance(_record())
    original_link = os.link
    link_started = threading.Event()
    allow_publish = threading.Event()
    errors: list[BaseException] = []

    def pause_before_publish(
        source: str | os.PathLike[str], destination: str | os.PathLike[str]
    ) -> None:
        temporary_record = load_worker_execution_provenance(Path(source))
        assert temporary_record == record
        link_started.set()
        if not allow_publish.wait(timeout=5):
            raise TimeoutError("test did not release atomic provenance publication")
        original_link(source, destination)

    monkeypatch.setattr(os, "link", pause_before_publish)

    def create_record() -> None:
        try:
            write_worker_execution_provenance(path, record, create=True)
        except BaseException as exc:
            errors.append(exc)

    writer = threading.Thread(target=create_record)
    writer.start()
    assert link_started.wait(timeout=5)
    assert not path.exists()
    allow_publish.set()
    writer.join(timeout=5)

    assert not writer.is_alive()
    assert errors == []
    assert load_worker_execution_provenance(path) == record
    assert list(tmp_path.glob(".worker-provenance.json.*.create.tmp")) == []


def test_provenance_read_rejects_tampered_payload(tmp_path: Path) -> None:
    path = tmp_path / "worker-provenance.json"
    record = seal_worker_execution_provenance(_record())
    write_worker_execution_provenance(path, record, create=True)

    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["project_name"] = "tampered"
    path.write_text(json.dumps(payload), encoding="utf-8")

    with pytest.raises(WorkerProvenanceError, match="Could not load or verify"):
        load_worker_execution_provenance(path)


def test_provenance_read_rejects_missing_digest(tmp_path: Path) -> None:
    path = tmp_path / "worker-provenance.json"
    payload = _record().model_dump(mode="json")
    payload["record_sha256"] = None
    path.write_text(json.dumps(payload), encoding="utf-8")

    with pytest.raises(WorkerProvenanceError, match="no integrity digest"):
        load_worker_execution_provenance(path)


def test_provenance_writer_requires_absolute_path(tmp_path: Path) -> None:
    record = seal_worker_execution_provenance(_record())

    with pytest.raises(ValueError, match="absolute path"):
        write_worker_execution_provenance(Path("relative/provenance.json"), record)


def test_provenance_reader_rejects_symlink(tmp_path: Path) -> None:
    target = tmp_path / "target.json"
    target.write_text("{}", encoding="utf-8")
    link = tmp_path / "provenance.json"
    try:
        link.symlink_to(target)
    except OSError:
        pytest.skip("Symlink creation is unavailable on this platform")

    with pytest.raises(WorkerProvenanceError, match="missing or unsafe"):
        load_worker_execution_provenance(link)


def test_successful_provenance_requires_result_digest_and_zero_exit() -> None:
    started = _record()
    invalid_success = started.model_copy(
        update={
            "finished_at": datetime.now(UTC) + timedelta(seconds=1),
            "status": "succeeded",
            "exit_code": 0,
        }
    )

    with pytest.raises(ValidationError, match="validated result"):
        seal_worker_execution_provenance(invalid_success)


def test_failure_provenance_requires_failure_stage_and_type() -> None:
    started = _record()
    invalid_failure = started.model_copy(
        update={
            "finished_at": datetime.now(UTC) + timedelta(seconds=1),
            "status": "failed",
        }
    )

    with pytest.raises(ValidationError, match="failure type and stage"):
        seal_worker_execution_provenance(invalid_failure)


def test_provenance_rejects_naive_timestamps() -> None:
    payload = _record().model_dump()
    payload["started_at"] = datetime.now()

    with pytest.raises(ValidationError, match="timezone-aware"):
        WorkerExecutionProvenance.model_validate(payload)


def test_provenance_update_requires_existing_reserved_file(tmp_path: Path) -> None:
    record = seal_worker_execution_provenance(_record())

    with pytest.raises(WorkerProvenanceError, match="missing or unsafe"):
        write_worker_execution_provenance(
            tmp_path / "missing.json",
            record,
            expected_current_sha256=record.record_sha256,
        )


def test_provenance_update_rejects_symlink_destination(tmp_path: Path) -> None:
    target = tmp_path / "target.json"
    target.write_text("{}", encoding="utf-8")
    link = tmp_path / "provenance.json"
    try:
        link.symlink_to(target)
    except OSError:
        pytest.skip("Symlink creation is unavailable on this platform")

    record = seal_worker_execution_provenance(_record())
    with pytest.raises(WorkerProvenanceError, match="missing or unsafe"):
        write_worker_execution_provenance(
            link, record, expected_current_sha256=record.record_sha256
        )


def test_provenance_atomic_update_cleans_temporary_file_on_replace_error(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    path = tmp_path / "worker-provenance.json"
    record = seal_worker_execution_provenance(_record())
    write_worker_execution_provenance(path, record, create=True)
    before = path.read_bytes()

    def fail_replace(*_args: object) -> None:
        raise OSError("simulated atomic replace failure")

    monkeypatch.setattr("voxrigor.plugin_worker.provenance.os.replace", fail_replace)
    updated = seal_worker_execution_provenance(
        record.model_copy(
            update={
                "record_sha256": None,
                "backend_runtime_version": "test-runtime",
            }
        )
    )

    with pytest.raises(WorkerProvenanceError, match="Could not persist worker provenance"):
        write_worker_execution_provenance(
            path, updated, expected_current_sha256=record.record_sha256
        )

    assert path.read_bytes() == before
    assert list(tmp_path.glob(".worker-provenance.json.*.tmp")) == []


def test_provenance_update_rejects_stale_expected_digest(tmp_path: Path) -> None:
    path = tmp_path / "worker-provenance.json"
    record = seal_worker_execution_provenance(_record())
    write_worker_execution_provenance(path, record, create=True)
    updated = seal_worker_execution_provenance(
        record.model_copy(
            update={
                "record_sha256": None,
                "backend_runtime_version": "new-runtime",
            }
        )
    )

    with pytest.raises(WorkerProvenanceError, match="changed since the previous host update"):
        write_worker_execution_provenance(
            path,
            updated,
            expected_current_sha256="0" * 64,
        )

    assert load_worker_execution_provenance(path) == record
