# Dependency and Build Inventory

**Reviewed:** 2026-12-27  
**Status:** Initial direct-dependency inventory; transitive review and license approval remain open.

This document records declared dependencies and the concrete package profiles that Phase 8 scans. It is not a lockfile. The project currently declares version ranges in `pyproject.toml`; pip may resolve different transitive versions over time and across Python/platform markers.

## Python package dependencies

| Profile | Direct requirements declared in `pyproject.toml` |
|---|---|
| Core | `pydantic>=2.7,<3`; `typer>=0.12,<1` |
| Audio | `numpy>=1.26,<2.4`; `scipy>=1.11,<2`; `soundfile>=0.12.1,<1` |
| Speaker | Audio requirements plus `torch>=2.7.1,<3`, `torchaudio>=2.7.1,<3`, `speechbrain>=1.1.2,<1.2`, `huggingface-hub>=0.24,<2` |
| PAD / ONNX | Audio requirements plus `onnxruntime>=1.20,<2`, `huggingface-hub>=0.24,<2` |
| Development | `pytest>=8,<10`, `pytest-cov>=5,<8`, `jsonschema>=4.22,<5`, `ruff>=0.6,<1`, `mypy>=1.10,<2`, audio dependencies, `setuptools>=77`, `wheel>=0.43` |

The example plugin declares `voxrigor==0.2.0.dev0` as its runtime dependency and `setuptools>=77` / `wheel>=0.43` as build requirements. Its plugin API remains experimental (0.1).

The isolated worker is built offline from a wheelhouse. Its Containerfile requires a caller-provided digest-qualified Python base image; the integration workflow resolves the `python:3.12-slim` tag to a registry digest before building. The runtime image contains the explicitly selected VoxRigor/plugin distributions and their wheelhouse dependencies. The base-image operating-system packages and resulting image still require a dedicated container SBOM and vulnerability review.

## Automated profile coverage

The `Python dependency audit and SBOM` workflow installs and scans these profiles independently on Python 3.11 / Ubuntu:

- core;
- audio;
- speaker (using the official CPU PyTorch wheel index for the initial pair);
- pad-onnx;
- dev;
- example-plugin.

For each profile it records a CycloneDX JSON SBOM, a machine-readable `pip-audit` report and the scanner outcome as a GitHub Actions artifact. The SBOM describes the resolved environment for that run; it should not be mistaken for a pinned release lockfile. The scanner tooling itself is pinned separately and is not included as a product dependency.

## Supply-chain gaps still open

- No committed lockfile currently freezes all direct and transitive dependencies for each supported release profile.
- The worker container image does not yet have a generated/reviewed OS-package SBOM or image-level vulnerability report.
- License identifiers and redistribution conditions for every transitive package have not yet been reviewed.
- Model/checkpoint, dataset, external service and container-base-image terms require separate review; Python package SBOMs do not satisfy those reviews.
- GitHub Actions workflow permissions and action references are being reviewed separately; full-SHA pinning in the current workflows is an integrity measure, not a substitute for auditing the action source or its inputs.

Do not publish a stable release or claim a completed supply-chain review until these gaps and the corresponding Phase 8 acceptance items are resolved or explicitly accepted with rationale.
