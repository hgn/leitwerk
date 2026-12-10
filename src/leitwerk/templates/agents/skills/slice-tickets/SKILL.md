---
name: slice-tickets
description: >-
  Decompose a frozen specs/ baseline into vertical tracer-bullet GitHub Feature Slice
  tickets with REQ-IDs, DAG dependencies, and allowed_paths.
---

# Skill: Cut Feature Slice Tickets (Tracer Bullets)

## Precondition
- `specs/baseline.lock.json` exists and `leitwerk gate ticket` passes.

## Procedure
1. Read `specs/requirements.yaml`, `specs/spec.md`, and `specs/adr/*.md`.
2. Cut the first ticket as a minimal end-to-end **tracer bullet** through all active layers.
3. Cut remaining work into Feature Slices: vertical, independently demoable tickets. Each Feature Slice must fit one fresh agent context.
   *Done when:* 100% of `REQ-NNNN` entries in `specs/requirements.yaml` belong to at least one ticket.
4. Build the dependency graph (`depends_on`) and verify it is acyclic (DAG).
5. Assign tight `allowed_paths` inside `implementation/` and measurable `acceptance_criteria` per ticket.

## Red Flags (stop and re-slice)
- Creating horizontal layer-only tickets ("build whole parser", "build whole CLI").
- Emitting any ticket with empty `req_ids` or unmeasurable acceptance criteria.
- Leaving any `REQ-NNNN` unmapped.

## Output
Emit JSON conforming to `schema.json` in this skill directory.
