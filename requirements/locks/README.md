# Audited dependency reference locks

These six files pin the **third-party package versions** used for the canonical supply-chain audit environment:

- Ubuntu Linux x86_64
- CPython 3.11
- One isolated profile per file: `core`, `audio`, `speaker`, `pad-onnx`, `dev`, `example-plugin`

The baseline was captured from [main dependency/SBOM run #52160217431](https://github.com/AB772K/VoxRigor/actions/runs/52160217431). The profile workflow installs the source-built VoxRigor wheel (and the example plugin wheel where applicable) with `--no-deps`, installs the third-party versions from this lock, runs `pip check`, validates the imports/entry-point metadata, and compares the exact installed third-party package set with the committed lock before producing the SBOM and OSV report.

The `speaker` profile uses the official CPU-only PyTorch wheels (`torch==2.16.0+cpu`, `torchaudio==2.11.1+cpu`) from the PyTorch CPU index. Their other transitive dependencies are pinned in the speaker lock.

## Scope and limits

These are reference **version locks**, not wheel-hash locks. They do not lock source-built VoxRigor wheels, and they do not claim to be universal lockfiles for Windows, macOS, Python 3.12 or Python 3.13. The complete OS/Python matrix separately tests framework and package compatibility; this canonical lock set makes the six supply-chain audit profiles repeatable on the declared Ubuntu/Python 3.11 reference environment.

The SBOM, exact resolution, package-license metadata and OSV reports are retained per tag-specific workflow run and bundled into the draft release evidence archive. Treat a lock update as a reviewed supply-chain change: regenerate the profile environment, inspect the diff, review SBOM/license/advisory changes, update the lock, and require the workflow's exact-resolution comparison to pass.

Do not infer legal redistribution clearance or vulnerability-free status from a matching lock.
