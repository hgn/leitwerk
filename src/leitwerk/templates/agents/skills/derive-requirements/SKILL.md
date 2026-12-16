---
name: derive-requirements
description: >-
  Derive atomic, measurable requirements in specs/requirements.yaml with valid
  HLR parent_id links from grilling outcomes, glossary, and ADRs.
---

# Skill: Derive Atomic Requirements

## Inputs
- `specs/hlr.yaml`, `specs/glossary.yaml`, `specs/adr/*.md`, settled grilling answers.
- `discovery/events.yaml` and the accepted change packages, when they exist.

## Procedure
1. Map every `HLR-NNNN` in `specs/hlr.yaml` to one or more atomic `REQ-NNNN` statements.
   *Done when:* 100% of HLRs have at least one derived requirement and zero orphan `parent_id` values exist.
2. Enforce all 5 quality rules per requirement:
   - **Atomic:** one mandatory behavior per ID (split compound "and" statements).
   - **Measurable:** exact criterion with numbers for performance, limits, or formats.
   - **Glossary-clean:** use only approved terms in `specs/glossary.yaml`; zero `forbidden_aliases`.
   - **Assigned level:** set `verification` to `unit`, `component`, or `acceptance`.
   - **Immutable HLR:** never edit `specs/hlr.yaml`; emit `HALT` on any HLR conflict.
3. Run `leitwerk validate`.
   *Done when:* schema, parent links, and glossary checks exit 0.

## Format (`specs/requirements.yaml`)
```yaml
requirements:
  - id: REQ-0001
    parent_id: HLR-0001
    title: <short title>
    statement: <single mandatory statement>
    verification: unit | component | acceptance
    criterion: <measurable pass criterion>
    domain_ref: [CMD-<name>, EVT-<name>]   # optional: origin in discovery/events.yaml
```
Set `domain_ref` whenever the REQ implements a command or reacts to an event of the model. A REQ without a domain origin is a hint, not an error.

## Red Flags
- Using vague words ("fast", "clean", "intuitive") without a measurable pass criterion.
- Combining two testable behaviors under one `REQ-NNNN`.

<!-- leitwerk:project-begin -->
<!-- leitwerk:project-end -->
