---
name: escape-analysis
description: >-
  Perform root-cause escape analysis for every post-integration defect, require
  an implementation regression test, and change shared factory rules only on a proven
  process or harness gap.
---

# Skill: Escape Analysis and Targeted Double Fix

Every escaped defect gets an implementation regression test and root-cause analysis.
Change the shared factory only when analysis proves a reusable process or harness gap.

## Procedure
1. Read the triage verdict and reproduction evidence.
2. Assign exactly one primary escape cause:
   - `requirement`: missing, ambiguous, or conflicting spec
   - `test`: gap in unit, component, or holdout suite
   - `harness`: validator, ratchet, linter, path guard, or skill contract missed it
   - `implementation`: both implementer and second-model reviewer missed it
3. Update `.leitwerk/registry/error-classes.yaml`:
   - Matching class (`EC-NNNN`): increment `occurrences` and tighten its guard if shared.
   - New class: add one minimal `EC-NNNN` record.
4. Specify concrete actions:
   - **Implementation fix (always):** bugfix ticket with a regression test linked to `REQ-ID`, or a baseline change proposal.
   - **Factory fix (only on shared gap):** executable validator, test pattern, or pruned rule via `rule-hygiene`. If the defect is project-specific, record `factory-fix: not-applicable` with a one-line reason instead of adding bloat.
5. Verify any new shared rule against future PR Execution Journals and acceptance rates.
6. Append one brief entry to `.leitwerk/registry/experiments.yaml` and run `leitwerk validate`.
   *Done when:* both registries validate cleanly and implementation plus factory decisions are concrete.

## Red Flags
- Closing a defect without an implementation regression test.
- Adding a project-specific prose rule to the shared factory when an implementation test suffices.
- Appending a prose rule when a deterministic check in `validate.py` could catch the class.

<!-- leitwerk:project-begin -->
<!-- leitwerk:project-end -->
