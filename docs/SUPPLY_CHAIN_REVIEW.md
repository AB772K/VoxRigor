# Phase 8 Supply-Chain Review

**Review date:** 2026-12-27  
**Status:** Active remediation; not a release approval.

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

**Remediation is not accepted yet.** The PR must complete a fresh scan after the version-floor change. The scan must show the resolved setuptools version is at least 84.1.0 in every profile and that neither advisory is returned for the resolved version. All other findings must be triaged individually.

## Package-license report review

The first SBOMs contained SPDX/license metadata for most Python distributions. The SBOM parser represented the Python interpreter, setuptools 79.0.1 and FlatBuffers as having no license value; that is an SBOM metadata gap, not evidence that their source code is unlicensed. A companion `pip-licenses` report is now generated using package metadata/classifiers to provide a second inventory source. Any empty, non-SPDX or ambiguous identifier must be resolved against the upstream project's license text and recorded before a redistribution decision.

Initial model-source documentation records:
- SpeechBrain ECAPA-TDNN model card and SpeechBrain runtime as Apache-2.0, with immutable model revision and checkpoint hashes.
- AASIST-L ONNX model as MIT based on the upstream AASIST implementation, with immutable revision and artifact hash.
- Model weights are not bundled in VoxRigor and must not be redistributed without verifying the exact upstream terms.

This source documentation is not yet a complete license clearance. The release review still needs to verify the exact model-card/repository license files, PyTorch/TorchAudio/ONNX runtime package notices, all transitive package terms, model/checkpoint redistribution and commercial-use restrictions, dataset permissions, the Python base image and OS-level packages.

## Container image review still outstanding

The worker runtime image is built from a digest-qualified Python base and a locally assembled wheelhouse. Python SBOMs do not inventory Debian/Alpine base-image packages or OS libraries. A separate image-level SBOM and vulnerability report must be produced for the exact worker image digest used by the release candidate. The current workflow has not completed this container-image review; do not infer image security from the Python audit.

## Limits of vulnerability reports

- OSV is queried for exact package/version values from the resolved environment. The report reflects advisory records available to OSV at run time and is not a proof that a package has no vulnerabilities.
- The scan covers Python distributions in the six named profiles. It does not cover base-image OS packages, native shared libraries beyond package metadata, GitHub Actions internals, model weights, datasets, or application-level security defects.
- Local build packages are retained in the SBOM but do not have a public package advisory lookup in this workflow.
- A successful pip-audit result must be paired with the SBOM, license review, container image scan and independent release review.

## Current release decision

Do not publish or tag stable v1.0 on the basis of this partial review. The Python dependency issue has a concrete patch in this PR, but the post-patch scan is pending; the worker image scan, complete license review, lockfiles, packaging/release engineering and independent security review remain release gates.
