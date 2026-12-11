---
description: Project phase (build or maintain) and its effect on review depth and tests.
---

# Project Phase Rule

The phase is `[phase] current` in `.leitwerk/config/budgets.toml`. The prompt of the reviewer and of the test authors names it.
A human switches the phase with `leitwerk phase`. Agents never switch it.

## Phase `build`
Goal: fast, goal-directed feature work. Exotic input is handled later through requirements.
- A `blocker` is ONLY one of these:
  - A missing acceptance criterion or `REQ-*` behavior for realistic input.
  - A crash, panic or hang on realistic input.
  - A security problem: a write or read outside the workspace, or exposed secrets.
  - A failing build or failing tests.
- Everything about exotic input is `major` or `minor`. This includes its safety guarantees
  (no crash, no hang, deterministic output, no wrong verdict).
- Re-reviews are delta reviews. Verify the previous blockers. Review only the changes since
  the last reviewed commit. Do not scan the full change again.
- The ticket loop stops after `build_review_rounds` reviews. If blockers remain, the issue and
  PR get the label `gate:decision` and the PR stays open for the operator.

## Phase `maintain`
Goal: full rigor. Rule `04-review-depth.md` applies unchanged: full re-reviews, and safety
guarantees for any input are blockers. The limit is `maintain_review_rounds`.

## Deferred findings
Non-blocking findings go into the follow-up issue with the label `deferred`. After the switch
to `maintain`, these issues are the hardening backlog.

## Tests
- `build`: test authors cover acceptance criteria and spec examples. No edge-case matrix.
- `maintain`: test authors add boundary and exotic cases.
