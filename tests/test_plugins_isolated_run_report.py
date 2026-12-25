from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

from voxrigor.models import ProjectManifest, ResultStatus, TestDescriptor
from voxrigor.plugin_worker.podman import WorkerExecutionError
from voxrigor.plugin_worker.protocol import WorkerExecuteResponse, WorkerSampleAccounting
from voxrigor.plugins_cli import (
    _build_isolated_batch_run_report,
    _build_isolated_run_report,
    _IsolatedBatchRecord,
    _worker_result_sha256,
)


def _worker_result(test_id: str = "demo.voice.diagnostic") -> WorkerExecuteResponse:
    return WorkerExecuteResponse(
        request_id=str(uuid4()),
        plugin_id="demo.voice",
        test_id=test_id,
        status=ResultStatus.INCONCLUSIVE,
        measurements={"evaluated": 2, "score": 0.25},
        sample_accounting=WorkerSampleAccounting(input=3, evaluated=2, excluded=1),
        limitations=("Synthetic fixture only.",),
    )


def test_isolated_report_reuses_worker_run_id_and_maps_validated_result() -> None:
    manifest = ProjectManifest(name="Report conversion test")
    descriptor = TestDescriptor(
        test_id="demo.voice.diagnostic",
        version="0.1.0",
        name="Demo diagnostic",
        category="plugin_example",
        description="A test descriptor supplied by the validated worker description.",
    )
    description = SimpleNamespace(tests=(descriptor,))
    now = datetime.now(UTC)
    result = _worker_result()
    worker_record = SimpleNamespace(
        run_id=uuid4(),
        started_at=now,
        finished_at=now,
        status="succeeded",
        plugin_id="demo.voice",
        test_id="demo.voice.diagnostic",
        result_status=ResultStatus.INCONCLUSIVE.value,
        result_sha256=_worker_result_sha256(result),
        record_sha256="c" * 64,
        backend_id="podman-rootless-oci",
        backend_verified=True,
        enforced_controls=("cpu_limit", "memory_limit", "no_network"),
    )

    report = _build_isolated_run_report(
        manifest,
        description,
        result,
        (),
        worker_record,
        # The evidence record stores only the filename, not the absolute host path.
        provenance_path=Path("/private/audit/worker.json"),
    )

    assert report.run_id == worker_record.run_id
    assert report.started_at == worker_record.started_at
    assert report.finished_at == worker_record.finished_at
    assert report.project_id == manifest.project_id
    assert report.summary.total == 1
    assert report.summary.inconclusive == 1
    assert report.results[0].run_id == worker_record.run_id
    assert report.results[0].test == descriptor
    assert report.results[0].measurements == {"evaluated": 2, "score": 0.25}
    assert report.results[0].sample_accounting.model_dump() == {
        "input": 3,
        "evaluated": 2,
        "excluded": 1,
    }
    assert report.results[0].evidence[0] == {
        "type": "worker_execution_provenance",
        "file_name": "worker.json",
        "record_sha256": "c" * 64,
        "result_sha256": worker_record.result_sha256,
        "backend_id": "podman-rootless-oci",
        "backend_verified": True,
        "enforced_controls": ["cpu_limit", "memory_limit", "no_network"],
    }


@pytest.mark.parametrize(
    ("provenance_updates", "result_test_id", "error"),
    [
        ({"status": "failed"}, "demo.voice.diagnostic", "completed successful worker provenance"),
        ({}, "demo.voice.other", "did not match its host-generated provenance"),
        ({"result_sha256": "e" * 64}, "demo.voice.diagnostic", "digest did not match"),
    ],
)
def test_isolated_report_rejects_unmatched_or_incomplete_provenance(
    provenance_updates: dict[str, object],
    result_test_id: str,
    error: str,
) -> None:
    manifest = ProjectManifest(name="Report validation test")
    descriptor = TestDescriptor(
        test_id="demo.voice.diagnostic",
        version="0.1.0",
        name="Demo diagnostic",
        category="plugin_example",
        description="Validated by worker.",
    )
    description = SimpleNamespace(tests=(descriptor,))
    now = datetime.now(UTC)
    result = _worker_result(result_test_id)
    record = {
        "run_id": uuid4(),
        "started_at": now,
        "finished_at": now,
        "status": "succeeded",
        "plugin_id": "demo.voice",
        "test_id": "demo.voice.diagnostic",
        "result_status": ResultStatus.INCONCLUSIVE.value,
        "result_sha256": _worker_result_sha256(result),
        "record_sha256": "c" * 64,
        "backend_id": "podman-rootless-oci",
        "backend_verified": True,
        "enforced_controls": (),
    }
    record.update(provenance_updates)

    with pytest.raises(WorkerExecutionError, match=error):
        _build_isolated_run_report(
            manifest,
            description,
            result,
            (),
            SimpleNamespace(**record),
            Path("/tmp/worker.json"),
        )


