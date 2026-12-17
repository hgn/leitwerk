---
description: Review depth, finding severities, and the merge gate for reviews.
---

# Review Depth Rule

## Input classes
- **Realistic input:** input a user writes by hand or a mainstream tool generates, everything
  shown in `specs/` examples, and the common syntax of the input format. The full contract
  applies: correct data, verdict, exit codes, and precise diagnostics (file, line, message).
- **Exotic input:** valid but rare format features, for example unusual Unicode whitespace,
  rare combinations of escapes, tags, anchors or comments, and pathological sizes or nesting.
  Only the safety guarantees apply: no crash or panic, no hang, deterministic output, no
  silently wrong verdict (gate result, coverage, exit code), no write outside the workspace.
  Imprecise diagnostics (line numbers, message text) are acceptable.

Phase `develop` narrows the blockers and the re-reviews. Rule `05-project-phase.md` then
overrides the severities and the re-review text below. Phase `maintain` uses this rule as is.

## Severities
- `blocker`: realistic input breaks the contract. Any input breaks a safety guarantee. A
  security problem. A missing acceptance criterion or `REQ-*` behavior.
- `major`: exotic input gives a wrong data value (not a verdict).
- `minor`: exotic input gives an imprecise diagnostic, or a style or naming issue.

## Gate and convergence
- Return `changes_requested` only with at least one `blocker`. With only `major` and `minor`
  findings, return `ok` and still list them.
- A re-review first verifies the previous blockers. New findings in a re-review must be
  blockers. Report other new observations as `major` or `minor`.
- The ticket loop sends only blockers back to the implementer. It collects `major` and `minor`
  findings of an approved review in one follow-up issue, `[DEFECT] Review follow-ups for #N`.
  They do not block the merge.

<!-- leitwerk:project-begin -->
<!-- leitwerk:project-end -->
