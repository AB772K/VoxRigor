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
| Development | `pytest>=8,<10`, `pytest-cov>=5,<8`, `jsonschema>=4.22,<5`, `ruff>=0.6,<1`, `mypy>=1.10,<2`, audio dependencies, `setuptools>=84.1.0`, `wheel>=0.43` |

The example plugin declares `voxrigor==0.2.0.dev0` as its runtime dependency and `setuptools>=84.1.0` / `wheel>=0.43` as build requirements. Its plugin API remains experimental (0.1).

The isolated worker is built offline from a wheelhouse. Its Containerfile requires a caller-provided digest-qualified Python base image; the integration workflow resolves the `python:3.12-slim` tag to a registry digest before building. The runtime image contains the explicitly selected VoxRigor/plugin distributions and their wheelhouse dependencies. The base-image operating-system packages and resulting image still require a dedicated container SBOM and vulnerability review.

## Automated profile coverage

The `Python dependency audit and SBOM` workflow installs six profiles independently on Ubuntu / Python 3.11. Each audit environment explicitly upgrades the venv bootstrap copy of setuptools to the project build minimum so all six environments scan the same patched tool floor: `core`, `audio`, `speaker`, `pad-onnx`, `dev` and `example-plugin`.

For each profile it:
1. builds and installs the VoxRigor project as a regular wheel (not editable);
2. creates a CycloneDX 1.7 JSON SBOM for the actual installed environment;
3. runs `pip check` to validate installed package metadata consistency;
4. exports package-license metadata with `pip-licenses`;
5. exports the resolved exact versions of installed packages;
6. excludes only the local, unpublished VoxRigor and example-plugin distributions from the third-party advisory query;
7. audits all remaining exact third-party requirements using the OSV vulnerability service without re-resolving or changing the installed environment; and
8. uploads the SBOM, license inventory, full resolution, filtered audit input and machine-readable audit result as a CI artifact.

The two project-owned distributions remain present in the SBOM. They are excluded only from the third-party advisory request because VoxRigor is not published on PyPI as a public release package. The audit is strict: any advisory result or scanner resolution failure fails the job. The audit scanner is pinned separately and is not a VoxRigor runtime dependency.

The OSV service provides a different advisory query path from PyPI's JSON vulnerability data. For exact versions with local build labels (for example, official PyTorch CPU wheels), the workflow retains the installed version string and sends it to OSV unchanged. An empty report means no matching advisory was returned for the exact package/version query; it does not mean the dependency is free of defects or that every OS-level vulnerability was covered.

## Latest Python-profile evidence

The post-remediation scan [#52107705709](https://github.com/AB772K/VoxRigor/actions/runs/52107705709) completed successfully for all six profiles. The retained artifacts include one CycloneDX 1.7 SBOM, exact resolved package list, pip-audit JSON and pip-licenses JSON report per profile. Each profile resolved `setuptools 84.2.1`; no OSV advisory was returned for the exact third-party versions in the six scanned environments. The per-profile pip-licenses reports contain no blank or `UNKNOWN` license field among the pip-managed distributions. This is package metadata evidence, not a legal opinion or guarantee that all transitive notices and redistribution conditions are satisfied.

The optional speaker profile resolved the official CPU wheels `torch 2.16.0+cpu` and `torchaudio 2.11.1+cpu`. The installed build set is separately captured in the profile artifact. Do not treat the profile's CI install success as an accuracy, GPU support or cross-platform availability claim.

## Supply-chain gaps still open

- No committed lockfile currently freezes all direct and transitive dependencies for each supported release profile.
- The worker container image does not yet have a generated/reviewed OS-package SBOM or image-level vulnerability report.
- License identifiers and redistribution conditions for every transitive package have not yet been reviewed.
- Model/checkpoint, dataset, external service and container-base-image terms require separate review; Python package SBOMs do not satisfy those reviews.
- GitHub Actions workflow permissions and action references are being reviewed separately; full-SHA pinning in the current workflows is an integrity measure, not a substitute for auditing the action source or its inputs.

Do not publish a stable release or claim a completed supply-chain review until these gaps and the corresponding Phase 8 acceptance items are resolved or explicitly accepted with rationale.
\n\nInitial report review found `setuptools 79.0.1` in all six profiles. The OSV reports include CVE-2026-59890 (fixed in 83.0.0) and GHSA-xmj3-9gf7-h52w (fixed in 84.1.0). The first advisory is emitted more than once in the raw report under different aliases; it is one underlying CVE, not multiple distinct CVEs. The required floor has therefore been raised to `setuptools>=84.1.0`. A fresh scan after this change must verify the resolved version and confirm that neither advisory is returned before the vulnerability gate is considered clear. See [the upstream CVE record](https://access.redhat.com/security/cve/cve-2026-59890), [setuptools advisory fixes](https://github.com/pypa/setuptools/releases/tag/v84.1.0) and [the current PyPI release record](https://pypi.org/project/setuptools/84.2.1/).