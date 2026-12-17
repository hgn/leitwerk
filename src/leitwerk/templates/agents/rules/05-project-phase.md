---
description: Project phase (concept, develop, maintain), review depth, tests and switching.
---

# Project Phase Rule
The phase is a setting of the checkout (`.leitwerk/local.toml`); the prompt of the reviewer and
the test authors names it ("not set" means `develop`). Only a human switches it, with `leitwerk
phase`. A contract change needs an accepted proposal in every phase.

## Phase `concept`
Design the product: ideas, vision, HLRs, REQs, ADRs, glossary. No implementation: `leitwerk
ticket`, `fly` and `task` stop. Discovery, research and specification roles work with the human.

## Phase `develop`
Build features fast, working flawlessly for real use. Light review.
- Check that every acceptance criterion and `REQ-*` behavior works end to end for realistic input,
  the normal error paths are correct, and nothing crashes or hangs. Do not hunt for corner cases
  (exotic input, Unicode oddities). One you notice is `major` or `minor`, in the `deferred` issue.
- A `blocker` is ONLY one of these: a missing acceptance criterion or `REQ-*` behavior for
  realistic input; a crash, panic or hang on realistic input; a security problem (access outside
  the workspace, exposed secrets); a failing build or failing tests.
- API stability plays no role. Breaking public APIs, CLI flags, file formats, config keys or module
  layout is free and not flagged. Add no shims, aliases or migration code. Refactor freely.
- Re-reviews are delta reviews: verify the previous blockers, review only the changes since the
  last reviewed commit. After `develop_review_rounds` reviews with blockers left, the issue and PR
  get the label `gate:decision` and the PR stays open for the operator.
- Test authors cover acceptance criteria, spec examples and normal error paths only.

## Phase `maintain`
Change a product that people rely on. Rule `04-review-depth.md` applies unchanged: full
re-reviews, safety guarantees for any input are blockers. Limit: `maintain_review_rounds`.
- Breaking a public interface is a `blocker`: library API, CLI flags, file and config formats,
  exit codes, and output formats documented in specs. An accepted ADR or a spec change may
  authorize a break, with a migration note.
- Test authors add boundary and exotic cases. `decide defer` is refused.

## Switching
Order: `concept`, `develop`, `maintain`. Down is free. Up needs the check on the way: the concept
check into `develop`, the quality check into `maintain`, both from `concept`. No switch while work
runs (`status:in-progress` or `status:in-review` issues, open `ticket/*` or `task/*` PRs). A
check files findings as issues, opens a PR with `.leitwerk/phase-checks.yaml`: fix, merge, rerun.
- Concept check: new or changed elements are audited, test cases derived as text (no test
  code), a changed contract gets a new baseline. Contradictions and REQs without a test case
  block.
- Quality check: first the tests of the REQs are rated in batches (skill `rate-test-maturity`).
  `sufficient` passes, `gaps` and `none` get a full review (skill `review-quality`) and boundary
  tests. `deferred` follow-ups must be closed or `accepted`. Findings become `quality` tickets:
  reviewed at `maintain` depth even in `develop`, they keep the pass. A ticket reviewed in
  `develop` takes the pass of its REQs, in `maintain` it gives it. A REQ text change voids it.

<!-- leitwerk:project-begin -->
<!-- leitwerk:project-end -->