def test_isolated_batch_report_uses_parent_run_id_and_links_each_worker_record() -> None:
    manifest = ProjectManifest(name="Isolated batch report test")
    started = datetime.now(UTC)
    successful_records: list[_IsolatedBatchRecord] = []
    worker_run_ids = []

    for index, test_id in enumerate(
        ("demo.voice.first-check", "demo.voice.second-check"),
        start=1,
    ):
        result = _worker_result(test_id)
        worker_run_id = uuid4()
        worker_run_ids.append(worker_run_id)
        descriptor = TestDescriptor(
            test_id=test_id,
            version="0.1.0",
            name=f"Demo test {index}",
            category="plugin_example",
            description="A validated worker descriptor.",
        )
        worker_provenance = SimpleNamespace(
            run_id=worker_run_id,
            started_at=started,
            finished_at=started + timedelta(seconds=index),
            status="succeeded",
            plugin_id="demo.voice",
            test_id=test_id,
            result_status=result.status.value,
            result_sha256=_worker_result_sha256(result),
            record_sha256=f"{index:x}" * 64,
            backend_id="podman-rootless-oci",
            backend_verified=True,
            enforced_controls=("cpu_limit", "memory_limit", "no_network"),
        )
        successful_records.append(
            _IsolatedBatchRecord(
                test_id=test_id,
                provenance_path=Path(f"/audit/worker-{index}.json"),
                provenance=worker_provenance,
                description=SimpleNamespace(tests=(descriptor,)),
                result=result,
                artifacts=(),
            )
        )

    failed_run_id = uuid4()
    failed_provenance = SimpleNamespace(
        run_id=failed_run_id,
        started_at=started,
        finished_at=started + timedelta(seconds=3),
        status="timed_out",
        failure_type="TimeoutError",
        failure_stage="plugin_execution",
        plugin_id="demo.voice",
        test_id="demo.voice.timeout-check",
        record_sha256="e" * 64,
        backend_id="podman-rootless-oci",
        backend_verified=True,
        enforced_controls=("cpu_limit", "memory_limit", "no_network"),
    )
    records = [
        *successful_records,
        _IsolatedBatchRecord(
            test_id="demo.voice.timeout-check",
            provenance_path=Path("/audit/worker-timeout.json"),
            provenance=failed_provenance,
        ),
    ]

    report = _build_isolated_batch_run_report(manifest, records)

    assert report.run_id not in {*worker_run_ids, failed_run_id}
    assert report.summary.total == 3
    assert report.summary.inconclusive == 2
    assert report.summary.execution_error == 1
    assert [item.run_id for item in report.results] == [report.run_id] * 3
    assert [item.evidence[0]["worker_run_id"] for item in report.results] == [
        str(item) for item in [*worker_run_ids, failed_run_id]
    ]
    assert report.results[0].test.test_id == "demo.voice.first-check"
    assert report.results[1].test.test_id == "demo.voice.second-check"
    assert report.results[2].status is ResultStatus.EXECUTION_ERROR
    assert report.results[2].test.category == "worker_failure"
    assert report.results[2].error is not None
    assert report.results[2].error.error_type == "TimeoutError"
    assert report.started_at == started
    assert report.finished_at == failed_provenance.finished_at


def test_isolated_batch_report_rejects_missing_or_nonterminal_provenance() -> None:
    manifest = ProjectManifest(name="Invalid batch report")
    started = datetime.now(UTC)
    record = _IsolatedBatchRecord(
        test_id="demo.voice.unfinished",
        provenance_path=Path("/audit/unfinished.json"),
        provenance=SimpleNamespace(
            run_id=uuid4(),
            started_at=started,
            finished_at=None,
            status="started",
            failure_type=None,
            failure_stage=None,
            plugin_id="demo.voice",
            test_id="demo.voice.unfinished",
        ),
    )

    with pytest.raises(WorkerExecutionError, match="terminal, integrity-checked"):
        _build_isolated_batch_run_report(manifest, [record, record])
