# Copyright, Licensing and Redistribution Review

**Project:** VoxRigor  
**Repository:** https://github.com/AB772K/VoxRigor  
**Project owner:** AB772K  
**Project license:** Apache License 2.0  
**Review date:** 29 December 2026  
**Review type:** Repository-based licensing and redistribution assessment  
**Decision:** Conditional approval

## Record context

This file records the assessment text supplied to the project owner on 29 December 2026. The supplied copy did not include the reviewer's name, professional qualifications, contact details, signature, or a list of exact artifact revisions inspected. Those attribution details are therefore not inferred or invented here. They may be added with the reviewer's consent.

The decision is **conditional approval**, not unconditional legal clearance or blanket permission to redistribute every optional component. The reviewer explicitly left third-party verification outstanding. The Phase 8 acceptance item remains open until the listed conditions are checked against the exact materials VoxRigor intends to redistribute.

---

## 1. Component Inclusion and Distribution

The original VoxRigor source code, documentation, scripts, and project-authored materials may be included, modified, and distributed under Apache-2.0, subject to its conditions.

The following components have been identified:

| Component | Distribution status |
|---|---|
| Original VoxRigor source | Approved |
| Project documentation | Approved, subject to third-party content notices |
| Core Python dependencies | Conditional on license notices |
| Audio dependencies | Conditional on license notices |
| Speaker verification integration | Conditional on upstream terms |
| Anti-spoofing integration | Conditional on upstream terms |
| Pretrained model artifacts | Individual verification required |
| External datasets | Individual verification required |
| Third-party plugins | Individual verification required |
| Podman worker image | Conditional on component notices |

## 2. Copyright Notices and Attribution

The project must retain its Apache-2.0 license and applicable copyright notices.

Required project copyright notice:

`Copyright 2026 AB772K.`

Redistributions must include the Apache-2.0 license, preserve applicable upstream copyright and attribution notices, identify modified files, and reproduce applicable NOTICE information.

Third-party model attribution must be retained, including:

- ECAPA-TDNN: SpeechBrain and the documented VoxCeleb model source.
- AASIST-L: Original AASIST implementation by Clova AI.

Third-party dependency notices must also be retained. A consolidated `THIRD_PARTY_LICENSES` or equivalent directory is recommended.

## 3. Source-Disclosure Obligations

Apache-2.0 does not generally require disclosure of modified project source code.

Nevertheless, certain dependencies impose additional requirements.

- MPL-2.0: Applicable source-disclosure obligations for distributed modified covered files.
- LGPL: Applicable library redistribution, relinking, and source-access requirements.
- GPL with GCC Runtime Library Exception: Verify the exact exception and its applicability.
- MIT/BSD/ISC: Preserve copyright and license notices.
- Apache-2.0: Preserve license and applicable attribution notices.

These obligations apply to the relevant components and do not automatically relicense the entire VoxRigor project.

## 4. Components Requiring Separate Permission

The following require individual verification:

1. Pretrained ECAPA-TDNN and AASIST-L artifacts.
2. External datasets and their access agreements.
3. Bundled native libraries in NumPy, SciPy, PyTorch, and TorchAudio.
4. Third-party plugins and independently developed extensions.
5. Podman worker images and their operating-system packages.
6. Any externally sourced material not covered by a verified redistribution license.

Separate permission is necessary where the applicable license does not grant the intended rights.

## 5. Apache-2.0 Compatibility

The intended Apache-2.0 distribution model is compatible in principle with the original VoxRigor code and its documented permissively licensed dependencies.

The use of MIT, BSD, ISC, and Apache-2.0 dependencies does not generally prevent Apache-2.0 distribution.

MPL, LGPL, native binary components, pretrained models, datasets, and independently licensed plugins require their respective conditions to be satisfied.

The project must not claim exclusive ownership of third-party materials.

## 6. Project Owner Approval

The project owner has stated that they have reviewed and approved the repository contents for the intended project distribution.

This approval is acknowledged for project-authored materials to the extent of the owner's actual copyright and authorization.

It does not replace permissions or obligations belonging to independent third-party copyright holders.

## 7. Final Decision

**DECISION: CONDITIONAL APPROVAL**

The VoxRigor project is approved in principle for distribution under Apache License 2.0.

Original project code and documentation may be distributed under that license, subject to applicable third-party content restrictions.

The remaining conditions are:

- Complete human verification of dependency license texts and notices.
- Confirm redistribution rights for model artifacts.
- Verify native-library and LGPL-related obligations.
- Confirm dataset permissions before distributing datasets.
- Verify third-party plugin and worker-image licensing.

No requirement has been identified to abandon the Apache-2.0 project license.

This review does not constitute legal advice, a legal opinion, or independent verification of copyright ownership.

**Final conclusion:** Apache-2.0 is an appropriate and compatible licensing model for VoxRigor, provided that the outstanding third-party licensing conditions are resolved before distributing affected materials.

**Review status:** Conditional approval; third-party verification outstanding.
