# Phase 8 Supply-Chain Review

**Review date:** 2026-12-27  
**Status:** Python dependency audits and image SBOM scans complete; worker findings triaged for the experimental scope. Six exact-version reference locks cover the canonical Ubuntu/Python 3.11 profile matrix and passed their exact-resolution/OSV verification in [run #52287713529](https://github.com/AB772K/VoxRigor/actions/runs/52287713529). The [Third-Party License and Redistribution Review Register](THIRD_PARTY_LICENSE_INVENTORY.md) consolidates 71 unique Python distributions and review prompts. Human legal license clearance and independent release review remain open.

## Scope and evidence

The review covers six Python installation profiles and the exact Linux rootless-Podman worker image. It does not cover model files or datasets not present in the image, external infrastructure, application-level defects, or all GitHub Action internals.

The latest six-profile Python scan [#52158823202](https://github.com/AB772K/VoxRigor/actions/runs/52158823202) passed for `core`, `audio`, `speaker`, `pad-onnx`, `dev` and `example-plugin`. Each profile retained a CycloneDX 1.7 SBOM, exact resolved package list, OSV audit JSON and `pip-licenses` JSON report. The scanner found no OSV advisory for the exact third-party versions in that post-remediation scan; all profiles resolved `setuptools 84.2.1`. These results are scoped to those exact versions and the OSV database state at scan time.

The latest live worker image scan and real boundary probes are recorded in run [#52158823170](https://github.com/AB772K/VoxRigor/actions/runs/52158823170), with current-head SBOM/Grype evidence retained by the run artifact. The image is built from a digest-qualified official Python base, has a recorded OCI digest and includes CycloneDX, SPDX, Syft and Grype output.

## Python package remediation

The first complete Python scan found `setuptools 79.0.1` in all six profiles. The reports contained two distinct upstream advisories:
- **CVE-2026-59890 / GHSA-h35f-9h28-mq5c:** source-distribution file exclusion could be bypassed by Unicode normalization collisions on APFS/HFS+; upstream fix in setuptools 83.0.0. See [Red Hat's CVE record](https://access.redhat.com/security/cve/cve-2026-59890) and [setuptools v83.0.0](https://github.com/pypa/setuptools/releases/tag/v83.0.0).
- **GHSA-xmj3-9gf7-h52w:** path escape through `namespace_packages.txt` during legacy wheel installation; upstream fix in 84.1.0. See [setuptools v84.1.0](https://github.com/pypa/setuptools/releases/tag/v84.1.0).

The raw scanner output repeated the first advisory through alias records. It represents two underlying issues, not three distinct CVEs.

Remediation raised the build-system and development dependency floor in the project and example plugin to `setuptools>=84.1.0`, and each scanner environment explicitly upgrades its venv-seeded setuptools copy to that minimum. The strict OSV audit remains enabled. Follow-up evidence shows 84.2.1 in every profile and no advisory response for the exact third-party package versions scanned.

## Worker-image inventory and scan

The exact current worker image is based on `docker.io/library/python@sha256:2dafa4c95926379dcc636436837cce19e084c7c42cf65f141e011529febca06e` (`python:3.13.18-alpine3.25`, Alpine 3.25.1, Linux amd64). The OCI worker image ID is `sha256:b6644f08c0a2a4dc5a4ee8fefb4a582c87e1eeb3808aefd0f726676ecf72ff2d`; Podman's image digest is `sha256:9e1621224ef8fdc63e8b75ec4a6d6ee216f02c7b2a111c626c4bc521f5ea4594`. See the retained [worker-image artifact](https://github.com/AB772K/VoxRigor/actions/runs/52156231952/artifacts/17993959540).

The artifact includes:
- `worker-image.cdx.json`: CycloneDX 1.7 SBOM (944 components);
- `worker-image.spdx.json`: SPDX inventory (49 packages);
- `worker-image.syft.json`: Syft inventory (48 package artifacts);
- `worker-image.grype.json`: full vulnerability match report;
- `worker-apk-packages.txt`: exact Alpine package inventory; and
- `worker-image-inspect.json` and `worker-image-metadata.txt`: image/runtime/base digest provenance.

The runtime inventory records 26 APK packages, including Alpine base metadata, BusyBox, CA certificates, musl, OpenSSL libraries, ncurses/readline, tzdata, xz and zlib. There are no reported APK vulnerabilities in this scan. SQLite runtime libraries and the CPython `_sqlite3` extension are absent; the Containerfile removes the unused Python runtime dependency group and asserts the absence of both.

The Grype 0.124.0 database was built at `2026-12-27T06:18:46Z`. The report contained 10 matches, all against the Python `3.13.18` binary: 7 Medium, 2 Low and 1 Negligible. It contained no High or Critical match, so the `--fail-on high` gate passed. A successful threshold gate is not a zero-vulnerability result.

## Worker-image CVE triage and risk disposition

The following findings were reviewed against the described standard-library behavior and the worker's declared runtime boundary. The official Python 3.13 release page lists 3.13.18 as the current 3.13 security release at the time of this scan; the series is in source-only security-fix mode. Do not describe these CVEs as fixed in the image. See [Python 3.13.18](https://www.python.org/downloads/release/python-31318/) and the [3.13 changelog](https://docs.python.org/3.13/whatsnew/changelog.html).

| Grype finding | Severity | Triage |
|---|---|---|
| CVE-2026-107784 | Medium | The reported path handling issue is Windows-specific (drive-relative paths in `tarfile`). The scanned target is Linux Alpine; Windows drive semantics are not present. This is treated as not applicable to this Linux image, not as a fixed CPython package. See [CVE record](https://nvd.nist.gov/vuln/detail/CVE-2026-107784). |
| CVE-2026-147483 | Medium | HTTP response parsing with multiple `Content-Length` headers is relevant to network-client use. The worker has `--network=none`, and plugin networking is denied by policy. Residual library code remains in the image. See [CVE record](https://www.cve.org/CVERecord?id=CVE-2026-147483). |
| CVE-2025-15367 | Medium | POP3 command injection requires a POP3 client path and user-controlled commands. The worker has no network egress and VoxRigor's worker protocol does not use POP3. The module remains present for plugin code; the scan finding is not suppressed. See [CVE record](https://www.cve.org/CVERecord?id=CVE-2025-15367). |
| CVE-2026-115559 | Medium | IMAP STARTTLS response injection requires an IMAP client/network path. Network access is disabled in the worker, and VoxRigor does not use IMAP. The standard-library code remains present. See [CVE record](https://www.cve.org/CVERecord?id=CVE-2026-115559). |
| CVE-2026-124249 | Medium | The affected `http.cookiejar` behavior concerns shared cookie-jar state across domains. The worker has no outbound network; this is not a framework-used network path. It remains a residual library issue for custom plugins. See [CVE record](https://www.cve.org/CVERecord?id=CVE-2026-124249). |
| CVE-2026-116566 | Medium | Embedded NUL handling in `socket.getaddrinfo()` can affect caller-side host/port validation. The worker has no external network egress or DNS path; the standard-library function remains available to plugin code. See [CVE record](https://www.cve.org/CVERecord?id=CVE-2026-116566). |
| CVE-2026-16052 | Low | Cookie attribute injection concerns application-controlled `http.cookies.Morsel` attributes. The framework worker does not run an HTTP service or issue network cookies; plugin-specific use remains a residual issue. See [CVE record](https://www.cve.org/CVERecord?id=CVE-2026-16052). |
| CVE-2026-103995 | Low | HTTP response/chunk parsing behavior requires an HTTP client response path. Worker network egress is disabled and the framework worker does not use HTTP clients. See [CVE record](https://www.cve.org/CVERecord?id=CVE-2026-103995). |
| CVE-2026-115791 | Medium | The reported stdlib shadowing behavior concerns tar/zip/gzip command-line extraction. The worker entry point is `voxrigor.plugin_worker.worker_main`, not those archive CLIs. A plugin could still invoke the affected CLI, but any resulting execution remains inside the same restricted worker (non-root, read-only root, bounded tmpfs, no network). It does not provide a host-side escape path in the described architecture. See [CVE record](https://www.cve.org/CVERecord?id=CVE-2026-115791). |
| CVE-2026-19552 | Negligible | Grype reports the `ssl.get_server_certificate()` identity-check behavior with Negligible severity. The worker has no network egress and VoxRigor does not use this helper. The scanner match is retained in the report and is not suppressed. See [CVE record](https://www.cve.org/CVERecord?id=CVE-2026-19552). |

**Scope-limited risk decision:** these findings are accepted only for the currently experimental, network-disabled Linux worker. This disposition relies on the worker's no-network boundary, non-root identity, read-only root filesystem, dropped capabilities, no-new-privileges, private namespaces and bounded writable tmpfs; it does not patch CPython. Plugin code is already arbitrary code inside the worker. These findings therefore remain a residual risk to the worker process and its staged inputs/outputs, but the reviewed paths do not provide a network route or a documented host escape under this configuration.

This risk disposition does **not** authorize a production multi-tenant sandbox claim, internet-enabled worker, relaxed permissions, Windows isolated execution or general security certification. If the worker boundary changes, or a fixed supported CPython 3.13 security release becomes available, repeat the image build, SBOM, full-severity Grype review and all live Podman tests before accepting the changed image. Do not suppress these CVEs from the report.

## Committed dependency reference locks

The six canonical Ubuntu/Python 3.11 dependency profiles are version-pinned in [`requirements/locks/ubuntu-py311`](../requirements/locks/ubuntu-py311). The supply-chain workflow installs the locked third-party versions, installs project-built wheels separately, runs `pip check`, and compares the exact installed third-party version set against the lock before generating the SBOM and OSV report. This is a reproducible reference resolution for the audit runner, not a universal Windows/macOS or Python 3.12/3.13 lock, and it does not pin wheel hashes. The full supported-environment matrix remains the cross-platform compatibility check. See [the lock scope and update procedure](../requirements/locks/README.md).

## Package-license report review

The `pip-licenses` reports provide package license metadata, not legal clearance. The [Third-Party License and Redistribution Review Register](THIRD_PARTY_LICENSE_INVENTORY.md) preserves the exact profile versions and maps the outstanding human review areas; it does not approve redistribution. The optional audio profiles report NumPy and SciPy under BSD-family upstream licenses. NumPy wheel notices identify bundled or dynamically linked OpenBLAS (BSD-3-Clause), LAPACK (BSD-3-Clause-Open-MPI), libgfortran (GPL-3.0-or-later with GCC Runtime Library Exception 3.1) and libquadmath (LGPL-2.1-or-later). PyTorch metadata includes Apache-2.0, Apache-2.0 with LLVM exception, BSD-2-Clause, BSD-3-Clause, BSL-1.0, ISC, MIT and Zlib; TorchAudio reports BSD.

Source documentation records SpeechBrain ECAPA-TDNN and AASIST-L ONNX model license metadata, immutable model revisions and checkpoint hashes. Model weights are not bundled in VoxRigor. A human still needs to check exact upstream license files/notices, transitive package terms, native-library redistribution conditions, model/checkpoint commercial-use and redistribution terms, dataset permissions, and the base-image/OS-package license set. Metadata scanners cannot determine legal compatibility or replace counsel.

## Limits of vulnerability reports

- OSV reflects advisory records available at scan time for exact third-party Python package versions. It is not proof that dependencies contain no vulnerabilities.
- Grype reflects its database state and package/CPE matching at scan time. Review the detailed artifact; do not treat a green threshold as a zero-findings result.
- The Python profiles do not cover base-image OS packages or native libraries except as separately inventoried by the container SBOM.
- Neither Python nor container SBOMs cover external model weights, datasets or infrastructure not included in the scanned artifacts.
- Local unpublished build distributions remain in SBOMs but are excluded from third-party package advisory queries because they do not have public package records.

## Current release decision

Phase 8 is still in progress. The six audited reference profiles now have committed exact-version locks, but those locks do not claim identical dependency closure on every supported OS/Python combination. Do not publish or tag stable v1.0 until the exact license/redistribution review, tag protection, first tag-specific draft execution and independent security/reproducibility review are complete. The experimental worker's documented risk disposition must not be generalized into a production sandbox claim.
