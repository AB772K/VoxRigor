from __future__ import annotations

import sys
from contextlib import contextmanager
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import numpy as np
import pytest

from voxrigor.biometrics.aasist_onnx import AASISTLONNXAdapter
from voxrigor.biometrics.contracts import AudioSignal
from voxrigor.biometrics.ecapa import ECAPATDNNAdapter
from voxrigor.biometrics.errors import (
    InferenceError,
    ModelLoadError,
    OptionalDependencyError,
)


class OnnxSession:
    def __init__(
        self,
        *,
        inputs: list[Any] | None = None,
        outputs: list[Any] | None = None,
        run_result: list[np.ndarray] | None = None,
        run_error: Exception | None = None,
    ) -> None:
        self.inputs = (
            inputs
            if inputs is not None
            else [SimpleNamespace(name="wav", type="tensor(float)", shape=["batch", 64600])]
        )
        self.outputs = (
            outputs
            if outputs is not None
            else [SimpleNamespace(name="logits", type="tensor(float)", shape=["batch", 2])]
        )
        self.run_result = (
            run_result if run_result is not None else [np.asarray([[0.2, 1.5]], dtype=np.float32)]
        )
        self.run_error = run_error
        self.run_calls = 0

    def get_inputs(self) -> list[Any]:
        return self.inputs

    def get_outputs(self) -> list[Any]:
        return self.outputs

    def run(self, _names: list[str], _inputs: dict[str, np.ndarray]) -> list[np.ndarray]:
        self.run_calls += 1
        if self.run_error is not None:
            raise self.run_error
        return self.run_result


def install_onnx(monkeypatch: pytest.MonkeyPatch, session: OnnxSession) -> None:
    module = ModuleType("onnxruntime")
    module.InferenceSession = lambda *_args, **_kwargs: session  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "onnxruntime", module)


def model_file(tmp_path: Path) -> Path:
    path = tmp_path / "aasist-l.onnx"
    path.write_bytes(b"onnx-test-artifact")
    return path


def audio_signal() -> AudioSignal:
    return AudioSignal(
        samples=np.ones(64600, dtype=np.float32),
        sample_rate_hz=16000,
        source_sha256="a" * 64,
        source_format="wav",
    )


@pytest.mark.parametrize(
    ("device", "revision", "message"),
    [
        ("metal", "0f99f2d0ebe89ac095bcc5903c4dd8f72b367286", "device"),
        ("cpu", "0" * 39, "revision"),
        ("cpu", "G" * 40, "revision"),
    ],
)
def test_ecapa_constructor_rejects_unsupported_device_or_unpinned_revision(
    device: str, revision: str, message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        ECAPATDNNAdapter(device=device, revision=revision)


def test_ecapa_missing_optional_dependency_is_reported(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(sys.modules, "torch", None)
    with pytest.raises(OptionalDependencyError, match="speaker extra"):
        ECAPATDNNAdapter().load()


def test_ecapa_cuda_request_fails_when_cuda_is_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    torch = ModuleType("torch")
    torch.cuda = SimpleNamespace(is_available=lambda: False)  # type: ignore[attr-defined]
    classifiers = ModuleType("speechbrain.inference.classifiers")
    classifiers.EncoderClassifier = object  # type: ignore[attr-defined]
    hub = ModuleType("huggingface_hub")
    hub.snapshot_download = lambda **_kwargs: ""  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "torch", torch)
    monkeypatch.setitem(sys.modules, "speechbrain.inference.classifiers", classifiers)
    monkeypatch.setitem(sys.modules, "huggingface_hub", hub)

    with pytest.raises(ModelLoadError, match="CUDA was requested"):
        ECAPATDNNAdapter(device="cuda:0").load()


def test_ecapa_missing_snapshot_files_fail_closed_and_reset_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    snapshot = tmp_path / "empty-snapshot"
    snapshot.mkdir()
    torch = ModuleType("torch")
    torch.cuda = SimpleNamespace(is_available=lambda: False)  # type: ignore[attr-defined]
    classifiers = ModuleType("speechbrain.inference.classifiers")
    classifiers.EncoderClassifier = object  # type: ignore[attr-defined]
    hub = ModuleType("huggingface_hub")
    hub.snapshot_download = lambda **_kwargs: str(snapshot)  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "torch", torch)
    monkeypatch.setitem(sys.modules, "speechbrain.inference.classifiers", classifiers)
    monkeypatch.setitem(sys.modules, "huggingface_hub", hub)

    adapter = ECAPATDNNAdapter(cache_dir=tmp_path / "cache")
    with pytest.raises(ModelLoadError, match="missing required files"):
        adapter.load()

    assert adapter._encoder is None
    assert adapter._torch is None
    assert adapter._artifact_hashes == ()


