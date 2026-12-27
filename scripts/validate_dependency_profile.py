from __future__ import annotations

import importlib
import importlib.metadata
import importlib.util
import sys

PROFILE_IMPORTS: dict[str, tuple[str, ...]] = {
    "core": (
        "voxrigor",
        "voxrigor.biometrics",
        "pydantic",
        "typer",
    ),
    "audio": (
        "voxrigor",
        "voxrigor.biometrics.audio",
        "numpy",
        "scipy",
        "soundfile",
    ),
    "speaker": (
        "voxrigor",
        "voxrigor.biometrics.ecapa",
        "torch",
        "torchaudio",
        "speechbrain.inference.classifiers",
        "huggingface_hub",
    ),
    "pad-onnx": (
        "voxrigor",
        "voxrigor.biometrics.aasist_onnx",
        "onnxruntime",
        "huggingface_hub",
    ),
    "dev": (
        "voxrigor",
        "pytest",
        "pytest_cov",
        "jsonschema",
        "ruff",
        "mypy",
    ),
}


def validate_profile(profile: str) -> None:
    if profile not in {*PROFILE_IMPORTS, "example-plugin"}:
        raise SystemExit(f"Unknown dependency profile: {profile}")

    for module_name in PROFILE_IMPORTS.get(profile, ("voxrigor",)):
        importlib.import_module(module_name)
        print(f"imported {module_name}")

    if profile == "core":
        for optional_module in ("torch", "torchaudio", "speechbrain", "onnxruntime"):
            if importlib.util.find_spec(optional_module) is not None:
                raise RuntimeError(
                    f"Core-only environment unexpectedly contains optional ML module: "
                    f"{optional_module}"
                )
        print("core-only profile excludes optional ML runtimes")

    if profile == "example-plugin":
        distribution = importlib.metadata.distribution("voxrigor-demo-voice-plugin")
        points = importlib.metadata.entry_points(group="voxrigor.plugins")
        observed = {point.name: point.value for point in points}
        expected = {
            "demo.voice": "demo_voice.plugin:create_plugin",
            "demo.artifacts": "demo_voice.plugin:create_artifact_plugin",
        }
        if any(observed.get(name) != value for name, value in expected.items()):
            raise RuntimeError(
                "Example plugin entry-point metadata mismatch: "
                f"expected {expected!r}, observed {observed!r}"
            )
        if "demo_voice" in sys.modules:
            raise RuntimeError(
                "Metadata-only plugin discovery unexpectedly imported demo_voice code"
            )
        print(
            f"validated {distribution.metadata['Name']} {distribution.version} "
            "without importing plugin code"
        )


def main() -> int:
    if len(sys.argv) != 2:
        raise SystemExit("Usage: validate_dependency_profile.py PROFILE")
    validate_profile(sys.argv[1])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
