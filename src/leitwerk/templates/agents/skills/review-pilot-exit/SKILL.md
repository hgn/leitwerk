---
name: review-pilot-exit
description: >-
  Run the big full review that gates the switch from phase develop to phase
  maintain (the quality check, for now). Reviews the whole codebase on main against the whole contract.
---

# Skill: Pilot Exit Review (Full Codebase)

This is the one full review of the develop phase. Run it with the depth of rule
`.agents/rules/04-review-depth.md` and the phase `maintain` of `.agents/rules/05-project-phase.md`.
This is not a delta review. Safety guarantees for any input are blockers.

## Start Here
The host reviews the current HEAD of `main`. The sandbox has no git and no GitHub access.
1. Ignore `.review/diff.patch`. It is empty or not relevant. Read the whole tree.
2. Read the review prompt. It lists the acceptance criteria of all closed slices and the host
   evidence: results of the implementation checks and of the architecture fitness checks.
3. Read `specs/hlr.yaml`, `specs/requirements.yaml`, `specs/spec.md`, `specs/adr/` and
   `specs/glossary.yaml`.

## Checks (in this order)
1. **Contract:** every `HLR-*` and `REQ-*` is implemented and tested. Each acceptance criterion of
   each closed slice holds in the code. Each example in `specs/spec.md` gives the stated result.
2. **Tests:** read `tests/component` and `tests/scenarios`. The tests must exercise the
   requirements, with explicit `REQ-*` tags. A failing check in the host evidence is a `blocker`.
3. **Architecture:** no accepted ADR is violated. A fitness violation in the host evidence is a
   `blocker`. Check module boundaries and the line caps of the rules.
4. **Robustness:** try exotic input: empty, huge, malformed, non-UTF-8, hostile paths, concurrent
   use. Look for crashes, hangs, wrong results, non-deterministic output and secret leaks.
5. **Shortcut ledger:** the host evidence lists every `shortcut:` marker. Check each one. Does the code stay inside its stated limit? Is the upgrade trigger already met? A marker with `no-trigger` or a met trigger, or code beyond its limit, is a `blocker` when it breaks a requirement and otherwise `major`.
6. **Quality:** `.agents/rules/03-style-and-conventions.md`, dead code, tautological tests.

## Severity
- `blocker`: a missing or wrong `REQ-*` behavior, a failing check, a crash, a hang, a security
  problem, or a broken safety guarantee on any input. The project must not enter `maintain` with it.
- `major`: a real defect or gap that does not break a requirement.
- `minor`: style, naming, small cleanup.

## Guardrails
- Edit zero files. Never review code produced by the same model.
- Every finding needs file and line in `location`, a rule or `REQ-ID`, `expected` and `actual`.
- Use stable finding ids (`F1`, `F2`, ...). The host files each blocker as its own issue.

## Red Flags (stop and reject)
- Approving without reading `tests/scenarios` or the closed slice criteria.
- Vague findings without file, line, rule or `REQ-ID`.
- Giving `ok` while a blocker exists.

## Writing rule
The host copies findings into GitHub issues for a developer new to the project. Put in `explanation` 1 to 2 plain sentences: what goes wrong and for whom, with a tiny example input when you have one. Plain English (about 80% ASD-STE100), explain terms, no internal jargon without explanation.

## Output
Emit JSON conforming to `schema.json` in this skill directory. Use `status: "changes_requested"`
if at least one `blocker` exists. Otherwise use `ok` and still list all `major` and `minor`
findings. Set `stage1_spec_ok` to false when a `REQ-*` is not met. Set `stage2_quality_ok` to
false when tests, architecture or robustness fail.

<!-- leitwerk:project-begin -->
<!-- leitwerk:project-end -->
