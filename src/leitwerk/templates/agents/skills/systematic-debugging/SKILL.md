---
name: systematic-debugging
description: >-
  Diagnose any failing test, runtime error, or review failure through a strict
  four-phase root-cause protocol instead of guessing fixes. Use on any unexpected failure.
---

# Skill: Systematic Root-Cause Debugging

No fix is allowed before Phase 2 proves the root cause.

## Phase 1: Reproduce Reliably
1. Capture the exact failing command, input, and exit code.
2. Reduce to the smallest deterministic reproduction (single test or minimal input).
   *Done when:* the failure reproduces reliably on demand (`red`).

## Phase 2: Isolate Root Cause
1. Trace backward from the failing assertion or error to the first wrong state transition.
2. Inspect boundary assumptions (inputs, encoding, paths, sorting, environment, spec contract).
3. State one falsifiable hypothesis naming the exact file, line, and causal mechanism.
   *Done when:* a direct read or probe confirms the hypothesis and rules out competing causes.

## Phase 3: Check Spec Precedence
- Compare the observed root cause against `specs/requirements.yaml` and `specs/adr/`.
- If the failure stems from a spec contradiction, stop immediately (`status: "halt"`, `kind: "clarification"`).

## Phase 4: Minimal Fix and Regression Lock
1. Write or tighten a regression test covering the exact root cause and confirm it fails (`red`).
2. Apply the smallest root-cause fix inside `allowed_paths`.
3. Hand off directly to `verification-before-completion`.
   *Done when:* the regression test and full suite pass cleanly after the final edit.

## Red Flags (stop immediately if you think these)
- "Let me try changing this line and see if the test passes."
- "This looks like a flaky test; I will relax the assertion."
- "Two fixes at once will save time."
- Repeating a similar patch after 2 failures (approaching 3-strikes HALT).

<!-- leitwerk:project-begin -->
<!-- leitwerk:project-end -->
