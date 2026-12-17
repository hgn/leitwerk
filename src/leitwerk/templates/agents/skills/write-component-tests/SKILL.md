---
name: write-component-tests
description: >-
  Author blind black-box component tests in tests/component/ solely from frozen
  specs/ without viewing implementation code, then verify collection before handoff.
---

# Skill: Write Independent Component Tests (Blind)

## Input (physically isolated)
- Only `specs/` (`hlr.yaml`, `requirements.yaml`, `glossary.yaml`, `spec.md`, `adr/`). `implementation/` does not exist in this container.

## Procedure
1. Read every `REQ-NNNN` in `specs/requirements.yaml` and its contract in `specs/spec.md` and `specs/adr/`.
2. Write black-box tests in `tests/component/` exercising only public interfaces (CLI, API, file schemas).
3. Tag every test with exact `REQ-NNNN` IDs. Cover per requirement:
   - happy path,
   - boundary and empty inputs,
   - invalid inputs and exact error exit codes,
   - deterministic output (repeat run gives byte-identical results).
   *Done when:* 100% of component-level requirements have at least one tagged test covering all 4 cases.
   Scope by project phase (the prompt names it). In `develop`, cover acceptance criteria, spec examples and the error paths a normal user hits, so that features work flawlessly for real use. Write no edge-case matrix and no exotic input probes. In `maintain`, add the boundary and invalid input cases.
4. Run `verification-before-completion` (test collection, lint, hyphenated filenames).

## Red Flags
- Guessing internal Python/module paths inside `implementation/`.
- Skipping error-path or determinism assertions.

<!-- leitwerk:project-begin -->
<!-- leitwerk:project-end -->
