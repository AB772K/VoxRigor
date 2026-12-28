# Dependency and Build Inventory

**Reviewed:** 2026-12-27  
**Status:** Six Python profiles scanned; worker-image inventory and Grype triage recorded. Six canonical Ubuntu/Python 3.11 reference version locks are committed and verified in [run #52287713529](https://github.com/AB772K/VoxRigor/actions/runs/52287713529). The [Third-Party License and Redistribution Review Register](THIRD_PARTY_LICENSE_INVENTORY.md) consolidates 71 unique Python distributions from 176 profile entries. Full human license clearance remains open.

This document records declared dependencies and the concrete package profiles used for Phase 8. The project declares compatibility ranges in `pyproject.toml`; the six audited Ubuntu/Python 3.11 reference profiles are version-pinned separately in [`requirements/locks/ubuntu-py311`](../requirements/locks/ubuntu-py311). Those locks do not claim to freeze every OS/Python combination in the support matrix.

## Python package dependencies

| Profile | Direct requirements declared in `pyproject.toml` |
|---|---|
| Core | `pydantic>=2.7,<3`; `typer>=0.12,<1` |
| Audio | `numpy>=1.26,<2.4`; `scipy>=1.11,<2`; `soundfile>=0.12.1,<1` |
| Speaker | Audio requirements plus `torch>=2.7.1,<3`, `torchaudio>=2.7.1,<3`, `speechbrain>=1.1.2,<1.2`, `huggingface-hub>=0.24,<2` |
| PAD / ONNX | Audio requirements plus `onnxruntime>=1.20,<2`, `huggingface-hub>=0.24,<2` |
| Development | `pytest>=8,<10`, `pytest-cov>=5,<8`, `jsonschema>=4.22,<5`, `ruff>=0.6,<1`, `mypy>=1.10,<2`, audio dependencies, `setuptools>=84.1.0`, `wheel>=0.43` |

The example plugin declares `voxrigor==0.2.0.dev0` as its runtime dependency and `setuptools>=84.1.0` / `wheel>=0.43` as build requirements. Its plugin API remains experimental (0.1).

## Worker image and exact build evidence

The experimental isolated worker is built offline from a local wheelhouse. The live Linux integration resolves a registry digest for the official `python:3.13-alpine3.25` base, passes that immutable reference to the Containerfile, exports the resulting worker as an OCI archive and scans the exact OCI image.

Latest retained evidence:
- Workflow: [Linux rootless Podman worker integration #52156231952](https://github.com/AB772K/VoxRigor/actions/runs/52156231952).
- Artifact: `voxrigor-worker-image-supply-chain-7a1f11015b9bc3af63b1151d330dd2bf46df8a27` (artifact ID `17993959540`, 30-day retention).
- Artifact ZIP SHA-256: `7c814a129af7e11e7a6bddf3910e59ede538dd49da146f7c4b8a14d2f3277504`.
- Base reference: `docker.io/library/python@sha256:2dafa4c95926379dcc636436837cce19e084c7c42cf65f141e011529febca06e`.
- Base platform annotation: `python:3.13.18-alpine3.25`, Alpine `3.25.1`, Linux `amd64`.
- Worker image ID: `sha256:b6644f08c0a2a4dc5a4ee8fefb4a582c87e1eeb3808aefd0f726676ecf72ff2d`.
- OCI image digest recorded by Podman: `sha256:9e1621224ef8fdc63e8b75ec4a6d6ee216f02c7b2a111c626c4bc521f5ea4594`.
- OCI manifest digest seen by Grype: `sha256:3ae691889ea50ba128f895a44df84bca0e368fa7fc26a916202fa8c246cdf8b9`.
- Application distributions installed: `voxrigor 0.2.0.dev0` and `voxrigor-demo-voice-plugin 0.1.0`.
- Image package inventory: 26 Alpine APK runtime packages, plus the Python distributions and interpreter captured by Syft. The worker CycloneDX file contains 944 components, the SPDX file 49 packages and the Syft JSON contains 48 package artifacts.

The APK inventory is retained as `worker-apk-packages.txt` in the artifact. The runtime contains Alpine base/system packages, BusyBox, CA certificates, musl, OpenSSL libraries, ncurses/readline, tzdata, xz and zlib. SQLite runtime libraries and Python's `_sqlite3` extension are absent. The container build asserts both absences so the earlier high-severity SQLite findings cannot silently return.

## Worker image vulnerability results

Syft `1.58.0` produced CycloneDX 1.7, SPDX JSON and Syft JSON. Grype `0.124.0` scanned the Syft SBOM using its validated database built at `2026-12-27T06:18:46Z`.

The report contains 10 matches, all against the Python `3.13.18` binary: 7 Medium, 2 Low and 1 Negligible. No High or Critical findings were returned, so the workflow's `--fail-on high` threshold passed. No Alpine APK package was reported as vulnerable in this scan. The ten Python matches and their experimental-worker risk disposition are documented in [SUPPLY_CHAIN_REVIEW.md](SUPPLY_CHAIN_REVIEW.md). This is not a statement that the image is vulnerability-free.

The image is non-root (`10001:10001`), read-only at its root filesystem, has no network interface/egress, drops all Linux capabilities, uses no-new-privileges, and receives bounded `/tmp` and `/output` tmpfs mounts. Those settings reduce the applicability and impact of the network-client findings; they do not patch CPython or make the image appropriate for production multi-tenant workloads.

## Committed reference version locks

The repository commits six third-party version locks under `requirements/locks/ubuntu-py311`: `core`, `audio`, `speaker`, `pad-onnx`, `dev` and `example-plugin`. They were derived from the exact profile resolutions retained by [run #52160217431](https://github.com/AB772K/VoxRigor/actions/runs/52160217431), targeting Ubuntu Linux x86_64 / CPython 3.11.

The supply-chain workflow installs each third-party package at the locked version, installs first-party wheels built from the checkout with `--no-deps`, runs `pip check`, validates the selected profile and compares the complete installed third-party version set with the corresponding committed lock before generating SBOM/license/OSV evidence. The speaker profile installs the exact CPU-only PyTorch/TorchAudio pair from the official PyTorch CPU index.

These are exact-version reference locks, not artifact-hash locks and not universal Windows/macOS or Python 3.12/3.13 locks. Those other supported environments remain covered by the full test and package-install matrix, which validates compatibility rather than forcing identical transitive resolutions. See [the lock scope and update procedure](../requirements/locks/README.md).

## Automated Python profile coverage

The `Python dependency audit and SBOM` workflow installs six profiles independently on Ubuntu / Python 3.11: `core`, `audio`, `speaker`, `pad-onnx`, `dev` and `example-plugin`.

For each profile it:
1. builds and installs VoxRigor as a regular wheel;
2. creates a CycloneDX 1.7 JSON SBOM for the installed environment;
3. runs `pip check`;
4. exports a `pip-licenses` JSON inventory;
5. captures the exact installed package versions;
6. keeps the project-owned VoxRigor and example-plugin packages in the SBOM but excludes only those unpublished local distributions from the third-party advisory query; and
7. audits exact third-party versions against OSV without re-resolving the environment.

The current six-profile run [#52156231906](https://github.com/AB772K/VoxRigor/actions/runs/52156231906) passed all six jobs and uploaded per-profile evidence. The scan resolved `setuptools 84.2.1`; the previous full post-remediation run reported no OSV advisory for the exact versions scanned. The `pip-licenses` inventories contain no blank or `UNKNOWN` license field among the pip-managed distributions. This is package metadata evidence, not a legal opinion or guarantee that all redistribution obligations are satisfied.

The optional speaker profile resolved the official CPU wheels `torch 2.16.0+cpu` and `torchaudio 2.11.1+cpu`. Successful package resolution is not a claim about GPU support, model accuracy or cross-dataset generalization.

## Supply-chain gaps still open

- The committed locks cover the six canonical Ubuntu/Python 3.11 audit profiles; other supported OS/Python combinations are tested for compatibility but do not share identical transitive dependency pins. The locks pin package versions, not artifact hashes.
- Human review of exact package license texts, bundled native-library notices, model/checkpoint terms, dataset terms, base-image license and redistribution conditions is not complete.
- The worker image's Grype output has been triaged for the experimental, network-disabled worker scope; the remaining CPython standard-library matches are documented residual risks, not remediated code.
- GitHub Actions workflow permissions and first-party action references are reviewed and use full SHAs; that does not replace source/input review of every action.
- Model files, datasets and external service terms are not covered by the Python or container SBOMs.

Do not describe the supply-chain review as a legal clearance or the image as vulnerability-free. Do not publish a stable v1.0 release until the outstanding Phase 8 release gates and independent review are complete.

## Historical setuptools remediation

The first Python profile scan found `setuptools 79.0.1` in all six profiles. The OSV reports identified CVE-2026-59890 (fixed upstream in 83.0.0) and GHSA-xmj3-9gf7-h52w (fixed upstream in 84.1.0). The duplicate CVE alias in pip-audit output represented one underlying CVE, not multiple distinct issues. The main project, example plugin and scanner environments now require/upgrade `setuptools>=84.1.0`; the successful follow-up profiles resolve 84.2.1. See [the upstream CVE record](https://access.redhat.com/security/cve/cve-2026-59890), [setuptools v84.1.0](https://github.com/pypa/setuptools/releases/tag/v84.1.0) and [PyPI 84.2.1](https://pypi.org/project/setuptools/84.2.1/).


## Profile import validation

The dependency workflow now also runs `scripts/validate_dependency_profile.py` in each installed profile environment. Core imports the framework and confirms optional ML frameworks are absent; audio imports NumPy/SciPy/SoundFile; speaker imports PyTorch/TorchAudio/SpeechBrain; PAD imports ONNX Runtime; development imports its test/type/lint tools; example-plugin validation checks the installed `voxrigor.plugins` entry-point metadata without importing the plugin module. The six-profile matrix [#52158823202](https://github.com/AB772K/VoxRigor/actions/runs/52158823202) completed successfully. All six profile imports/metadata checks passed; core confirms the optional ML runtimes remain absent and example plugin metadata was inspected without importing plugin code.
