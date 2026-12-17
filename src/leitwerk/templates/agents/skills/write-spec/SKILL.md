---
name: write-spec
description: >-
  Write or update the concise living specification in specs/spec.md linking all
  REQ-NNNN IDs, user flows, contracts, ADRs, and test seams.
---

# Skill: Write Living Specification

## Required Sections in `specs/spec.md`
1. **Problem and Goal** (max 10 lines)
2. **User Flows** (numbered; every flow cites its exact `REQ-NNNN` IDs)
3. **Interfaces and Data Contracts** (CLI flags, schemas, exit codes, error cases)
4. **Architecture References** (cite `ADR-NNNN` by ID; do not copy ADR prose)
5. **Test Seams and Verification Plan** (what unit, component, and holdout levels check)
6. **Non-Goals** (explicit out-of-scope items)
7. **Open Questions** (must read `None.` before the baseline freeze)

## Procedure
1. Cross-check `specs/requirements.yaml` and verify every single `REQ-NNNN` appears in at least one User Flow and Test Seam.
   *Done when:* 100% of derived requirements are mapped with zero unreferenced IDs.
2. Verify terminology against `specs/glossary.yaml` and style rules (plain English ~80% ASD-STE100, zero em-dashes).
3. Run `leitwerk validate`.
   *Done when:* validation exits 0 and `## Open Questions` is empty.

## Red Flags
- Duplicating full ADR rationale inside `specs/spec.md`.
- Leaving unresolved TBDs or open questions while claiming spec completion.

<!-- leitwerk:project-begin -->
<!-- leitwerk:project-end -->
