from __future__ import annotations

import threading
import time
from io import BytesIO
from types import SimpleNamespace

from voxrigor.models import TestDescriptor
from voxrigor.plugin_worker import worker_main
from voxrigor.plugin_worker.protocol import (
    WORKER_PROTOCOL_VERSION,
    WorkerCancelled,
    WorkerCancelRequest,
    WorkerDescribeRequest,
    WorkerExecuteRequest,
    WorkerHello,
    WorkerResourceLimits,
    WorkerShutdownRequest,
    WorkerShutdownResponse,
    encode_worker_frame,
    read_worker_message,
)
from voxrigor.plugins import PLUGIN_API_VERSION, PluginMetadata
from voxrigor.testing import TestContext, TestOutcome, TestRegistry

REQUEST_ID = "123e4567-e89b-42d3-a456-426614174000"
EXECUTE_ID = "223e4567-e89b-42d3-a456-426614174001"


class _CancellableExamplePlugin:
    descriptor = TestDescriptor(
        test_id="demo.voice.cancellable",
        version="0.1.0",
        name="Cancellable example",
        category="worker_test",
        description="Waits for and cooperatively honours a host cancellation request.",
    )

    def __init__(self, started: threading.Event) -> None:
        self.started = started

    def execute(self, context: TestContext) -> TestOutcome:
        self.started.set()
        while True:
            cancellation = context.cancellation
            cancellation.raise_if_cancelled()
            time.sleep(0.005)


class _SequencedInput:
    def __init__(self, frames: list[bytes], started: threading.Event) -> None:
        self.frames = frames
        self.started = started
        self.index = 0

    def readline(self, _size: int = -1) -> bytes:
        if self.index == 2 and not self.started.wait(2):
            raise AssertionError("Plugin execution did not start before cancellation frame")
        if self.index >= len(self.frames):
            return b""
        frame = self.frames[self.index]
        self.index += 1
        return frame


def test_worker_accepts_host_cancellation_during_plugin_execution(monkeypatch) -> None:
    started = threading.Event()
    plugin = _CancellableExamplePlugin(started)
    registry = TestRegistry()
    registry.register(plugin)
    metadata = PluginMetadata(
        plugin_id="demo.voice",
        name="Demo voice plugin",
        version="0.1.0",
        api_version=PLUGIN_API_VERSION,
        publisher="VoxRigor tests",
        description="Cancellation fixture.",
        required_permissions=[],
    )
    limits = WorkerResourceLimits(
        wall_time_seconds=30,
        cpu_time_seconds=30,
        memory_bytes=268_435_456,
        process_count=4,
        open_file_count=64,
        output_bytes=1_048_576,
    )
    frames = [
        encode_worker_frame(
            WorkerDescribeRequest(
                request_id=REQUEST_ID,
                plugin_id="demo.voice",
                limits=limits,
            )
        ),
        encode_worker_frame(
            WorkerExecuteRequest(
                request_id=EXECUTE_ID,
                plugin_id="demo.voice",
                test_id="demo.voice.cancellable",
                project_name="Cancellation test",
                limits=limits,
            )
        ),
        encode_worker_frame(WorkerCancelRequest(request_id=EXECUTE_ID)),
    ]
    input_stream = _SequencedInput(frames, started)
    output_stream = BytesIO()
    monkeypatch.setattr(worker_main.sys, "stdin", SimpleNamespace(buffer=input_stream))
    monkeypatch.setattr(worker_main.sys, "stdout", SimpleNamespace(buffer=output_stream))
    monkeypatch.setattr(worker_main, "_apply_process_limits", lambda *_args: None)
    monkeypatch.setattr(worker_main, "_load_plugin", lambda *_args: (metadata, registry))

    assert worker_main.serve() == 0

    output_stream.seek(0)
    messages = []
    while (message := read_worker_message(output_stream)) is not None:
        messages.append(message)

    assert isinstance(messages[0], WorkerHello)
    assert messages[0].protocol_version == WORKER_PROTOCOL_VERSION
    assert messages[1].request_id == REQUEST_ID
    assert isinstance(messages[2], WorkerCancelled)
    assert messages[2].request_id == EXECUTE_ID



def test_worker_stops_protocol_reader_before_acknowledging_shutdown(monkeypatch) -> None:
    shutdown_frame = encode_worker_frame(WorkerShutdownRequest())

    class ShutdownOnlyInput:
        def __init__(self) -> None:
            self.calls = 0

        def readline(self, _size: int = -1) -> bytes:
            self.calls += 1
            if self.calls == 1:
                return shutdown_frame
            raise AssertionError("Worker reader attempted to read after shutdown")

    input_stream = ShutdownOnlyInput()
    output_stream = BytesIO()
    monkeypatch.setattr(worker_main.sys, "stdin", SimpleNamespace(buffer=input_stream))
    monkeypatch.setattr(worker_main.sys, "stdout", SimpleNamespace(buffer=output_stream))

    assert worker_main.serve() == 0
    assert input_stream.calls == 1

    output_stream.seek(0)
    messages = []
    while (message := read_worker_message(output_stream)) is not None:
        messages.append(message)

    assert isinstance(messages[0], WorkerHello)
    assert isinstance(messages[1], WorkerShutdownResponse)
