---
name: review-quality
description: >-
  Quality check of one built REQ (or of changes merged without a REQ) at full depth. Part of the
  switch from phase develop to phase maintain.
---

# Skill: Quality Review (per REQ)

This is the full-depth review that a REQ needs for its quality pass. Run it with rule
`.agents/rules/04-review-depth.md` and the phase `maintain` of `.agents/rules/05-project-phase.md`.
This is not a delta review. Safety guarantees for any input are blockers.

## Start Here
The host names the scope in the review prompt: one `REQ-*` with its statement, criterion, slices
and tagged tests, or a list of merged changes that name no REQ. The sandbox has no git and no
GitHub access.
1. Ignore `.review/diff.patch`. It is empty or not relevant.
2. Read the review prompt. It carries the host evidence: results of the implementation checks and
   of the architecture fitness checks.
3. Read the REQ in `specs/requirements.yaml` and its contract in `specs/spec.md`, `specs/adr/` and
   `specs/glossary.yaml`.
4. Find the code of the REQ: start at the tests tagged with it in `tests/component`, then follow
   the calls into `implementation/`. For changes without a REQ, find the code by their titles.

## Checks (in this order, for this REQ only)
1. **Contract:** the REQ is implemented as stated. Each example in `specs/spec.md` that touches it
   gives the stated result.
2. **Tests:** the tests in `tests/component` and `tests/scenarios` exercise the REQ with explicit
   `REQ-*` tags. A failing check in the host evidence that touches this REQ is a `blocker`.
3. **Boundary and safety:** try exotic input: empty, huge, malformed, non-UTF-8, hostile paths,
   concurrent use. Look for crashes, hangs, wrong results, non-deterministic output and secret
   leaks.
4. **Interface stability:** exit codes, flags, file and config formats that the REQ defines are
   unchanged or covered by an ADR.
5. **Shortcut ledger:** the host evidence lists every `shortcut:` marker. Check the ones that touch
   this REQ. Does the code stay inside its stated limit? Is the upgrade trigger already met? A
   marker with `no-trigger` or a met trigger, or code beyond its limit, is a `blocker` when it
   breaks a requirement and otherwise `major`.
6. **Quality:** `.agents/rules/03-style-and-conventions.md`, dead code, tautological tests.

## Severity
- `blocker`: a missing or wrong `REQ-*` behavior, a failing check, a crash, a hang, a security
  problem, or a broken safety guarantee on any input.
- `major`: a real defect or gap that does not break a requirement.
- `minor`: style, naming, small cleanup.

The host files each `blocker` and `major` as a fix ticket with the label `quality`. The REQ gets
its quality pass only when none is open. A `minor` finding is listed and does not block.

## Guardrails
- Edit zero files. Never review code produced by the same model.
- Stay inside the scope of the prompt. Do not review other REQs.
- Every finding needs file and line in `location`, a rule or `REQ-ID`, `expected` and `actual`.
- Use stable finding ids (`F1`, `F2`, ...).

## Red Flags (stop and reject)
- Approving without reading the tests tagged with the REQ.
- Vague findings without file, line, rule or `REQ-ID`.
- Giving `ok` while a blocker exists.

## Writing rule
The host copies findings into GitHub issues for a developer new to the project. Put in `explanation` 1 to 2 plain sentences: what goes wrong and for whom, with a tiny example input when you have one. Plain English (about 80% ASD-STE100), explain terms, no internal jargon without explanation.

## Output
Emit JSON conforming to `schema.json` in this skill directory. Use `status: "changes_requested"`
if at least one `blocker` exists. Otherwise use `ok` and still list all `major` and `minor`
findings. Set `stage1_spec_ok` to false when the `REQ-*` is not met. Set `stage2_quality_ok` to
false when tests, architecture or robustness fail.

<!-- leitwerk:project-begin -->
<!-- leitwerk:project-end -->
