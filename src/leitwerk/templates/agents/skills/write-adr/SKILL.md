---
name: write-adr
description: >-
  Record a settled architecture, stack, or interface decision as an immutable
  ADR in specs/adr/NNNN-short-slug.md.
---

# Skill: Write an Architecture Decision Record

## Rules
1. Filename: `specs/adr/NNNN-short-slug.md` (next 4-digit sequence, hyphens only, max 60 lines).
2. Immutability: never edit any ADR with `status: accepted`. Supersede it with a new ADR referencing `supersedes: ADR-NNNN`.
3. State concrete rejected alternatives and measurable consequences (no vague pros/cons).

## Template
```markdown
---
id: ADR-NNNN
status: proposed # proposed | accepted | superseded
date: YYYY-MM-DD
supersedes: null
---

# ADR-NNNN: <Title>

## Context
<2 to 4 short sentences stating the technical constraint or trade-off.>

## Decision
<Clear, testable imperative choice.>

## Rejected Alternatives
- <Option>: <concrete reason for rejection>

## Consequences
- <Impact on code boundaries, tests, or operations>
```

## Completion Criterion
- `leitwerk validate` passes with 0 errors.

## Red Flags
- Editing an `accepted` ADR in place.
- Exceeding 60 lines or hiding two unrelated decisions in one ADR.

<!-- leitwerk:project-begin -->
<!-- leitwerk:project-end -->
