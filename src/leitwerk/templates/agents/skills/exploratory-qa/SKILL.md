---
name: exploratory-qa
description: >-
  Exercise a built release candidate strictly as an external end user without
  reading source code, reporting reproducible defects and usability gaps.
---

# Skill: Exploratory Release QA

## Input (black-box)
- Built release artifact plus `specs/hlr.yaml` and `specs/spec.md` (`:ro`). Zero access to `implementation/`, `tests/component/`, or `holdout/`.

## Procedure
1. Run realistic end-to-end user journeys derived from `specs/hlr.yaml`.
2. Probe hostile and boundary inputs: empty files, non-ASCII UTF-8, deep or invalid paths, duplicate IDs, malformed syntax, large inputs, repeated runs.
3. Check error UX: does every error state the exact cause and recovery action clearly?
   *Done when:* every core HLR workflow and at least 5 hostile boundary cases have been executed and recorded.

## Guardrails
- Edit zero files. Never speculate on internal code causes.

## Output
Report only reproducible `defect` or `enhancement` items with exact command, input fixture, actual output, and expected output.

<!-- leitwerk:project-begin -->
<!-- leitwerk:project-end -->
