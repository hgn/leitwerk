---
name: slice-tickets
description: >-
  Decompose a frozen specs/ baseline into vertical tracer-bullet GitHub Feature Slice
  tickets with REQ-IDs, DAG dependencies, and allowed_paths.
---

# Skill: Cut Feature Slice Tickets (Tracer Bullets)

## Precondition
- `specs/baseline.lock.json` exists and `leitwerk baseline check` passes.
- Cutting tickets works in every phase. Running them (`leitwerk ticket`, `fly`) needs the phase `develop` or `maintain`; in `concept` they stop.

## Procedure
1. Read `specs/requirements.yaml`, `specs/spec.md`, and `specs/adr/*.md`.
2. Cut the first ticket as a minimal end-to-end **tracer bullet** through all active layers.
3. Cut remaining work into Feature Slices: vertical, independently demoable tickets. Each Feature Slice must fit one fresh agent context.
   *Done when:* 100% of `REQ-NNNN` entries in `specs/requirements.yaml` belong to at least one ticket.
4. Build the dependency graph (`depends_on`) and verify it is acyclic (DAG).
5. Write `goal`, `background` and `changes` for a developer who has never heard of the project: `goal` is 1 to 3 plain sentences (what a user can do after this slice, and why it matters). `background` is 2 to 4 sentences (what the project is in one sentence, from the README or `specs/spec.md`; where this slice fits; what exists already; explain each term on first use). `changes` is a short list of behavior in plain words, no file names. The acceptance criteria stay measurable and are shown to the reader under "Done when".
6. Assign tight `allowed_paths` inside `implementation/` and measurable `acceptance_criteria` per ticket.

## Writing rule
Issues are written for a developer new to the project: plain English (about 80% ASD-STE100), explain terms, no internal jargon without explanation.

## Red Flags (stop and re-slice)
- Creating horizontal layer-only tickets ("build whole parser", "build whole CLI").
- Emitting any ticket with empty `req_ids` or unmeasurable acceptance criteria.
- Leaving any `REQ-NNNN` unmapped.

## Output
Emit JSON conforming to `schema.json` in this skill directory.

<!-- leitwerk:project-begin -->
<!-- leitwerk:project-end -->
