# VoxRigor Threat Model

**Status:** Draft 0.2 — Phase 0 baseline with Phase 7 plugin-security and Phase 8 Linux-first scope addenda (2026-12-27)  
**Method:** Asset, trust-boundary and abuse-case analysis; STRIDE is used as a prompt, not as a certification.

## 1. Security objectives

VoxRigor must protect the operator's environment and the confidentiality/integrity of biometric test data while ensuring test results are not misleading. It must prevent accidental or unauthorized testing outside a declared scope and avoid treating untrusted models, plugins or datasets as safe code.

## 2. Assets

| Asset | Security property | Example risk |
|---|---|---|
| Raw voice samples | Confidentiality, integrity, lawful use | Exposure of biometric or personal data |
| Biometric templates/embeddings | Confidentiality, integrity | Identity inference or misuse |
| Dataset labels and split metadata | Integrity | Corrupted metrics, leakage or false conclusions |
| Model weights/checkpoints | Integrity, provenance | Malicious or compromised checkpoint execution |
| Target credentials and tokens | Confidentiality | Account compromise through logs/configs |
| Scope manifest | Integrity | Testing an unauthorized host or account |
| Test definitions/plugins | Integrity, availability | Malicious or destructive plugin behavior |
| Evidence and reports | Confidentiality, integrity | Disclosure of PII or fabricated findings |
| Run configuration and provenance | Integrity, availability | Unreproducible or misattributed results |
| Developer machine and CI runner | Confidentiality, integrity, availability | Code execution, resource exhaustion or secret theft |

## 3. Trust boundaries

1. **Operator ↔ VoxRigor CLI:** command-line arguments, config files and environment variables are untrusted input.
2. **VoxRigor ↔ Target application:** HTTP or other target communication crosses a network boundary and may affect account state.
3. **VoxRigor ↔ Dataset files:** metadata and audio files may be malformed, mislabeled, unexpectedly large or maliciously crafted.
4. **VoxRigor ↔ Model/checkpoint:** model packages and weights may have different licenses, provenance and serialization risks.
5. **VoxRigor ↔ Plugins:** plugins are third-party code and may execute with the privileges of the process unless isolated.
6. **VoxRigor ↔ Report consumer:** exported files may contain sensitive information and must be treated as controlled artifacts.
7. **Developer ↔ CI/package registry:** build dependencies, release credentials and package publication channels are supply-chain assets.

## 4. Threat actors and failure sources

- A malicious or compromised plugin author.
- A malicious dataset or model artifact provider.
- An unauthorized operator attempting to use the tool against an external service.
- An attacker who can influence a target API response or test input.
- An accidental operator error, such as an incorrect host, account or dataset split.
- A compromised dependency, CI action or package release credential.
- A well-intentioned researcher who misinterprets a metric or overstates a result.

## 5. Main abuse cases and mitigations

| ID | Abuse case | Impact | Planned mitigation |
|---|---|---|---|
| TM-01 | Operator points a test at an unowned/public target | Unauthorized activity | Loopback/reference target default; explicit scope manifest; remote access opt-in; allowlist enforcement and audit record |
| TM-02 | Test loops cause lockouts, account damage or service load | Availability/account impact | Disposable test accounts; request caps; rate limits; bounded concurrency/timeouts; non-destructive default profile |
| TM-03 | Audio or metadata parser is given malformed/oversized data | Crash/resource exhaustion | Size/duration limits; strict format validation; streaming where feasible; isolated parser tests |
| TM-04 | Malicious model checkpoint is loaded | Code execution or memory corruption | Trusted source allowlist, hash verification, supported-format policy, patched framework versions, no automatic remote checkpoint loading |
| TM-05 | Plugin executes arbitrary code | Host compromise/data theft | The normal `voxrigor run --plugin-config` path remains trusted in-process code; the separate `voxrigor plugins run-isolated` path is experimental, Linux/rootless-Podman-only and fail-closed on unverified preflight; explicit operator allow-list, pinned worker image digest, host-side validation and bounded controls; Windows execution remains unsupported; no production-sandbox claim |
| TM-06 | Dataset split leaks speakers/source utterances | Invalid research results | Split provenance, group overlap checks, duplicate/source hash checks, explicit limitation when metadata absent |
| TM-07 | Report or plugin diagnostic leaks voice, identity or API secret | Privacy/security breach | Default report serializers omit audio waveforms, embedding arrays, request/response bodies and bearer tokens; use pseudonymous IDs; bound plugin stderr to 16 KiB but do not assume content-level redaction; operator-managed access and retention |
| TM-08 | Metric or score direction is interpreted incorrectly | False security conclusion | Typed metric metadata; explicit positive class/score direction; reference fixtures; protocol-specific metric profile |
| TM-09 | Threshold tuned against test data | Inflated performance | Threshold selection only on development/calibration partition; freeze and record operating point |
| TM-10 | A missing/inconclusive test is reported as passed | False assurance | Strict result-state model; separate execution errors; report denominators and unsupported tests |
| TM-11 | CI dependency/action is compromised | Supply-chain compromise | Pin third-party actions by full commit SHA; dependency lock; SBOM; least-privilege CI tokens; secret scanning |
| TM-12 | Test processes bystanders or non-consenting voices | Privacy harm | No ambient recording in reviewed commands; explicit local file inputs; consent and provenance are operator requirements, not technically enforced; documented operator-managed retention and deletion |