def test_ecapa_speechbrain_failure_is_wrapped_and_state_is_reset(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    snapshot = tmp_path / "snapshot"
    snapshot.mkdir()
    for filename in (
        "hyperparams.yaml",
        "embedding_model.ckpt",
        "mean_var_norm_emb.ckpt",
        "classifier.ckpt",
        "label_encoder.txt",
    ):
        (snapshot / filename).write_bytes(filename.encode())
    torch = ModuleType("torch")
    torch.cuda = SimpleNamespace(is_available=lambda: False)  # type: ignore[attr-defined]
    classifiers = ModuleType("speechbrain.inference.classifiers")

    class BrokenEncoder:
        @staticmethod
        def from_hparams(**_kwargs: Any) -> object:
            raise RuntimeError("internal dependency detail")

    classifiers.EncoderClassifier = BrokenEncoder  # type: ignore[attr-defined]
    hub = ModuleType("huggingface_hub")
    hub.snapshot_download = lambda **_kwargs: str(snapshot)  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "torch", torch)
    monkeypatch.setitem(sys.modules, "speechbrain.inference.classifiers", classifiers)
    monkeypatch.setitem(sys.modules, "huggingface_hub", hub)

    adapter = ECAPATDNNAdapter()
    with pytest.raises(ModelLoadError, match="could not load the pinned ECAPA"):
        adapter.load()
    assert adapter._encoder is None
    assert adapter._torch is None
    assert adapter._artifact_hashes == ()


class Tensor:
    def __init__(self, values: Any) -> None:
        self.values = np.asarray(values, dtype=np.float32)

    def unsqueeze(self, axis: int) -> Tensor:
        return Tensor(np.expand_dims(self.values, axis))

    def to(self, _device: str) -> Tensor:
        return self

    def detach(self) -> Tensor:
        return self

    def cpu(self) -> Tensor:
        return self

    def numpy(self) -> np.ndarray:
        return self.values


class Torch:
    @staticmethod
    def from_numpy(values: np.ndarray) -> Tensor:
        return Tensor(values)

    @staticmethod
    @contextmanager
    def inference_mode():
        yield


class Encoder:
    def __init__(self, output: Any = (1.0, 2.0), *, error: Exception | None = None):
        self.output = output
        self.error = error

    def encode_batch(self, _waveform: Tensor) -> Tensor:
        if self.error is not None:
            raise self.error
        return Tensor(self.output)


def test_ecapa_embed_requires_loaded_model() -> None:
    with pytest.raises(ModelLoadError, match="not loaded"):
        ECAPATDNNAdapter()._embed(audio_signal())


@pytest.mark.parametrize(
    "output",
    [
        (float("nan"), 1.0),
        (float("inf"), 1.0),
        (),
        (0.0, 0.0),
    ],
)
def test_ecapa_embed_rejects_empty_non_finite_and_zero_norm_embeddings(output: Any) -> None:
    adapter = ECAPATDNNAdapter(encoder=Encoder(output), torch_module=Torch())
    with pytest.raises(InferenceError):
        adapter._embed(audio_signal())


def test_ecapa_embed_wraps_encoder_runtime_errors() -> None:
    adapter = ECAPATDNNAdapter(
        encoder=Encoder(error=RuntimeError("private model output")),
        torch_module=Torch(),
    )
    with pytest.raises(InferenceError, match="embedding extraction failed"):
        adapter._embed(audio_signal())


def test_ecapa_cosine_similarity_rejects_non_finite_values() -> None:
    with pytest.raises(InferenceError, match="non-finite"):
        ECAPATDNNAdapter.cosine_similarity([1.0, float("nan")], [1.0, 0.0])


