---
name: triage-defect
description: >-
  Classify every incoming defect or user bug report into duplicate, user-error,
  bugfix against an existing REQ-ID, or requirement change before any fix starts.
---

# Skill: Triage Defect

## Procedure
1. Reproduce the report strictly from the stated inputs and commands.
   *Done when:* actual behavior is confirmed or marked non-reproducible with exact evidence.
2. Check existing open and closed issues for duplicates.
3. Compare observed behavior against `specs/hlr.yaml`, `specs/requirements.yaml`, `specs/adr/`, and `specs/spec.md`.
4. Assign exactly one verdict:
   - `duplicate`: cite the canonical issue number.
   - `user-error`: cite the exact spec/CLI rule and propose clearer error wording if confusing.
   - `bugfix`: cite the exact violated `REQ-NNNN` and define a minimal regression test.
   - `req-change`: behavior matches current spec, or spec is silent. The contract is wrong, not the code: open a proposal with `leitwerk proposal new --from N` (N is the defect issue) and open no fix ticket. Accepting it triggers a new baseline.
   *Done when:* verdict, linked IDs, and next action are unambiguous.

## Guardrails
- Never convert a requirement change into a silent bugfix.
- Hand off every confirmed `bugfix` or `req-change` directly to `escape-analysis`.

## Red Flags (stop and correct)
- Triaging without reproducing or checking the exact `REQ-NNNN`.
- Proposing a code patch when `specs/` does not define the expected behavior.

## Output
Emit JSON conforming to `schema.json` in this skill directory.

<!-- leitwerk:project-begin -->
<!-- leitwerk:project-end -->
