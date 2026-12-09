---
name: review-pr
description: >-
  Run an independent two-stage PR review (Stage 1: spec compliance, Stage 2:
  code quality) using a second model before auto-merge.
---

# Skill: Two-Stage Independent PR Review (Second Model)

Run Stage 1 and Stage 2 strictly in order. Never skip Stage 1 for clean-looking code.

## Stage 1: Spec Compliance (Hard Gate)
1. Compare the diff against the ticket issue, linked `REQ-*` in `specs/requirements.yaml`, and `specs/spec.md`.
2. Verify every required behavior for this ticket's `REQ-*` is present and nothing outside `allowed_paths` or ticket scope was added.
3. Scope component-test checks to this ticket's `REQ-*`; do not block a slice on tests exercising requirements assigned to later unmerged slices.
4. Verify no accepted ADR in `specs/adr/` is violated and all identifiers follow `specs/glossary.yaml`.
   *Done when:* every linked `REQ-*` is explicitly verified against code and tests (zero assumptions).
   If Stage 1 fails, stop or record `blocker` findings; do not approve.

## Stage 2: Code and Test Quality
1. Verify tests cover normal paths, error paths, and boundaries, carry explicit `REQ-*` tags, and are not tautologies.
2. Verify code follows `.agents/rules/03-style-and-conventions.md` (target-language naming inside `product/`, minimal comments explaining why only, stdlib first, deterministic CLI output).
3. Verify fresh test, component-test, and lint evidence exists in the PR.
   *Done when:* all 7 DoD criteria are checked with exact file and line citations for every finding.

## Guardrails
- Edit zero files. Never review code produced by the same model family.

## Red Flags (stop and reject)
- Approving a clean refactor that silently misses an acceptance criterion.
- Filing vague findings without exact file, line, rule or `REQ-ID`, expected, and actual.

## Output
Emit JSON conforming to `schema.json` in this skill directory (`status: "ok"` only when Stage 1 and Stage 2 have 0 findings).