## 6. Scope and authorization model

### Default mode

- Offline score/dataset evaluation.
- No target network requests.
- No microphone capture.
- No outbound telemetry.

### Local target mode

- The Phase 5 protocol client accepts only an explicit loopback IP literal and port; DNS names and remote targets are unsupported.
- HTTP proxy discovery and redirects are disabled in the Phase 5 client.
- Fixed route and method allowlists, request budgets, body-size limits, response-size limits and bounded timeouts are enforced.
- Test accounts and synthetic fixtures are required; the bundled reference service stores them in memory and binds only to 127.0.0.1.
- The intentionally vulnerable fixture is for isolated local validation only and must never be exposed to a network interface.
- Reports must omit request/response bodies, Authorization headers, bearer tokens and fixture proofs.
- Test suite must state which state changes it may perform.

### Remote authorized mode (later release)

- Disabled by default.
- Requires a scope manifest listing exact hostnames/addresses, permitted ports, test window, account IDs/roles, contact and stop conditions.
- The operator must affirm authorization.
- DNS resolution and redirects must not escape the allowlist; redirects to unlisted hosts must be refused.
- Request count, concurrency, duration and retry limits must be enforced.
- No destructive tests, brute-force testing, account takeover attempts against real users or uncontrolled telephony in the initial product.

A checkbox or CLI acknowledgement is not legal authorization. The operator remains responsible for permission and scope.

## 7. Privacy model

- Do not collect voice recordings unless required by the specific declared test.
- Prefer synthetic, public-domain/appropriately licensed or consented test audio.
- Do not store raw audio in ordinary logs or reports.
- Record hashes and metadata where possible instead of copying raw audio into every artifact.
- Document operator-managed output/cache retention and deletion; no automatic retention scheduler or secure-erasure control is currently provided.
- Never upload data to a project server; future integrations must be opt-in and documented.
- Treat speaker embeddings, pseudonymous identifiers, input hashes and score files as potentially linkable sensitive data, not anonymous data.
- Digital-condition WAVs and plugin-exported artifacts can contain voice recordings; review them before sharing.
- Plugin stderr is bounded to 16 KiB but arbitrary plugin output is not guaranteed to be content-redacted.

See [Privacy and Data Handling](PRIVACY_AND_DATA_HANDLING.md) for the Phase 8 code-path review, operator consent responsibilities and deletion limitations.

## 8. Model and plugin supply-chain rules

A model card and a package license do not prove that a particular checkpoint is safe to deserialize. The framework must not accept arbitrary remote checkpoints by URL. Model adapters must declare code source, checkpoint source, checkpoint hash, license, framework versions and preprocessing requirements. A plugin running inside the main Python process is trusted code with that process's permissions; Python entry points do not create a sandbox. The normal `voxrigor run --plugin-config` path still imports and executes plugin code in-process. The separate `voxrigor plugins run-isolated` command runs one selected plugin test in an experimental Linux rootless-Podman worker after verified preflight, with no in-process fallback; it does not change the normal command or enable Windows execution. This worker is not a production sandbox guarantee.

A January 2026 PyTorch security advisory documented a checkpoint-loading vulnerability affecting versions up to 2.9.1 even with `weights_only=True`; this illustrates why that flag alone cannot be treated as a universal boundary. Release policy must check current upstream advisories and patched versions at implementation time.

## 9. Residual risks

- A researcher can still export or misuse data outside the tool.
- A local target can be misconfigured to reach external resources.
- Hardware audio presentation tests can be affected by room, speaker, microphone and device differences.
- A test suite can miss unknown attack classes.
- Dataset metadata may be incomplete or wrong.
- A statistically stable result may still fail to generalize to a deployment population.

Residual risks must be listed in every relevant report and project release notes.


### Publisher-signature decision for experimental plugin API 0.1

Cryptographic publisher signatures are **not required for Phase 7's experimental plugin API 0.1** under the current operator-managed distribution model:

- VoxRigor has no public plugin catalog, remote plugin installer, automatic package-update channel or unattended plugin deployment.
- An operator installs and reviews plugin distributions out of band, explicitly enables plugin IDs in the separate allow-list, and selects an immutable digest-pinned worker image for isolated execution.
- The image digest identifies the exact image contents selected by the operator; it does not authenticate the publisher or prove that the image is trustworthy. The operator remains the trust root for package and image selection.
- Host-generated provenance records include content digests and a SHA-256 integrity check. That digest can be recomputed by an actor who can rewrite the record; it is not a publisher signature, trusted timestamp, non-repudiation mechanism or external attestation.

This is a scope deferral, not a claim that signatures have no security value. Re-open the requirement before introducing a plugin catalog, remote or unattended installation, automatic updates, multi-tenant plugin execution, or a stable plugin API/release. Any such feature must define publisher identity, signing-key lifecycle, revocation, verification failure behavior and a signed provenance format before it is enabled.
