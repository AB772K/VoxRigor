# Phase 8 Supply-Chain Review

**Review date:** 2026-12-27  
**Status:** Python dependency remediation verified; container-image scan and legal license review remain open.

## Scope and evidence

The Python dependency workflow scans six isolated Ubuntu/Python 3.11 environments: `core`, `audio`, `speaker`, `pad-onnx`, `dev` and `example-plugin`. It produces a CycloneDX 1.7 JSON SBOM and a resolved package/license inventory for each profile. It queries OSV for the exact third-party package versions recorded in the installation environment. The local VoxRigor and demo-plugin distributions remain included in the SBOMs but are excluded from the third-party advisory query because they are unpublished local project packages.

The first complete scan produced all six SBOMs and audit JSON reports. Each profile contained `setuptools 79.0.1`; every report returned the same two distinct upstream advisories for that package:
- **CVE-2026-59890 / GHSA-h35f-9h28-mq5c:** source-distribution file exclusion can be bypassed by Unicode normalization collisions on APFS/HFS+; upstream fixed it in setuptools 83.0.0. See [Red Hat's CVE record](https://access.redhat.com/security/cve/cve-2026-59890) and [the upstream setuptools release](https://github.com/pypa/setuptools/releases/tag/v83.0.0).
- **GHSA-xmj3-9gf7-h52w:** path escape through `namespace_packages.txt` during legacy wheel installation; upstream lists 84.1.0 as the fixed version. See [the upstream setuptools v84.1.0 release](https://github.com/pypa/setuptools/releases/tag/v84.1.0).

The raw pip-audit text says "3 known vulnerabilities in 1 package" because the first advisory appears more than once through duplicate aliases/records. Deduplicating by advisory identity yields two distinct issues, both in `setuptools 79.0.1`; this review does not represent that as three separate CVEs.

## Remediation in this branch

- Raised the main project's build-system and development dependency floor to `setuptools>=84.1.0`.
- Raised the demo plugin's build-system floor to `setuptools>=84.1.0`.
- Updated each profile audit environment to explicitly upgrade the venv-seeded setuptools copy to `>=84.1.0`, including profiles that do not install the development extra.
- Added a per-profile `pip-licenses` JSON report to the SBOM artifact so package-license metadata can be reviewed alongside version provenance.
- Kept the vulnerability gate strict; the workflow does not skip the package or suppress the advisories.

**Python-package remediation accepted for the six scanned profiles.** The post-remediation run [#52107705709](https://github.com/AB772K/VoxRigor/actions/runs/52107705709) completed all six jobs successfully. The six artifacts show `setuptools 84.2.1` in every profile, no OSV advisory returned for any scanned exact third-party dependency, and successful SBOM/license inventory generation. The strict audit gate remains enabled. These results are limited to the exact profile versions and OSV advisory database state at scan time; they do not cover OS packages, native libraries omitted from package metadata, model weights, datasets, actions, or application logic.

## Package-license report review

The first SBOMs contained SPDX/license metadata for most Python distributions. The SBOM parser represented the Python interpreter, setuptools 79.0.1 and FlatBuffers as having no license value; that is an SBOM metadata gap, not evidence that their source code is unlicensed. The successful post-remediation `pip-licenses` reports now provide a companion package-metadata inventory with no blank or `UNKNOWN` license fields for pip-managed distributions. FlatBuffers was reported as Apache 2.0 in the pip-licenses report even when the SBOM component did not contain a license entry. This does not replace checking the actual license texts, included notices or model/dataset terms.

The optional audio profiles report NumPy and SciPy under their BSD-family upstream licenses. The NumPy wheel's license text also lists bundled or dynamically linked components including OpenBLAS (BSD-3-Clause), LAPACK (BSD-3-Clause-Open-MPI), libgfortran (GPL-3.0-or-later with GCC Runtime Library Exception 3.1) and libquadmath (LGPL-2.1-or-later). The speaker profile's PyTorch metadata includes Apache-2.0, Apache-2.0 with LLVM exception, BSD-2-Clause, BSD-3-Clause, BSL-1.0, ISC, MIT and Zlib; TorchAudio reports BSD. These are notices that must be retained and reviewed against the exact wheel/build distribution before redistribution. A metadata scanner alone cannot determine the full legal effect of bundled native libraries.

Initial model-source documentation records:
- SpeechBrain ECAPA-TDNN model card and SpeechBrain runtime as Apache-2.0, with immutable model revision and checkpoint hashes.
- AASIST-L ONNX model as MIT based on the upstream AASIST implementation, with immutable revision and artifact hash.
- Model weights are not bundled in VoxRigor and must not be redistributed without verifying the exact upstream terms.

This source documentation is not yet a complete license clearance. The release review still needs a human check of exact model-card/repository license files, PyTorch/TorchAudio/ONNX Runtime package notices, all transitive package terms, model/checkpoint redistribution and commercial-use restrictions, dataset permissions, the Python base image and OS-level packages. The `pip-licenses` report is an inventory aid, not legal clearance.

## Container image review

The worker runtime image is built from a digest-qualified Python base and a locally assembled wheelhouse. Python SBOMs do not inventory Debian/Alpine base-image packages or OS libraries. The Podman integration workflow now exports the exact local worker image as an OCI archive, produces CycloneDX, SPDX and Syft JSON SBOMs using checksum-verified Syft, and scans the Syft SBOM using checksum-verified Grype. The Grype gate currently fails the workflow for high/critical findings while retaining the full JSON report for triage. The first successful execution of this new image-scan workflow is still required before its SBOM and vulnerability results can be accepted. Medium/low findings must also be reviewed from the uploaded report; a green high-severity threshold alone does not mean that no vulnerabilities exist.

## Limits of vulnerability reports

- OSV is queried for exact package/version values from the resolved environment. The report reflects advisory records available to OSV at run time and is not a proof that a package has no vulnerabilities.
- The Python scan covers third-party distributions in the six named profiles. It does not cover base-image OS packages, native shared libraries beyond package metadata, GitHub Actions internals, model weights, datasets, or application-level security defects. The Grype image scan, when complete, covers the actual worker image digest as understood by the Syft SBOM and the Grype database; it does not cover model files or external datasets that are not in that image.
- Local build packages are retained in the SBOM but do not have a public package advisory lookup in this workflow.
- A successful pip-audit result must be paired with the SBOM, license review, container image scan and independent release review.

## Current release decision

Do not publish or tag stable v1.0 on the basis of this partial review. The Python dependency remediation is verified for all six scanned profiles. Do not publish or tag stable v1.0 until the worker-image SBOM/scan is successfully run and triaged, the exact license and redistribution terms are reviewed, dependency lockfiles or an explicit reproducible resolution strategy are completed, packaging/release engineering gates pass and independent security review is recorded.
