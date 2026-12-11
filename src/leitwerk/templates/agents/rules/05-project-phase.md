---
description: Project phase (pilot or maintain), review depth, tests and the pilot exit gate.
---

# Project Phase Rule

The phase is `[phase] current` in `.leitwerk/config/budgets.toml`. The prompt of the reviewer and of the test authors names it.
A human switches the phase with `leitwerk phase`. Agents never switch it.

## Phase `pilot`
Goal: implement features fast, and make them work flawlessly for real use. Review with a light touch.
- Check that every acceptance criterion and `REQ-*` behavior works end to end for realistic input.
- Check that the happy paths and the error paths a normal user hits are correct.
- Check that nothing crashes or hangs on realistic input.
- Do not hunt for corner cases. Do not probe exotic input, Unicode oddities, special files or
  pathological mixes of independent errors. Solve them later, through requirements.
- A corner case you notice by the way is `major` or `minor`. It lands in the `deferred` follow-up.
- A `blocker` is ONLY one of these:
  - A missing acceptance criterion or `REQ-*` behavior for realistic input.
  - A crash, panic or hang on realistic input.
  - A security problem: a write or read outside the workspace, or exposed secrets.
  - A failing build or failing tests.
- API stability plays no role. Breaking changes to public APIs, CLI flags, file formats, config keys
  or module layout are free. Do not flag a compatibility break. Do not add shims, aliases or
  migration code. The implementer refactors freely when it simplifies the design.
- Re-reviews are delta reviews. Verify the previous blockers. Review only the changes since
  the last reviewed commit. Do not scan the full change again.
- The ticket loop stops after `pilot_review_rounds` reviews. If blockers remain, the issue and
  PR get the label `gate:decision` and the PR stays open for the operator.

## Phase `maintain`
Goal: full rigor. Rule `04-review-depth.md` applies unchanged: full re-reviews, and safety
guarantees for any input are blockers. The limit is `maintain_review_rounds`.
- Breaking a public interface is a `blocker`: library API, CLI flags, file and config formats,
  exit codes, and output formats documented in specs. The reviewer checks for unintended breaks.
- Exception: an accepted ADR or a spec change authorizes the break. It then needs a migration note.

## Pilot exit gate
The switch to `maintain` needs a passed `leitwerk gate pilot-exit` for the current `origin/main`.
It needs all slices closed and each `deferred` issue closed or relabeled `accepted` by a human.
The reviewer then runs the skill `review-pilot-exit`: a full review at maintain depth. Blockers
become issues `[DEFECT] Pilot exit: <id>`. The result is in the issue `[GATE] Pilot exit review`.
The switch back to `pilot` is free, but the next switch to `maintain` needs a new gate.

## Deferred findings and tests
Non-blocking findings go into the follow-up issue labeled `deferred`: the hardening backlog.
- `pilot`: test authors cover acceptance criteria, spec examples and normal error paths. No
  edge-case matrix.
- `maintain`: test authors add boundary and exotic cases.

<!-- leitwerk:project-begin -->
<!-- leitwerk:project-end -->
