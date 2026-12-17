---
name: write-holdout-tests
description: >-
  Author locked end-to-end acceptance tests on orphan branch holdout/main solely
  from specs/ without viewing implementation or component tests.
---

# Skill: Write Locked Holdout Acceptance Tests

## Input (physically isolated)
- Only `specs/` (`:ro`) and `holdout/` (`:rw` on orphan branch `holdout/main`). `implementation/` and `tests/component/` do not exist here.

## Procedure
1. Read `specs/hlr.yaml`, `specs/requirements.yaml`, and `specs/spec.md`.
2. Derive at least 30% of scenarios strictly from `specs/hlr.yaml` alone (independent of detailed `requirements.yaml` wording).
3. Write end-to-end user tests in `holdout/tests/` exercising only the public user interface.
   Scope by project phase (the prompt names it). In `develop`, cover acceptance criteria, spec examples and the error paths a normal user hits, so that features work flawlessly for real use. Write no edge-case matrix and no exotic input probes. In `maintain`, add boundary cases.
4. Update `holdout/manifest.yaml` with exact `test_id`, `req_ids`, `hlr_only`, and `description`.
5. Ensure every assertion failure prints one crisp single-line description of observed user behavior (the release check returns only that line, never source code).
   *Done when:* manifest validates, >= 30% of tests are `hlr_only: true`, and `verification-before-completion` passes.

## Red Flags
- Leaking internal test structure in failure messages.
- Testing internal implementation details instead of end-user behavior.

<!-- leitwerk:project-begin -->
<!-- leitwerk:project-end -->
