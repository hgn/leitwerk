---
name: rate-test-maturity
description: >-
  Quality check triage. Rate in one run how mature the tests of up to 20 built REQs are, so only
  REQs with weak tests get a full review. Part of the switch from phase develop to phase maintain.
---

# Skill: Rate Test Maturity (batch)

A REQ with strong tests needs no full code review: its tests are the evidence. You decide, per
REQ, whether that is true. This is a rating, not a review. Do not look for code defects.

## Start Here
The review prompt holds up to 20 REQs. Per REQ the host gives the statement, the criterion, the
counts of its evidence (tests that name it, holdout tests, open `deferred` issues, `shortcut:`
markers), the test cases of the concept check when known, and excerpts of the tests that name it.
The sandbox has no git and no GitHub access. You may read `tests/` and `implementation/` for
more context. Edit zero files.

## Rating
Judge each REQ alone, by its criterion:
- `sufficient`: tests exercise the criterion with checks that fail when the behavior breaks, and
  they cover the normal case, boundary input (empty, minimal, maximal) and invalid input with its
  exact error. A test that only runs the code without checking a result does not count.
- `gaps`: tests exist and check real results, but at least one case that the criterion or its
  failure modes need is missing. Name every missing case in `missing`.
- `none`: no test checks the criterion (no test, only tags without checks, or only trivial
  checks). Put the cases a first test set needs in `missing`.

When unsure between two ratings, take the lower one. A rating of `sufficient` skips the full code
review of the REQ, so give it only for tests you would trust to catch a regression.

## Output
Emit JSON conforming to `schema.json` in this skill directory. Answer once for every REQ of the
prompt, no more and no less. `reason` is one plain sentence. `missing` lists test cases as
"Given ..., when ..., then ..." and stays empty for `sufficient`. Use `status: "halt"` only when
the prompt cannot be read.

## Guardrails
- Rate only from the evidence and the files. Do not guess about tests you cannot see.
- Do not raise code findings. A suspected defect goes into `reason` of a `gaps` rating at most.
