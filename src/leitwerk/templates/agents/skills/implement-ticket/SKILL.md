---
name: implement-ticket
description: >-
  Implement one Feature Slice ticket in implementation/ using ticket-level test-first
  discipline, systematic debugging on failure, and fresh verification before handoff.
---

# Skill: Implement One Ticket (RPI Phase 3)

## Procedure
1. Read the ticket, approved plan, linked `REQ-*`, `specs/glossary.yaml`, and relevant `specs/adr/*.md`.
2. **Step 1 (Red):** Write the ticket tests covering all acceptance criteria in `implementation/` with explicit `REQ-*` tags. Run them and observe failure (`red`).
   *Done when:* new ticket tests fail for the expected missing behavior (not syntax errors).
3. **Step 2 (Green):** Implement a clean, cohesive solution strictly inside `allowed_paths` in `implementation/`, following all ADRs, glossary terms, and style rules.
4. **Step 3 (Debug if Red):** On any unexpected failure in unit tests or read-only `tests/component/`, switch immediately to `systematic-debugging`.
5. **Step 4 (Refactor):** Remove duplication and keep comments minimal (why only) while tests remain green.
6. **Step 5 (Verify):** Run `verification-before-completion` after the final edit.
   *Done when:* unit tests, `tests/component/`, and lint all exit 0 after the last edit.

## Project phase
The prompt names the phase (rule `.agents/rules/05-project-phase.md`). In `pilot`, API stability plays no role: refactor freely when it simplifies the design, and add no deprecation shims, compatibility layers, aliases or migration code. In `maintain`, do not break a public interface (library API, CLI, file and config formats, exit codes, documented output formats) unless an accepted ADR or a spec change authorizes it. Then add a migration note.

## Guardrails
- Write only inside `allowed_paths` in `implementation/`. Never edit `specs/`, `tests/component/`, or `.leitwerk/`.
- On a real contradiction between specs and the issue that blocks the implementation itself, emit `status: "halt"` with `kind: "clarification"`.
- In `pilot`, one failing independent test (`tests/component/` or a holdout result) that you believe contradicts the spec is not a reason to halt. Finish the work, keep the code conformant to the spec, and name the test, the spec line and your reason in the handoff summary. The reviewer decides.

## Red Flags (stop immediately)
- Writing production code before observing the ticket tests fail (`red`).
- Weakening an assertion or modifying a test to hide a spec mismatch.
- Claiming completion without running `verification-before-completion`.

<!-- leitwerk:project-begin -->
<!-- leitwerk:project-end -->
