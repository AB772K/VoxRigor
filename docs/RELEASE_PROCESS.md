# VoxRigor release and rollback process

**Status:** Draft-only automation implemented; first end-to-end tag run remains pending.  
**Scope:** GitHub draft releases for reviewed tags. PyPI publishing and stable v1.0 publication are not enabled.

## 0. Development sequencing versus publication

The repository owner accepted the candidate v1.0 product scope on 2026-12-30 and authorized internal Phase 9 research while Phase 8 public-release governance remains open. This does not waive the licensing/redistribution, tag-protection or independent-review requirements below. Do not create a version tag, draft release or public release until the stated publication preconditions are satisfied.

See [V1.0 Scope Acceptance](V1_0_SCOPE_ACCEPTANCE.md) and [Phase 9 Plan](PHASE_9_PLAN.md).

## 1. Preconditions

A release tag must point to a single immutable commit that has passed all required workflows for that exact tag:
- `CI`: the six Ubuntu/Windows × Python 3.11–3.13 core environments;
- `Python dependency audit and SBOM`: six resolved Python profiles, CycloneDX SBOMs, license metadata and strict OSV checks;
- `Build and validate Python distributions`: wheel and sdist build, metadata checks, checksums and fresh-environment installation tests;
- `Linux rootless Podman worker integration`: worker image build, non-root smoke, image SBOMs/Grype scan and real worker boundary tests; and
- `Optional real-model smoke tests`: pinned ECAPA-TDNN and AASIST-L runtime checks using generated non-human audio.

The tag push triggers these validation workflows. A pull-request result on a similar commit is not accepted as a substitute. Every workflow must report a completed success for the same tag name and exact commit SHA.

## 2. Create a draft release

1. Create and push an annotated version tag only after the candidate commit is merged to `main`. Use a leading `v` followed by the exact PEP 440 version in `pyproject.toml` (for example, `v0.2.0.dev0` or `v0.3.0rc1`). The workflow refuses to build if the tag version does not match project metadata.
2. Allow the tag-triggered CI, dependency/SBOM, package validation, Podman and optional real-model workflows to finish.
3. Open Actions → **Prepare verified draft release** → Run workflow. Supply the exact tag (including its `v` prefix).
4. The workflow checks the tag format, resolves its commit, compares the tag's PEP 440 version with `pyproject.toml`, and requires successful results from all five workflows above for that tag and SHA. If a workflow is missing, failed, still running or belongs to another commit/tag, it stops without creating a release.
5. If gates pass, it rebuilds the wheel and source distribution, downloads the six tag-specific dependency-profile artifacts (CycloneDX SBOMs, exact resolutions, package license metadata, OSV results and per-distribution embedded license-material captures), adds the six committed Ubuntu/Python 3.11 reference locks after the tag-specific workflow has verified them, bundles the profile evidence as `VOXRIGOR_PYTHON_PROFILE_EVIDENCE.zip`, and creates a focused `THIRD_PARTY_LICENSE_MATERIALS.zip` from the six license-material folders and the separately identified `manual-notices` directory. It validates the distributions with Twine, creates `SHA256SUMS` covering every release asset, and writes `BUILD_PROVENANCE.json` with tag/commit, build time, build environment and verified workflow-run references.
6. The workflow creates a **draft**, not a public release. Review the generated notes, release assets, known limitations and provenance before manually publishing it through GitHub.

The workflow does not upload to PyPI or any other package index. The GitHub-hosted `GITHUB_TOKEN` is read-only in the verification/build jobs; only the final draft-creation job receives `contents: write`. No long-lived repository secret or publishing credential is configured.

## 3. Artifact integrity and provenance

The draft release assets include:
- the wheel;
- the source distribution;
- the six-profile dependency evidence archive (`VOXRIGOR_PYTHON_PROFILE_EVIDENCE.zip`), containing SBOMs, exact dependency versions, package license metadata, OSV audit reports, the six committed Ubuntu/Python 3.11 reference version locks and per-profile embedded license-material folders;
- `THIRD_PARTY_LICENSE_MATERIALS.zip`, containing the captured license-like files and package/version/hash indexes for each profile, plus separately identified upstream notice documents (with source tag and blob hash) where an installed wheel did not embed a copy;
- `SHA256SUMS`; and
- `BUILD_PROVENANCE.json`.

