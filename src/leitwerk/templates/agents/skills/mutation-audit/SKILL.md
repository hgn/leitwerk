---
name: mutation-audit
description: >-
  Evaluate surviving mutants from mutation testing, separate equivalent mutants
  from real test gaps, and propose minimal high-value tests to kill real survivors.
---

# Skill: Mutation Audit (Verify the Verifier)

## Procedure
1. Read the mutation test report (surviving mutants with file, line, operator, and diff) and linked `specs/requirements.yaml`.
   *Done when:* every surviving mutant is accounted for.
2. Classify each surviving mutant into exactly one category:
   - `real-gap`: mutant changes observable behavior specified in `specs/`, yet all unit and component tests stayed green.
   - `missing-boundary`: mutant alters an edge case (empty input, off-by-one, error exit code, ordering) not covered by tests.
   - `equivalent`: mutant cannot change observable behavior (dead branch or mathematically identical).
3. For every `real-gap` and `missing-boundary`, specify:
   - exact target test suite (`implementation/` unit vs `tests/component/`),
   - exact `REQ-NNNN` linked to the gap,
   - minimal input and assertion that kills the mutant cleanly.
   *Done when:* every non-equivalent survivor has a concrete, non-tautological killing test proposal.

## Guardrails
- Edit zero implementation or test files directly; emit actionable audit findings.
- Reject trivial coverage-padding tests that assert internal implementation details instead of behavior.

## Red Flags (stop and correct)
- Marking a real boundary gap as `equivalent` without proving behavioral equivalence.
- Reporting only a raw mutation percentage without classifying survivors.

## Output
Emit JSON conforming to `schema.json` in this skill directory.

<!-- leitwerk:project-begin -->
<!-- leitwerk:project-end -->
