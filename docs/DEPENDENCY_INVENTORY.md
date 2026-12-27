# Dependency and Build Inventory

**Reviewed:** 2026-12-27  
**Status:** Python dependency evidence recorded; worker-image remediation and complete transitive/license review remain open.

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

## Worker image and runtime boundary

The experimental isolated worker is built offline from a wheelhouse. The Linux integration workflow pulls `python:3.13-alpine3.25`, records its registry digest, and passes the digest-qualified image to the two-stage Containerfile. On the first image-SBOM run, the recorded base was:

- Base image: `docker.io/library/python@sha256:2dafa4c95926379dcc636436837cce19e084c7c42cf65f141e011529febca06e`
- Python runtime: `3.13.18`
- First scanned worker image: `sha256:43db1403cc4c0a3b7e99a090fadb16357429738d3e3a550f87f96de4dd57089e`
- Evidence: [Podman/SBOM run #52111256175](https://github.com/AB772K/VoxRigor/actions/runs/52111256175), artifact `voxrigor-worker-image-supply-chain-71aab0f33397d6c1c9536c33d8392b342ea1eb8a`.

The first generated CycloneDX, SPDX and Syft reports inventoried Alpine packages and Python distributions. Grype identified high-severity SQLite findings in `sqlite-libs 3.54.1-r1`. The image gate failed as intended and the live worker boundary tests were skipped. Inspection showed the Containerfile's original attempt to remove the Python SQLite extension did not correctly remove the official image's `.python-rundeps` virtual package. The Containerfile now removes that virtual package after deleting the unused `_sqlite3` extension and asserts that both `sqlite-libs` and the extension are absent. A fresh build, SBOM and Grype report are required before this remediation can be accepted.

The worker image uses a non-root UID and is built from an explicit local wheelhouse. It is not described as a production multi-tenant sandbox. OS packages, native libraries and Python distributions in the actual image must be reviewed from the produced SBOM, not inferred from the Dockerfile.

## Automated Python profile coverage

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

The two project-owned distributions remain present in the SBOMs. They are excluded only from the third-party advisory request because VoxRigor is not published on PyPI as a public release package. The audit is strict: any advisory result or scanner resolution failure fails the job. The audit scanner is pinned separately and is not a VoxRigor runtime dependency.

The OSV service provides a different advisory query path from PyPI's JSON vulnerability data. For exact versions with local build labels (for example, official PyTorch CPU wheels), the workflow retains the installed version string and sends it to OSV unchanged. An empty report means no matching advisory was returned for the exact package/version query; it does not mean the dependency is free of defects or that every OS-level vulnerability was covered.

## Latest Python-profile evidence

The post-remediation scan [#52107705709](https://github.com/AB772K/VoxRigor/actions/runs/52107705709) completed successfully for all six profiles. The current PR run [#52111256154](https://github.com/AB772K/VoxRigor/actions/runs/52111256154) also completed all six profiles successfully and uploaded profile-specific evidence. The retained profile reports resolve `setuptools 84.2.1`; the prior six-profile post-remediation scan returned no OSV advisory for its exact third-party versions. The `pip-licenses` reports contained no blank or `UNKNOWN` license field among the pip-managed distributions. This is package metadata evidence, not a legal opinion or guarantee that all transitive notices and redistribution conditions are satisfied.

The optional speaker profile resolved the official CPU wheels `torch 2.16.0+cpu` and `torchaudio 2.11.1+cpu`. The installed build set is separately captured in the profile artifact. Do not treat the profile's CI install success as an accuracy, GPU support or cross-platform availability claim.

## Supply-chain gaps still open

- No committed lockfile currently freezes all direct and transitive dependencies for each supported release profile.
- The worker-image SBOM and vulnerability review are not complete; the first scan failed on high-severity SQLite findings and a corrected-image scan is pending.
- The Python interpreter findings from the worker-image Grype report require applicability review against upstream CPython advisory records and the actual worker attack surface.
- License identifiers and redistribution conditions for every transitive package have not yet been legally reviewed.
- Model/checkpoint, dataset, external service and container-base-image terms require separate review; Python package SBOMs do not satisfy those reviews.
- GitHub Actions workflow permissions and action references have been reviewed for the current workflows; full-SHA pinning is an integrity measure, not a substitute for auditing action source and inputs.

Do not publish a stable release or claim a completed supply-chain review until these gaps and the corresponding Phase 8 acceptance items are resolved or explicitly accepted with rationale.

## Historical setuptools remediation

Initial report review found `setuptools 79.0.1` in all six profiles. The OSV reports include CVE-2026-59890 (fixed in 83.0.0) and GHSA-xmj3-9gf7-h52w (fixed in 84.1.0). The first advisory is emitted more than once in the raw report under different aliases; it is one underlying CVE, not multiple distinct CVEs. The required floor was raised to `setuptools>=84.1.0`. The fresh scan resolved 84.2.1 and the OSV query returned no advisory for the exact versions scanned. See [the upstream CVE record](https://access.redhat.com/security/cve/cve-2026-59890), [setuptools advisory fixes](https://github.com/pypa/setuptools/releases/tag/v84.1.0) and [the PyPI release record](https://pypi.org/project/setuptools/84.2.1/).