The reference locks target Ubuntu Linux x86_64 / CPython 3.11; they are version pins, not wheel-hash locks or universal locks for Windows/Python 3.12/3.13. The broader CI/package matrix checks compatibility on those environments. The third-party license-material archive is a mechanical capture of files discoverable in the installed distributions, not a legal completeness assertion or redistribution permission. The provenance JSON is a build-input and workflow-evidence record, not a cryptographic signature or SLSA/in-toto attestation. Do not describe it as signed or tamper-proof. The CI upload artifacts are retained for 30 days; the draft release assets persist with the GitHub draft.

## 4. Tag protection

As of 2026-12-29, the repository has no active version-tag ruleset. Before creating any release candidate, configure two active repository tag rulesets matching `refs/tags/v*`:

1. **Authorized creation:** target `tag`, include `refs/tags/v*`, and enable the `creation` rule. Add only explicitly authorized release maintainers to this ruleset's bypass list.
2. **Permanent immutability:** target `tag`, include `refs/tags/v*`, and enable both `update` and `deletion`. Leave this ruleset's bypass list empty so even the authorized creators cannot move or delete an existing version tag.

GitHub applies multiple matching rulesets cumulatively, so separating creation permission from update/deletion protection preserves immutability while still allowing an authorized maintainer to create a new tag. See [GitHub's ruleset layering documentation](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-rulesets/about-rulesets#about-rule-layering).

The manually dispatched draft-release workflow now reads the effective repository/parent rulesets before checking tag workflow runs. It fails closed unless it finds two distinct active rulesets for the selected tag: one with the exact `refs/tags/v*` include pattern and a `creation` rule, and another with the same pattern plus `update` and `deletion`. If GitHub exposes the bypass-actor data, the verifier also rejects an empty creation allowlist or a non-empty immutability allowlist. GitHub may omit `bypass_actors` for read-only callers; a maintainer must therefore inspect both allowlists in repository Settings and confirm that only authorized maintainers can bypass the creation rule and nobody can bypass immutability.

The two importable JSON templates are:
- [Authorized version-tag creation](rulesets/version-tag-creation.json), with the repository owner account `AB772K` as the only configured creation bypass actor.
- [Immutable version tags](rulesets/version-tag-immutability.json), with an empty bypass list and both update/deletion protection.

Import both files from repository **Settings → Rules → Rulesets → New ruleset → Import a ruleset**, then save them as active. After importing, verify the creation bypass actor is the intended maintainer account and that the immutability ruleset has no bypass actors. Add other maintainers to the creation ruleset only after confirming their GitHub account IDs and approval; do not add bypass actors to the immutability ruleset.

These files are configuration templates, not active repository controls. The repository currently has no ruleset. The connected repository interface can inspect rulesets but cannot create or import them, so a repository administrator must complete this Settings action.

Never force-push or move an existing version tag. The `update` and `deletion` rules protect the ref; create a new patch/pre-release tag for corrections.

## 5. Rollback and retraction

- **Draft not yet published:** delete or edit the draft and discard the candidate assets. Correct the source and use a new tag; do not reuse a moved tag.
- **Public GitHub release:** mark the release as withdrawn/yanked in its notes and repository documentation. Keep the original tag immutable so users can audit what was released. Publish a corrected higher patch version and clearly link the replacement.
- **Package-index publication:** not enabled. Before adding it, establish trusted publishing, a scoped publishing identity, tag protection, signed provenance, package yanking/retraction instructions and a separate permissions review. A GitHub release rollback does not remove an already-downloaded package from consumers' environments.

## 6. Release policy

- Do not publish stable v1.0 while Phase 8 acceptance has unresolved license/redistribution, optional-model, documentation or independent-review gates.
- Do not call the experimental Linux worker a production or multi-tenant sandbox.
- Do not claim biometric accuracy from non-human model smoke tests.
- Do not imply Windows isolated-plugin execution is supported.
- Do not publish a stable plugin API guarantee for API 0.1.
