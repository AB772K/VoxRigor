# Privacy and Data Handling Review

**Review date:** 2026-12-27  
**Review scope:** Current VoxRigor core audio/model-inference, offline benchmark/reporting, digital audio-condition, local protocol-test and experimental Linux isolated-plugin paths.  
**Review status:** Code-path and documentation review; this is not a legal compliance assessment, external privacy audit or certification.

## 1. Core principles

VoxRigor is designed for local security research. The reviewed audio and inference commands open user-selected files on the local machine and do not upload those recordings as part of the inference request. The optional checkpoint-fetch commands do make explicit network requests to the configured model host (currently Hugging Face) to download pinned model files. Package installation and worker-container image retrieval also require network access. A local-only audio processing design must not be confused with a guarantee that all surrounding tools, plugins or operator workflows are offline.

There is no ambient or continuous microphone-recording feature in the reviewed commands. Audio is read from explicit manifest/file paths. The framework does not enforce that a recording subject gave consent or that an operator has a lawful basis to process it; these remain operator obligations.

## 2. Data-flow inventory

| Data category | Where it is used | What the framework writes | Privacy boundary / operator action |
|---|---|---|---|
| Source audio | Decoded locally by the audio loader for an explicit trial; input paths must resolve beneath the manifest directory. The loader enforces duration, sample-rate, channel-count and decoded-buffer limits. | Ordinary inference outputs do not copy source waveforms or full source paths. SHA-256 input digests are written to provenance. | Voice recordings may identify a person even when names are removed. Keep source audio in access-controlled storage and do not commit or upload it. |
| Derived embeddings | ECAPA-TDNN computes embeddings in memory to calculate a similarity score. AASIST-L computes a bona-fide logit. | The batch inference workflow exports scores, hashes, model/preprocessing metadata and pseudonymous trial IDs; it does not write the raw embedding vectors into the default inference sidecar or benchmark report. | Do not add embedding persistence to plugins or custom scripts without a separate privacy review. Embeddings/voiceprints may remain sensitive biometric data. |
| Scores and trial metadata | ASV/PAD score generation and offline benchmarking. | `scores.csv` contains scores and declared trial metadata, including trial IDs, split, condition, attack species and optional speaker/source group IDs. Benchmark reports can include dataset identity, source/license citation, model/provenance hashes and group-overlap summaries. | Use pseudonymous identifiers. Scores and hashes are still potentially linkable to a dataset or person; they are not automatically anonymous. Keep the identity mapping separately. |
| Inference provenance | Written alongside generated scores. | The sidecar records input hashes, pseudonymous trial IDs, score values/types, preprocessing steps and model/checkpoint hashes. It explicitly excludes source file paths, waveforms and embedding arrays. | Input hashes can still be linkable to known files. Treat provenance as controlled research metadata. |
| Digital-condition outputs | The Phase 4 generator decodes source audio locally and writes transformed audio files into the caller-selected output directory. | The generated directory includes WAV audio, an audio-trial manifest and a provenance sidecar with transformation metadata and hashes. The sidecar does not contain original source paths, waveform arrays or embeddings. | Transformed WAVs are still voice recordings and may still identify the speaker. Protect and delete them under the same policy as source recordings. |
| Protocol/API test data | The Phase 5 client sends bounded requests only to a loopback IP literal in the supported profile. Disposable test tokens are held in memory. | Protocol report evidence is limited to route templates, HTTP status, elapsed time and response byte count. Reports omit request/response bodies, headers, bearer tokens and fixture proofs. The reference server disables request logging. | Use disposable local test accounts. Target label/loopback URL and findings may still reveal internal project information. Remote hosts and DNS names are unsupported in this profile. |
| Isolated-plugin inputs and outputs | The experimental native-Linux rootless-Podman worker receives explicitly staged input copies and may produce operator-authorized output artifacts. | Staged-input and artifact provenance records store identifiers, metadata and hashes, not input contents. Host-side artifact export validates the declared file path, type, size and digest before publication. | A plugin can still inspect every input it was deliberately given and can intentionally encode data into an output artifact. Review artifacts before sharing. The worker is experimental and not a production multi-tenant boundary. |
| Plugin diagnostics | Plugin stdout is redirected away from protocol stdout; host-side stderr capture is bounded to 16 KiB. | The capture is bounded, but the framework does not guarantee content-level redaction of arbitrary third-party plugin messages. | Treat plugin diagnostics as sensitive. Do not print audio samples, credentials, tokens, real identities or private paths from plugin code. Review diagnostic excerpts before sharing. |
| Model files and caches | Optional model adapters download pinned model/checkpoint files when explicitly fetched or when inference needs them. | Model files remain in the caller-selected or adapter-configured cache. Their hashes are included in inference provenance. | Model caches may be large and subject to separate model licenses. Restrict access and remove the configured cache when no longer needed. |