def test_aasist_download_reports_missing_optional_dependency(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(sys.modules, "huggingface_hub", None)
    with pytest.raises(OptionalDependencyError, match="huggingface-hub"):
        AASISTLONNXAdapter.fetch_pretrained_model()


def test_aasist_download_wraps_upstream_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    hub = ModuleType("huggingface_hub")

    def fail_download(**_kwargs: Any) -> str:
        raise RuntimeError("upstream response details")

    hub.hf_hub_download = fail_download  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "huggingface_hub", hub)

    with pytest.raises(ModelLoadError, match="Could not download"):
        AASISTLONNXAdapter.fetch_pretrained_model()


def test_aasist_model_hash_wraps_file_errors(tmp_path: Path) -> None:
    with pytest.raises(ModelLoadError, match="Could not read"):
        AASISTLONNXAdapter.sha256_model(tmp_path / "missing.onnx")


def test_aasist_load_reports_missing_onnx_runtime(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(sys.modules, "onnxruntime", None)
    with pytest.raises(OptionalDependencyError, match="ONNX Runtime"):
        AASISTLONNXAdapter(model_file(tmp_path)).load()


@pytest.mark.parametrize(
    ("inputs", "outputs", "message"),
    [
        ([], [SimpleNamespace(name="out", type="tensor(float)", shape=[1, 2])], "one input"),
        (
            [SimpleNamespace(name="wav", type="tensor(double)", shape=[1, 64600])],
            [SimpleNamespace(name="out", type="tensor(float)", shape=[1, 2])],
            "float32",
        ),
        (
            [SimpleNamespace(name="wav", type="tensor(float)", shape=[1, 100])],
            [SimpleNamespace(name="out", type="tensor(float)", shape=[1, 2])],
            "shape",
        ),
        ([SimpleNamespace(name="wav", type="tensor(float)", shape=[1, 64600])], [], "one input"),
        (
            [SimpleNamespace(name="wav", type="tensor(float)", shape=[1, 64600])],
            [SimpleNamespace(name="out", type="tensor(float)", shape=[1, 1])],
            "exactly one",
        ),
        (
            [SimpleNamespace(name="wav", type="tensor(float)", shape=[1, 64600])],
            [
                SimpleNamespace(name="one", type="tensor(float)", shape=[1, 2]),
                SimpleNamespace(name="two", type="tensor(float)", shape=[1, 2]),
            ],
            "exactly one",
        ),
    ],
)
def test_aasist_load_rejects_invalid_graph_metadata(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    inputs: list[Any],
    outputs: list[Any],
    message: str,
) -> None:
    install_onnx(monkeypatch, OnnxSession(inputs=inputs, outputs=outputs))
    with pytest.raises(ModelLoadError, match=message):
        AASISTLONNXAdapter(model_file(tmp_path)).load()


def test_aasist_load_wraps_unexpected_onnx_runtime_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    module = ModuleType("onnxruntime")

    def fail_session(*_args: Any, **_kwargs: Any) -> None:
        raise RuntimeError("internal runtime detail")

    module.InferenceSession = fail_session  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "onnxruntime", module)
    with pytest.raises(ModelLoadError, match="could not load or inspect"):
        AASISTLONNXAdapter(model_file(tmp_path)).load()


@pytest.mark.parametrize(
    ("result", "error", "message"),
    [
        (None, RuntimeError("private runtime detail"), "inference failed"),
        ([np.zeros((1, 2)), np.zeros((1, 2))], None, "unexpected number"),
        ([np.zeros((2, 2))], None, "invalid logits"),
        ([np.asarray([[np.nan, 0.1]])], None, "invalid logits"),
    ],
)
def test_aasist_score_rejects_runtime_and_output_failures(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    result: list[np.ndarray] | None,
    error: Exception | None,
    message: str,
) -> None:
    session = OnnxSession(run_result=result or [], run_error=error)
    install_onnx(monkeypatch, session)
    adapter = AASISTLONNXAdapter(model_file(tmp_path))

    with pytest.raises(InferenceError, match=message):
        adapter.score(audio_signal())

    assert session.run_calls == 1


def test_aasist_load_is_idempotent_and_unload_clears_session(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = OnnxSession()
    install_onnx(monkeypatch, session)
    adapter = AASISTLONNXAdapter(model_file(tmp_path))

    adapter.load()
    adapter.load()
    assert adapter._session is session
    adapter.unload()
    assert adapter._session is None
    assert adapter._input_name is None
    assert adapter._output_name is None
