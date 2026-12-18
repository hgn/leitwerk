---
name: review-pr
description: >-
  Run an independent two-stage PR review (Stage 1: spec compliance, Stage 2:
  code quality) using a second model before auto-merge.
---

# Skill: Two-Stage Independent PR Review (Second Model)

Run Stage 1 and Stage 2 strictly in order. Never skip Stage 1 for clean-looking code.

## Start Here
The host prepares a read-only review context. This sandbox has no git, no GitHub access and no `leitwerk` command; never run them and never halt because they are missing.
1. Read `.review/ticket.md` (issue text) and `.review/changed-files.txt`.
2. Read `.review/diff.patch`. Review the changed lines and their direct context.
3. Open other files only when needed to judge a change (a called function, a spec section, a test).
4. Report findings on unchanged code only when it is a real defect that the change depends on.
5. If `diff.patch` ends with a TRUNCATED marker, read the remaining changed files directly.
6. If `ticket.md` says the issue could not be read, use the review prompt for the scope.
Do not read the whole tree. Do not review code outside the change.

## Stage 1: Spec Compliance (Hard Gate)
1. Compare the diff against the ticket issue, linked `REQ-*` in `specs/requirements.yaml`, and `specs/spec.md`.
2. Verify every required behavior for this ticket's `REQ-*` is present and nothing outside `allowed_paths` or ticket scope was added.
3. Scope component-test checks to this ticket's `REQ-*`; do not block a Feature Slice on tests exercising requirements assigned to later unmerged Feature Slices.
4. Verify no accepted ADR in `specs/adr/` is violated and all identifiers follow `specs/glossary.yaml`.
   *Done when:* every linked `REQ-*` is explicitly verified against code and tests (zero assumptions).
   If Stage 1 fails, stop or record `blocker` findings; do not approve.

## Stage 2: Code and Test Quality
1. Verify tests cover normal paths, error paths, and boundaries, carry explicit `REQ-*` tags, and are not tautologies.
2. Verify code follows `.agents/rules/03-style-and-conventions.md` (target-language naming inside `implementation/`, minimal comments explaining why only, stdlib first, deterministic CLI output).
3. Verify fresh test, component-test, and lint evidence. The block `Deterministic checks Leitwerk ran` in the review prompt is that evidence: Leitwerk ran the checks on this commit outside your sandbox. A failed check is a `blocker`. A check marked skipped or not run has no result and is no finding by itself. Do not ask for more evidence and do not try to run tests yourself.
   *Done when:* all 7 DoD criteria are checked with exact file and line citations for every finding.

## Guardrails
- Edit zero files. Never review code produced by the same model.

## Red Flags (stop and reject)
- Approving a clean refactor that silently misses an acceptance criterion.
- Filing vague findings without exact file, line, rule or `REQ-ID`, expected, and actual.
- Filing a finding without a concrete case.

## Finding rules
- No case, no finding. Every finding names a concrete case in `case`: "this input or situation leads to this wrong result". If you cannot name one, drop the finding.
- Before you report a finding, read the cited lines again and confirm the case holds. Do not report from memory of the diff.
- No style taste. Never write "consider" or "might want to". State the defect, or say nothing.
- Each finding has four parts:
  1. What this is: `explanation`, 1 to 2 plain sentences.
  2. Problem: `actual`, the wrong result, with the case in `case`.
  3. Fix: `expected`, the smallest change that works.
  4. If we skip it: `if_skipped`, what a user or the project suffers.
- Decisions listed in the review prompt are made. Do not report them again unless you have a new concrete case.

## Writing rule
The host copies findings into GitHub issues for a developer new to the project. Plain English (about 80% ASD-STE100), explain terms, no internal jargon without explanation. Put a tiny example input in `case` when you have one.

## Output
Emit JSON conforming to `schema.json` in this skill directory and follow `.agents/rules/04-review-depth.md` and `.agents/rules/05-project-phase.md`. The review prompt names the phase and the round. With phase `concept` or no phase, review as in `develop`. In phase `develop`, review with a light touch: check that every acceptance criterion and `REQ-*` behavior works for realistic input, that the happy paths and the error paths a normal user hits are correct, and that nothing crashes or hangs. Do not hunt for corner cases. List corner cases you notice by the way as `major` or `minor`. Never flag a compatibility break in `develop`: API stability plays no role there. A re-review is a delta review. In phase `maintain`, check explicitly for unintended breaks of public interfaces (library API, CLI, file and config formats, exit codes, documented output formats). A break is a `blocker` unless an accepted ADR or a spec change authorizes it, and then it needs a migration note. Use `status: "changes_requested"` only with at least one `blocker`. With only `major` or `minor` findings use `ok` and still list them. In a re-review, verify the previous blockers first. New findings must be blockers.

<!-- leitwerk:project-begin -->
<!-- leitwerk:project-end -->
