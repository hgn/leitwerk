---
name: verification-before-completion
description: >-
  Require fresh, observed command output after the final edit before claiming
  any test, build, lint, or ticket is complete. Use before every handoff.
---

# Skill: Verification Before Completion

No completion claim is valid without fresh evidence observed after the last file edit.

## Procedure
1. Identify every required check for the current role:
   - `implementer`: unit tests, read-only `tests/component/`, linter, and type/build checks.
   - `component-test-author` / `holdout-test-author`: test discovery/collection, lint, and manifest validation.
2. Run each command fresh **after** the final edit. Capture exact command, exit code, and pass/fail counts.
   *Done when:* every required check ran after the last edit with zero skipped failures.
3. Verify diff scope: confirm every modified file sits strictly inside the role's `mount_rw` and `allowed_paths`.
   *Done when:* zero stray, debug, or unauthorized files exist.
4. Report exact results in `AgentRunResult`. If any check failed or could not run, set `status` to `changes_requested` or `halt`, never `ok`.

## Red Flags (stop and re-run)
- Claiming "tests pass" based on a run performed before a "tiny" cleanup edit.
- Writing "should pass", "looks good", or "likely green" instead of citing exit code 0.
- Treating a linter warning or skipped test as a pass.
- Leaving temporary debug prints or scratch files behind.

<!-- leitwerk:project-begin -->
<!-- leitwerk:project-end -->
