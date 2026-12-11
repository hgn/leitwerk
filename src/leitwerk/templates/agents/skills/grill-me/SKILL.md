---
name: grill-me
description: >-
  Grill the human relentlessly down every branch of the design tree, one
  question at a time with recommendations, before writing glossary, ADRs, or specs.
---

# Skill: Relentless Grilling Before Specification

## Mandatory Design-Tree Branches (resolve all 9)
1. Purpose, target users, and explicit non-goals
2. Domain terms and one-to-one definitions (`specs/glossary.yaml`)
3. Data models, file formats, and external interfaces
4. Error paths, invalid inputs, and boundary cases
5. Quality targets (speed, determinism, platforms, security) with measurable numbers
6. Architecture and technology choices (`specs/adr/`)
7. Test strategy: what each level verifies and where test seams sit
8. Packaging, installation, and operations
9. Open risks

## Procedure
1. Read `specs/hlr.yaml` and existing files in `specs/`. Look up any verifiable fact in the filesystem or tools instead of asking the human.
2. Walk each unresolved branch **one question at a time**, resolving dependencies in order. Always provide your concrete recommended answer.
   *Done when:* the human has answered every branch and explicitly confirmed shared understanding.
3. **Keep the same context:** immediately convert settled decisions into `specs/glossary.yaml`, `specs/adr/`, `specs/requirements.yaml`, and `specs/spec.md`.

## Red Flags (stop and correct)
- Asking five unrelated questions in one wall of text.
- Guessing a product decision instead of putting it to the human.
- Acting or writing specs before the human confirms shared understanding.

<!-- leitwerk:project-begin -->
<!-- leitwerk:project-end -->