## 3. Storage, retention and deletion

- Run reports, score CSVs, audio-condition WAVs, protocol reports and exported plugin artifacts are written under paths chosen by the operator. They remain there until the operator deletes them.
- The framework does not currently provide an automatic retention scheduler, secure-erasure function, central deletion service or built-in encryption-at-rest policy.
- Inference and condition-generation operations use temporary output directories and remove them when a run fails before publication. Isolated-worker staging directories are cleaned during host-side teardown. Cleanup is best-effort at the filesystem/runtime layer; it is not a promise of forensic erasure from SSDs, snapshots, backups, filesystem journals or cloud-hosted disks.
- A failed cleanup is surfaced by the isolated-worker lifecycle rather than silently treated as a successful run. Operators should inspect failed-run diagnostics and manually remove any residual temporary files only after verifying the path.
- Delete the exact output and model-cache directories configured for a project when the retention period expires. For example, in PowerShell, after checking the resolved path:
  
  ```powershell
  Remove-Item -LiteralPath ".\\runs\\project-output" -Recurse -Force
  Remove-Item -LiteralPath ".\\model-cache" -Recurse -Force
  ```

  On Linux, use the equivalent `rm -r -- <verified-directory>` command. These commands remove directory entries; they do not guarantee secure erasure from backups or storage media.

## 4. Consent, authorization and data provenance

Before collecting or processing a voice recording:
1. Obtain the required informed consent from every recorded participant and confirm that the test purpose, model use, storage location, access, sharing and deletion period are clear.
2. Confirm the lawful authority and organizational approval for the target system and the recordings. A VoxRigor scope file or CLI acknowledgement is not proof of authorization or consent.
3. Check dataset terms, model/checkpoint licenses and any restrictions on redistribution, derivative audio, commercial use or publication.
4. Prefer synthetic or appropriately licensed audio for development and CI. Keep real participant identity mappings separate from the pseudonymous trial IDs used in manifests.
5. Record source, collection date, protocol, consent/authorization reference, dataset version, license and retention decision in the operator's research records. Do not put direct identifiers or consent documents into public repo files or reports.

Applicable privacy and biometric-data rules depend on the people, organization, processing purpose and jurisdictions involved. This document does not determine legal basis or replace institutional, legal or ethics review.

## 5. Safe sharing and repository handling

- The repository `.gitignore` excludes common audio formats, model/checkpoint files, run output, datasets, private data and common local secrets/config files. This is a guardrail, not a substitute for checking `git status` and reviewing a commit before push.
- Never attach raw audio, embeddings, real identity mappings, bearer tokens, consent forms or private assessment artifacts to public GitHub issues, pull requests, releases or CI artifacts.
- Review JSON/CSV/HTML reports and plugin-generated artifacts before sharing them. Pseudonymous IDs, score distributions, timestamps, hashes, target labels and model names can still disclose sensitive research context.
- Keep private CI artifacts short-lived and least-privileged. The current supply-chain workflow retains its generated audit artifacts for 30 days; it does not contain project audio or biometric trial data.

## 6. Verified controls and residual risks

Verified in the reviewed implementation/tests:
- Audio file limits and manifest-relative path validation are enforced before decoding.
- Inference sidecars store pseudonymous IDs, scores, hashes and preprocessing information rather than source paths, waveforms or embedding arrays.
- Digital-condition provenance is hash-verified, omits original source paths and waveform arrays, and has an end-to-end test asserting that the source-audio path is not present in the sidecar.
- Protocol evidence is metadata-only; a test asserts that serialized and written reports exclude access-token, fixture-proof and Authorization-header content.
- Temporary inference output cleanup and adapter unload are covered by failure-path tests.
- The isolated worker uses private staging and bounded stderr capture; its artifact exporter validates declared outputs before host publication.

Residual risks the framework does not eliminate:
- It cannot establish consent, legal authority, dataset licensing or whether a pseudonym is re-identifiable.
- Scores, group IDs, hashes, model revisions, source citations, target labels and user-generated artifacts can be sensitive or linkable.
- Third-party plugins are arbitrary code. The ordinary plugin command is in-process and unsandboxed. The Linux rootless-Podman path is experimental; Windows isolated execution is unsupported and fails closed.
- Plugin stderr is size-limited but not universally content-redacted; malicious or careless plugin code can write sensitive data to diagnostics or declared artifacts.
- User-selected output directories, caches, OS backups, disk snapshots and CI artifact stores are outside the framework's retention/encryption guarantees.
- Temporary cleanup is not secure deletion. No at-rest encryption or automatic retention/deletion policy is provided by VoxRigor.

**Release interpretation:** This is a documented review of the present implementation and its limitations, not a certification, DPA, DPIA, legal opinion or guarantee that a deployment is privacy compliant.
