# VoxRigor known limitations

**Reviewed:** 2026-12-30  
**Project status:** pre-alpha research software; Phase 9 research work active, with Phase 8 public-release gates still open.

This register describes current limitations that affect installation, security claims, research interpretation and release readiness. It is intentionally explicit: passing automated tests does not turn a research tool into a certified biometric evaluator or make every execution path a sandbox.

## Plugin execution and platform support

- The plugin API is experimental (`0.1`). A stable plugin API and backwards-compatibility guarantee have not been released.
- The ordinary `voxrigor run --plugin-config` path imports and executes explicitly enabled third-party Python plugins in the VoxRigor process with the current user's operating-system permissions. Permission labels are declarations and audit metadata, not OS-enforced capabilities. Use this path only for trusted code.
- `voxrigor plugins run-isolated` and `run-isolated-batch` use the experimental Linux rootless-Podman worker. They require a native Linux host with rootless Podman, seccomp, cgroups v2 and a digest-pinned worker image. The worker has passed the listed live integration and adversarial probes, but it is not a production security guarantee.
- Windows core-framework CI and non-isolated workflows are tested, but Windows isolated-plugin execution is unsupported and fails closed. The AppContainer/Job Object code is unregistered research scaffolding, not a supported backend.
- The proposed Hyper-V Linux guest and privileged host broker are deferred optional platform work. They are not required for the current Linux-first release review.
- Plugin publisher signatures are not implemented for the operator-managed experimental API 0.1 model. Revisit signing, revocation and provenance attestation before adding a plugin catalog, unattended installation, automatic updates, multi-tenant execution or stable plugin distribution.

## Voice authentication and biometric evidence

- The core benchmark engine evaluates declared score/trial data. A score-only evaluation is not equivalent to running a complete speaker-verification or presentation-attack-detection system.
- ECAPA-TDNN and AASIST adapter smoke tests demonstrate checkpoint loading and adapter execution. Generated non-human audio smoke tests do not demonstrate biometric accuracy, calibration or generalization.
- Representative approved-dataset evaluations, multi-family empirical studies and justified custom-model experiments remain research tasks. Dataset availability does not imply permission to redistribute or use it commercially.
- VoxRigor does not certify a biometric system, guarantee authentication security, or provide a universal pass/fail threshold. Results depend on the dataset, protocol, score direction, operating point, sample size and deployment population.

## Audio robustness and presentation testing

- The implemented Phase 4 slice generates reproducible digital audio conditions and records provenance. Physical presentation hardware integration (speaker, microphone and room path) is not implemented.
- Digital injection results must not be reported as physical presentation-attack results. Hardware, acoustic environment and capture-path effects require separately controlled experiments.

## Authentication protocol testing

- The Phase 5 reference service is a controlled local fixture. Its deterministic synthetic assertion is not speaker recognition, PAD or liveness detection.
- The current protocol-testing profile is loopback-only and intended for local/reference systems. General remote authorized-target scanning is not enabled by this release scope.
- Test only systems for which the operator has explicit authorization. A scope declaration or CLI acknowledgement does not itself establish legal authorization.

## Data privacy and retention

- Audio/model inference paths process explicitly selected local files; checkpoint fetches, package installation and container-image retrieval are explicit network operations. The reviewed core workflows do not implement background audio capture.
- Raw audio, derived embeddings, voiceprints, pseudonymous identifiers, score files, model checkpoints and assessment artifacts may be sensitive. Users are responsible for lawful collection, informed consent, access control, storage, retention and deletion.
- Default inference/provenance and protocol reports omit raw waveforms, embedding arrays, full input paths, request/response bodies and authentication tokens. Digital-condition WAVs and operator-approved plugin artifacts can still contain audio or other sensitive data and must be protected.
- Isolated-worker plugin stderr is bounded to 16 KiB but is not universally content-redacted. Do not print secrets, real identities, audio samples or private paths from plugin code; inspect diagnostics and artifacts before sharing.
- Outputs and model caches persist in operator-selected locations until deleted. Temporary-directory cleanup is best-effort and is not secure erasure. VoxRigor does not currently provide at-rest encryption, an automatic retention scheduler or a secure-delete function.
- Do not place customer recordings, credentials, private biometric data or confidential assessment evidence in public issues, pull requests or public artifacts. See [Privacy and Data Handling](PRIVACY_AND_DATA_HANDLING.md) for the reviewed data-flow inventory and deletion guidance.

## Release and supply chain

- VoxRigor is pre-alpha research software. A stable `1.0` release has not been published.
- Phase 8 engineering and post-merge automated validation are complete for the owner-approved candidate scope. Public release remains blocked on qualified review of exact third-party licensing/redistribution obligations, activation and verification of version-tag rulesets, independent security/reproducibility review, and the first tag-specific draft-release validation/inspection. The owner accepted the candidate v1.0 scope on 2026-12-30; that scope decision does not close the other gates. Internal Phase 9 research may proceed in parallel. See [Phase 8 acceptance](PHASE_8_ACCEPTANCE.md), [scope acceptance](V1_0_SCOPE_ACCEPTANCE.md) and [Phase 9 plan](PHASE_9_PLAN.md).
- CI coverage thresholds are quality signals, not proof of correctness or isolation.
- Third-party datasets, models, checkpoints and containers retain their own license and security constraints. VoxRigor does not bundle restricted biometric datasets or pretrained weights by default.

## Reconsideration triggers

Reopen a limitation only through a reviewed issue/PR with implementation and acceptance evidence. In particular:
- Windows isolated execution requires a separately approved platform milestone and live host/backend adversarial evidence.
- Stable plugin distribution requires a reviewed publisher-signature and revocation design.
- Remote target testing requires an explicit authorization, scope, abuse-prevention and privacy design.
- Biometric performance claims require representative approved datasets and reproducible protocols.
