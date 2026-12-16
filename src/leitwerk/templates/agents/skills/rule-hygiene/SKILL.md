---
name: rule-hygiene
description: >-
  Prevent prompt and governance rot by converting prose rules into executable
  validators, pruning duplicates, and verifying line caps before any rule change.
---

# Skill: Rule Hygiene (Anti-Rot)

## When to Run
- After every `escape-analysis` or `role-audit`, before adding or editing any rule in `.agents/` or `AGENTS.md`.

## Procedure (strict order)
1. **Executable first:** if a rule is deterministic (naming, format, schema, links, paths, metrics), implement it in `leitwerk (validate.py)` instead of prose.
2. **Prune before adding:** inspect `AGENTS.md`, `.agents/rules/`, `.agents/roles/`, and `.agents/skills/` for duplicates, conflicts, or no-ops. Delete or rewrite stale rules; never layer sediment.
3. **Positive framing and caps:** phrase rules positively where possible and enforce all line limits (`AGENTS.md` <= 120 with project blocks <= 40, rules <= 50, roles <= 40, skills <= 150) plus plain English STE style.
4. **Verify:** run `leitwerk validate`.
   *Done when:* validation exits 0 and net prose grew only if code could not enforce the invariant.

## Red Flags
- Adding a prose bullet for something a 5-line validator in `validate.py` can guarantee.
- Leaving two overlapping rules alive "just in case."

<!-- leitwerk:project-begin -->
<!-- leitwerk:project-end -->
