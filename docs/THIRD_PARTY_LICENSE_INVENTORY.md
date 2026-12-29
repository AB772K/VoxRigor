# Third-party license and redistribution review register

**Inventory date:** 2026-12-29  
**Initial inventory evidence:** [Python dependency audit and SBOM run #52160217431](https://github.com/AB772K/VoxRigor/actions/runs/52160217431)  
**Latest locked-profile verification:** [six-profile dependency SBOM/OSV run #52289100496](https://github.com/AB772K/VoxRigor/actions/runs/52289100496), on implementation/dependency baseline `93fe4d96ea329824ad25804ba1c72b712f05eecf`.  
**Conditional human assessment:** [Copyright, Licensing and Redistribution Review (2026-12-29)](LICENSE_REVIEW_2026-12-29.md).  
**Status:** Conditional assessment received; item-level third-party verification and redistribution review remain **open**.

## Purpose and limits

A reviewer-prepared assessment was supplied to the project owner on 2026-12-29. It found Apache-2.0 appropriate for VoxRigor's original project materials and gave **conditional approval** for the intended distribution model. The report expressly leaves dependency notices, native components, optional model artifacts, datasets, third-party plugins and worker-image licensing for item-level verification. See the [recorded assessment](LICENSE_REVIEW_2026-12-29.md). The copy received did not identify the reviewer by name or qualifications, or enumerate the exact artifact revisions inspected; those details are not inferred here. This report is not blanket permission to redistribute third-party materials.



This register summarizes the `pip-licenses` metadata collected from six isolated installation profiles: `core`, `audio`, `speaker`, `pad-onnx`, `dev` and `example-plugin`. The artifacts contain 176 profile-to-distribution records covering 71 unique distributions. Versions and license metadata below describe those exact CI environments at scan time.

The metadata is not a substitute for reading the license text actually shipped with each wheel or source distribution. License names may be non-SPDX labels, composite expressions or full license text. They do not establish that all bundled native libraries, notices, model weights, datasets or redistribution conditions have been identified. No item in this document should be read as legal clearance.\n\n### Embedded Python distribution license-material capture\n\nPR preparation now adds `scripts/collect_distribution_licenses.py`, which inspects each isolated installed profile and copies license-like files listed by the distribution metadata or discoverable by license/notice filename and directory into a package/version-preserving folder. The collector writes an `index.json` with distribution name/version, license metadata, source and archive paths, byte counts and SHA-256 hashes. The supply-chain workflow will retain that folder with each profile artifact, and the draft-release workflow will bundle all six profiles into `THIRD_PARTY_LICENSE_MATERIALS.zip` alongside the existing profile-evidence archive.\n\nThis is a capture aid, not a license interpretation or completeness guarantee. It does not prove that every bundled native library notice was found, does not inspect every source distribution, and does not grant permission to redistribute model files, datasets, plugins, or operating-system packages. The new capture workflow must pass CI and a six-profile tag-specific run before its output can be cited as release evidence.

The six CycloneDX SBOMs, exact resolutions, `pip-licenses` JSON and OSV reports are retained by the linked workflows. The later locked-profile verification confirmed the committed six reference locks against the exact installed third-party package sets; it did not provide legal review or redistribution approval. The scan returned no OSV advisory for the exact third-party versions queried at that time; this is not a guarantee against vulnerabilities discovered later.

## Python distribution inventory

| Distribution | Resolved version(s) | License metadata reported by pip-licenses | Profiles |
|---|---|---|---|
| annotated-doc | 0.0.7 | MIT | audio, core, dev, example-plugin, pad-onnx, speaker |
| annotated-types | 0.8.0 | MIT | audio, core, dev, example-plugin, pad-onnx, speaker |
| anyio | 4.16.0 | MIT | pad-onnx, speaker |
| attrs | 26.1.0 | MIT | dev |
| certifi | 2026.11.20 | MPL-2.0; Mozilla Public License 2.0 (MPL 2.0) | pad-onnx, speaker |
| cffi | 2.1.1 | MIT-0 | audio, dev, pad-onnx, speaker |
| charset-normalizer | 3.5.3 | MIT | speaker |
| click | 8.5.1 | BSD-3-Clause | pad-onnx, speaker |
| cloudpickle | 3.1.3 | BSD-3-Clause | speaker |
| coverage | 7.18.1 | Apache-2.0 | dev |
| filelock | 4.6.1; 4.7.0 | MIT | pad-onnx, speaker |
| flatbuffers | 26.12.11 | Apache 2.0 | pad-onnx |
| fsspec | 2026.9.0 | BSD-3-Clause | pad-onnx, speaker |
| h11 | 0.16.0 | MIT; MIT License | pad-onnx, speaker |
| hf-xet | 1.8.2 | Apache-2.0 | pad-onnx, speaker |
| httpcore | 1.0.9 | BSD-3-Clause | pad-onnx, speaker |
| httpx | 0.29.0 | BSD-3-Clause | pad-onnx, speaker |
| huggingface_hub | 1.33.0 | Apache Software License; Apache-2.0 | pad-onnx, speaker |
| HyperPyYAML | 1.2.3 | Apache Software License | speaker |
| idna | 3.22 | BSD-3-Clause | pad-onnx, speaker |
| iniconfig | 2.3.1 | MIT | dev |
| Jinja2 | 3.1.6 | BSD License | speaker |
| joblib | 1.6.0 | BSD-3-Clause | speaker |
| jsonschema | 4.26.0 | MIT | dev |
| jsonschema-specifications | 2025.9.1 | MIT | dev |
| librt | 0.17.0 | MIT | dev |
| markdown-it-py | 4.4.0 | MIT License | audio, core, dev, example-plugin, pad-onnx, speaker |
| MarkupSafe | 3.0.3 | BSD-3-Clause | speaker |
| mdurl | 0.1.2 | MIT License | audio, core, dev, example-plugin, pad-onnx, speaker |
| mpmath | 1.3.0 | BSD; BSD License | speaker |
| mypy | 1.20.2 | MIT | dev |
| mypy_extensions | 1.2.0 | MIT | dev |
| networkx | 3.6.1 | BSD-3-Clause | speaker |
| numpy | 2.3.5 | BSD License (full notice and bundled-component text are present in the metadata) | audio, dev, pad-onnx, speaker |
| onnxruntime | 1.32.0 | MIT License | pad-onnx |
| packaging | 26.4 | Apache-2.0 OR BSD-2-Clause | dev, pad-onnx, speaker |
| pathspec | 1.1.1 | Mozilla Public License 2.0 (MPL 2.0) | dev |
| pip | 26.3.1 | MIT | audio, core, dev, example-plugin, pad-onnx, speaker |
| pluggy | 1.7.0 | MIT; MIT License | dev |
| protobuf | 7.37.1 | BSD-3-Clause | pad-onnx |
| pycparser | 3.12 | BSD-3-Clause | audio, dev, pad-onnx, speaker |
| pydantic | 2.14.4 | MIT | audio, core, dev, example-plugin, pad-onnx, speaker |
| pydantic_core | 2.50.5 | MIT | audio, core, dev, example-plugin, pad-onnx, speaker |
| Pygments | 2.21.1 | BSD-2-Clause | audio, core, dev, example-plugin, pad-onnx, speaker |
| pytest | 9.2.0 | MIT | dev |
| pytest-cov | 7.1.0 | MIT | dev |
| PyYAML | 6.0.5 | MIT; MIT License | pad-onnx, speaker |
| referencing | 0.37.0 | MIT | dev |
| requests | 2.34.2 | Apache Software License; Apache-2.0 | speaker |
| rich | 15.0.0 | MIT; MIT License | audio, core, dev, example-plugin, pad-onnx, speaker |
| rpds-py | 2026.9.1 | MIT | dev |
| ruamel.yaml | 0.18.17 | MIT; MIT License | speaker |
| ruamel.yaml.clib | 0.2.15 | MIT; MIT License | speaker |
| ruff | 0.17.8 | MIT | dev |
| scipy | 1.17.1 | BSD License (full notice and bundled-component text are present in the metadata) | audio, dev, pad-onnx, speaker |
| sentencepiece | 0.2.3 | Apache-2.0 | speaker |
| setuptools | 84.2.1 | MIT | audio, core, dev, example-plugin, pad-onnx, speaker |
| shellingham | 1.5.4 | ISC License; ISC License (ISCL) | audio, core, dev, example-plugin, pad-onnx, speaker |
| soundfile | 0.14.0 | BSD 3-Clause License; BSD License | audio, dev, pad-onnx, speaker |
| speechbrain | 1.1.2 | Apache Software License; Apache-2.0 | speaker |
| sympy | 1.14.0 | BSD; BSD License | speaker |
| torch | 2.16.0+cpu | Apache-2.0 AND Apache-2.0 WITH LLVM-exception AND BSD-2-Clause AND BSD-3-Clause AND BSL-1.0 AND ISC AND MIT AND Zlib | speaker |
| torchaudio | 2.11.1+cpu | BSD License | speaker |
| tqdm | 4.70.2 | MPL-2.0 AND MIT | pad-onnx, speaker |
| typer | 0.30.1 | MIT | audio, core, dev, example-plugin, pad-onnx, speaker |
| typing-inspection | 0.4.5 | MIT | audio, core, dev, example-plugin, pad-onnx, speaker |
| typing_extensions | 4.16.0 | PSF-2.0 | audio, core, dev, example-plugin, pad-onnx, speaker |
| urllib3 | 2.8.1 | MIT | speaker |
| voxrigor | 0.2.0.dev0 | Apache-2.0 (first-party project distribution) | audio, core, dev, example-plugin, pad-onnx, speaker |
| voxrigor-demo-voice-plugin | 0.1.0 | Apache-2.0 (first-party example distribution) | example-plugin |
| wheel | 0.48.0 | MIT | dev |

## Priority human review items

| Area | Evidence captured | Required human review | Status |
|---|---|---|---|
| All Python distributions | Exact versions, CycloneDX components, resolved package lists and package-license metadata for six profiles | Compare package metadata with the exact license files and copyright notices shipped in each wheel/sdist; verify attribution, notice placement, source/binary redistribution and any exceptions. | Pending |
| NumPy native components | The captured `numpy-2.3.5.dist-info/LICENSE.txt` (47,768 bytes; SHA-256 `2046a3130e50b11c01659b3a0d963e6ae0b7436ff8e89cbcfd9e87bc6112d595`) includes notice text for LAPACK-lite, OpenBLAS, LAPACK and GCC libgfortran. The component entries identify BSD-3-Clause, BSD-3-Clause-Open-MPI and GPL-3.0-or-later WITH GCC Runtime Library Exception 3.1. Other NumPy license files were captured separately. | Confirm the exact installed wheel's `numpy.libs` contents and which referenced components are actually shipped; verify attribution and binary/source redistribution obligations, and the applicability and compliance conditions of the libgfortran GCC Runtime Library Exception. | Pending |
| SciPy native components | The captured `scipy-1.17.1.dist-info/LICENSE.txt` (46,838 bytes; SHA-256 `4daf14e37432e7026165979ecb7a39930707a3e89bef4876cfaf9dad36ed364a`) includes OpenBLAS/LAPACK, GCC libgfortran and libquadmath component entries; the latter is labelled LGPL-2.1-or-later. The notice includes the GCC Runtime Library Exception 3.1 text and additional third-party license texts. | Confirm exact wheel contents and which component entries apply to binaries actually shipped. Review libquadmath linking/redistribution conditions and the exact libgfortran exception scope; preserve all required notices. | Pending |
| PyTorch and TorchAudio | The installed `torch 2.16.0+cpu` distribution has a composite expression (`Apache-2.0 AND Apache-2.0 WITH LLVM-exception AND BSD-2-Clause AND BSD-3-Clause AND BSL-1.0 AND ISC AND MIT AND Zlib`) and 60 captured license/notice files. Its top-level LICENSE SHA-256 is `bd018feef8825e88181c84eb7e3aa4eafb8f08a20d9fd6ef948569610c4a3e43`. `torchaudio 2.11.1+cpu` has a captured BSD-2-Clause LICENSE (SHA-256 `93a58861a858cc108e6b6b833e08e76e8b2a66339e4a8007c8a5a8c1ff9c40d6`). | Map PyTorch's captured third-party license set to components actually present in the CPU wheel (the notice tree names some components whose relevance to this CPU build must be established); verify bundled native/runtime terms and notice obligations. Keep TorchAudio's exact BSD-2-Clause text with any redistribution. | Pending |
| MPL and composite-license packages | Certifi and pathspec report MPL-2.0; tqdm reports MPL-2.0 AND MIT; packaging reports Apache-2.0 OR BSD-2-Clause. | Verify exact source/binary license texts, attribution and any source-disclosure obligations triggered by modifications or redistribution. | Pending |
| Optional models and checkpoints | Pinned ECAPA-TDNN and AASIST-L revisions and model-card metadata are recorded in [Third-Party Models](THIRD_PARTY_MODELS.md). | Confirm exact upstream repository notices, model/checkpoint terms, upstream source/subcomponent licenses, model weights' redistribution permissions and runtime terms. Smoke tests do not establish redistribution rights. | Pending |
| Datasets | Candidate dataset terms and access restrictions are listed in [Dataset and Model Policy](DATASET_AND_MODEL_POLICY.md); the repository does not bundle benchmark datasets. | Verify the exact dataset releases and signed/click-through terms used by any published example or study. Do not infer redistribution permission from a public download. | Pending |
| Worker base image | Exact image digest, OCI SBOMs, OS package inventory and Grype output are recorded in [Supply-Chain Review](SUPPLY_CHAIN_REVIEW.md). | Verify the exact Python/Alpine base-image license and OS package notices and confirm how those notices are provided with any redistributed worker image. | Pending |
| GitHub Actions | Workflows use pinned full-SHA first-party actions and the workflow permission review is recorded in Phase 8 docs. | Review each action's source and inputs, transitive action dependencies, notices and any new action permissions before release. | Pending |

## Review record

A conditional assessment is now recorded in [LICENSE_REVIEW_2026-12-29.md](LICENSE_REVIEW_2026-12-29.md). It supports Apache-2.0 in principle for original VoxRigor materials, but it does not close the third-party conditions listed above. The supplied copy did not include the reviewer's identity, qualifications or exact artifact revisions, and this register does not invent those details. For each item, retain:
- reviewer and review date;
- exact package/wheel/source/checkpoint/image revision reviewed;
- license text and notice locations;
- required attribution/notice/source-offer actions;
- commercial/research redistribution scope;
- any incompatibility, exception or permission request; and
- approval decision and evidence link.

Keep the Phase 8 acceptance item unchecked until the remaining third-party conditions have been checked against the exact materials and the required notices, permissions and source obligations are documented. The conditional assessment is meaningful review evidence, but it is not unconditional legal advice or complete redistribution clearance.


## Machine-capture result (2026-12-29)

The six-profile capture completed successfully in [Python dependency audit and SBOM run #52479840755](https://github.com/AB772K/VoxRigor/actions/runs/52479840755), on candidate commit `2344f16b64e829509be0e6c85ee7f2dc43ae33f3`. The run retained a separate artifact for each profile. Inspection of all six `index.json` files and archives produced the following results:

| Profile | Third-party distributions | With captured files | Captured files |
|---|---:|---:|---:|
| `core` | 14 | 14 | 66 |
| `audio` | 19 | 19 | 80 |
| `speaker` | 50 | 49 | 171 |
| `pad-onnx` | 36 | 36 | 97 |
| `dev` | 36 | 36 | 101 |
| `example-plugin` | 14 | 14 | 66 |
| **Total profile records/files** | **169** | **168** | **581** |

The sole distribution without an **embedded** notice file is `sentencepiece 0.2.3` in the `speaker` profile. The installed distribution metadata reports the SPDX expression `Apache-2.0` but no `License` text. The exact upstream `v0.2.3` tag's `python/pyproject.toml` declares version `0.2.3` and `Apache-2.0`; its `LICENSE` file is preserved separately at [`docs/third_party_notices/sentencepiece-0.2.3/LICENSE`](third_party_notices/sentencepiece-0.2.3/LICENSE), with source tag and blob SHA in the adjacent README. The [PyPI 0.2.3 release page](https://pypi.org/project/sentencepiece/0.2.3/) lists Apache-2.0 but reports no provenance metadata for the release artifacts. Therefore the upstream license copy supplements the evidence but does not prove that the exact binary wheel was built from that tag or that all native-component notices are covered. Keep the exact-wheel/source relationship and any bundled component notices in the qualified human review.

Archive inspection confirmed that the tightened collector did not include `.py`, `.pyc` or `__pycache__` entries. The collector captures named license/notice documents and text-like documents under `*.dist-info/licenses`; it is not a guarantee that every native component notice is present. It does not cover source-distribution differences, external checkpoints, datasets, plugins or the worker image's OS packages, and it grants no redistribution permission.

The machine-capture engineering item can be considered complete. Keep the separate human licensing and redistribution acceptance item open until all remaining conditions are resolved by the reviewer.


## Exact bundled-notice evidence from the six-profile capture

The hashes and component entries below were read from the captured installed-distribution files retained by [six-profile supply-chain run #52479840755](https://github.com/AB772K/VoxRigor/actions/runs/52479840755). They identify the notice documents that a reviewer can inspect and compare to the exact binary contents; they are not a substitute for binary component mapping or legal review.

- **NumPy 2.3.5:** `numpy-2.3.5.dist-info/LICENSE.txt` — SHA-256 `2046a3130e50b11c01659b3a0d963e6ae0b7436ff8e89cbcfd9e87bc6112d595`. Its bundled-component section names OpenBLAS, LAPACK and libgfortran, and includes the GCC Runtime Library Exception 3.1 text. NumPy's capture also retains additional package license files for `numpy.random` and masked-array components.
- **SciPy 1.17.1:** `scipy-1.17.1.dist-info/LICENSE.txt` — SHA-256 `4daf14e37432e7026165979ecb7a39930707a3e89bef4876cfaf9dad36ed364a`. Its component section names OpenBLAS/LAPACK, libgfortran and libquadmath (LGPL-2.1-or-later). The file includes the referenced GCC Runtime Library Exception text and warns that inclusion of license texts does not necessarily imply their conditions apply to the present binary; the reviewer must map entries to the shipped wheel contents.
- **PyTorch 2.16.0+cpu:** 60 license/notice files were captured under `torch-2.16.0+cpu.dist-info/licenses/`. The capture is substantial but is not itself proof that each named third-party component is compiled into the CPU wheel. Verify exact binaries and retain all applicable notices.
- **TorchAudio 2.11.1+cpu:** `torchaudio-2.11.1+cpu.dist-info/licenses/LICENSE` — BSD 2-Clause text, SHA-256 `93a58861a858cc108e6b6b833e08e76e8b2a66339e4a8007c8a5a8c1ff9c40d6`.

The profile artifact ZIPs retain the full path-preserving files and `index.json` manifests with sizes and hashes. Keep all rows above **Pending** until a qualified reviewer has checked the exact locked binaries, native components and redistribution model.
