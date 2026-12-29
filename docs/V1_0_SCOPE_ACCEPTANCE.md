# VoxRigor v1.0 Candidate Scope — Owner Acceptance

**Decision date:** 30 December 2026  
**Accepted by:** Repository owner, `AB772K`  
**Base commit reviewed:** `b3dd3e8abe30865286fe1f728be2130aad51f214`  
**Decision:** Candidate v1.0 scope accepted for continued development and release-candidate planning.

## Owner decision

The repository owner explicitly approved the currently documented product scope and limitations on 30 December 2026. This records the owner's scope decision; it does not claim an independent security review, a qualified legal review, third-party redistribution permission, or authorization to publish a stable release.

The approved scope is deliberately narrower than a general-purpose biometric security platform. Capabilities and limitations below must be reflected in user documentation, examples, packaging metadata and any future release notes.

## Included candidate scope

### Core framework and supported environments

- Core package and ordinary, non-isolated commands on Python 3.11, 3.12 and 3.13, with the Ubuntu and Windows combinations exercised by CI.
- Offline evaluation of declared, precomputed ASV/PAD scores and trials using the documented normalized CSV format, validation, metrics, uncertainty support and reports.
- Deterministic digital audio-condition generation with recorded transform provenance.
- Local, loopback-only reference authentication protocol/API testing with explicit scope controls and safe test-account lifecycle.
- Optional ECAPA-TDNN speaker-verification and AASIST-L/ONNX anti-spoofing integrations, subject to their own runtime and artifact terms.
- Experimental plugin API 0.1 with metadata-only discovery, explicit operator allow-list and a documented trusted-code boundary.

### Isolated plugin execution

- Experimental isolated plugin execution is supported only on native Linux with rootless Podman, seccomp, cgroups v2 and a digest-pinned worker image.
- The isolated command paths fail closed when the required Linux runtime is unavailable.
- The ordinary `voxrigor run --plugin-config` path remains an in-process trusted-code path and is not sandboxed.

## Explicit exclusions and limitations

- Windows isolated-plugin execution is unsupported and fail-closed. The AppContainer/Job Object prototype and proposed Hyper-V Linux guest are deferred optional platform work.
- The experimental Linux worker is not a certified, production or multi-tenant sandbox.
- The framework does not certify biometric systems or guarantee voice-authentication security.
- Checkpoint smoke tests establish runtime loading/execution only; they do not establish biometric accuracy, calibration or generalization.
- Physical speaker/microphone/room presentation-rig validation is not implemented in the accepted v1.0 scope. Digital injection and physical presentation must not be conflated.
- The protocol security engine is a local loopback reference-fixture workflow; general remote authorized-target scanning is not part of this scope.
- Official challenge-specific score formats and challenge-specific cost metrics remain deferred until implemented and independently validated.
- Representative approved-dataset comparisons, multi-family empirical evaluations and broad generalization studies remain research work under Phase 9.
- Pretrained model weights, external datasets and independently developed plugins are not included for redistribution by default. Their individual terms and permissions remain applicable.
- PyPI/package-index publishing is deferred. The existing release automation prepares GitHub drafts only.

## Release boundary

This acceptance approves the *candidate product scope*, not release publication. Before creating an immutable version tag or publishing any stable release, the repository must still complete or explicitly resolve:

1. Qualified human verification of exact third-party/native/model/dataset/plugin/worker-image licensing and redistribution obligations.
2. The two active `refs/tags/v*` rulesets and manual verification of their bypass actors.
3. Independent security/reproducibility review, unless the owner formally changes that release policy in a separately recorded decision. This acceptance does not represent such a review.
4. Exact tag-specific validation for all five required workflows and manual inspection of the unpublished draft release.

No stable v1.0 tag or public release is authorized by this scope acceptance alone.

## Phase 9 authorization

The repository owner also authorized internal Phase 9 research and engineering to proceed in parallel with the remaining Phase 8 release-governance work. This is an internal-development authorization only. It does not waive third-party rights, activate repository rulesets, represent independent verification, or permit a release while the listed publication gates remain unresolved.
