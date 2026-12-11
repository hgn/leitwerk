---
name: role-audit
description: >-
  Audit implementation and factory health across 5 perspectives (user, architecture,
  test, ops, anti-rot) and emit at most 5 prioritized decision findings.
---

# Skill: Periodic Multi-Role Audit

## 5 Perspectives (check all 5)
1. **User:** usability, error clarity, gaps against `specs/hlr.yaml`.
2. **Architecture:** drift from `specs/adr/`, growing coupling, broken boundaries.
3. **Test:** weak assertions, missing edge cases, blind spots (pair with `mutation-audit` when mutation reports exist).
4. **Ops:** build and test speed, container hardening, dependency bloat, reproducibility.
5. **Anti-rot:** stale files, line-cap pressure, duplicate rules, dead references, naming violations.

## Procedure
1. Inspect current repo state, metrics, and registries across all 5 perspectives.
2. Rank findings by long-term impact and keep **at most 5** high-value items (cut trivia).
   *Done when:* every finding has exact `evidence` (file, line, or metric) and one concrete `proposed_decision`.

## Guardrails
- Edit zero files. Never refactor opportunistically during an audit.

## Output
Emit JSON conforming to `schema.json` in this skill directory.

<!-- leitwerk:project-begin -->
<!-- leitwerk:project-end -->
