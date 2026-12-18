---
name: plan-ticket
description: >-
  Produce a minimal, file-exact test-first implementation plan for one Feature Slice
  ticket in a fresh context, using research-codebase output when implementation/ is non-empty.
---

# Skill: Plan One Ticket (RPI Phase 2)

## Procedure
1. If `implementation/` already contains code, run `research-codebase` first to compact facts and touch points.
2. Read the ticket text in the prompt (the complete issue; there is no other copy and no GitHub access), linked `REQ-*`, `specs/glossary.yaml`, and relevant `specs/adr/*.md`.
   If the ticket names no `allowed_paths` or `test_seam` (defects and follow-up issues have none), derive them from the code and tests you can read and plan from there. Missing slice fields never justify `halt`.
3. Check conflict precedence (`hlr` > `requirements` > `adr` > `spec` > `issue`). On any conflict, emit `status: "halt"` with `kind: "clarification"`.
4. Produce the minimal file-exact plan:
   - **Ticket tests first (`red`):** exact test files and test cases tagged with `REQ-*` that must fail before production code.
   - **Implementation edits:** exact paths inside `allowed_paths`, public signatures, and key invariants.
   - **Verification commands:** exact commands for unit tests, read-only `tests/component/`, and lint.
   *Done when:* every acceptance criterion maps to at least one planned test case and zero files sit outside `allowed_paths`.

## Guardrails
- Edit zero files in `implementation/`. Never speculate about locked holdout tests.
- Do not run `leitwerk`, `git` or `gh`: the sandbox has none of them. Everything you need is in the prompt and the mounted files.

## Red Flags
- Planning speculative abstractions or features not required by this ticket's `req_ids`.
- Writing a plan without explicit `red` test cases first.

## Output
Emit JSON conforming to `schema.json` in this skill directory.

<!-- leitwerk:project-begin -->
<!-- leitwerk:project-end -->
