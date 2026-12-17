---
description: Project phase (concept, develop, maintain), review depth, tests and switching.
---

# Project Phase Rule

The phase is a setting of the checkout (`.leitwerk/local.toml`). The prompt of the reviewer and
the test authors names it. "not set" means review as in `develop`. A human switches the phase
with `leitwerk phase`, agents never. A contract change needs an accepted proposal in every phase.

## Phase `concept`
Goal: design the product: ideas, vision, HLRs, REQs, ADRs, glossary.
- No implementation. `leitwerk ticket`, `fly` and `task` stop.
- Discovery, research and specification roles work with the human as partners.

## Phase `develop`
Goal: implement features fast, and make them work flawlessly for real use. Light review.
- Check that every acceptance criterion and `REQ-*` behavior works end to end for realistic input,
  that happy paths and the error paths a normal user hits are correct, and nothing crashes or hangs.
- Do not hunt for corner cases: no exotic input, Unicode oddities, special files or pathological
  mixes of errors. One you notice by the way is `major` or `minor`, in the `deferred` follow-up.
- A `blocker` is ONLY one of these:
  - A missing acceptance criterion or `REQ-*` behavior for realistic input.
  - A crash, panic or hang on realistic input.
  - A security problem: access outside the workspace, or exposed secrets.
  - A failing build or failing tests.
- API stability plays no role. Breaking public APIs, CLI flags, file formats, config keys or module
  layout is free. Do not flag it. Add no shims, aliases or migration code. Refactor freely.
- Re-reviews are delta reviews: verify the previous blockers, review only the changes since the
  last reviewed commit.
- The ticket loop stops after `develop_review_rounds` reviews. If blockers remain, the issue and
  PR get the label `gate:decision` and the PR stays open for the operator.
- Test authors cover acceptance criteria, spec examples and normal error paths, no edge cases.

## Phase `maintain`
Goal: change a product that people rely on. Rule `04-review-depth.md` applies unchanged: full
re-reviews, and safety guarantees for any input are blockers. The limit is `maintain_review_rounds`.
- Breaking a public interface is a `blocker`: library API, CLI flags, file and config formats,
  exit codes, and output formats documented in specs. The reviewer checks for unintended breaks.
- An accepted ADR or a spec change may authorize a break. It then needs a migration note.
- Test authors add boundary and exotic cases. `decide defer` is refused.

## Switching
Order: `concept`, `develop`, `maintain`. Down is always free. Up needs the check on the way. Into
`maintain` that is the quality check (for now: a passed `leitwerk gate pilot-exit` for the current
`origin/main`, all slices closed, each `deferred` issue closed or labeled `accepted`). No switch
while work runs: `status:in-progress` or `status:in-review` issues, open `ticket/*` or `task/*` PRs.

<!-- leitwerk:project-begin -->
<!-- leitwerk:project-end -->
