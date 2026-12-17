---
name: consistency-check
description: >-
  Cross-check HLR, derived requirements, glossary, ADRs, and specs/spec.md
  independently with a second model before Gate 1 baseline freeze.
---

# Skill: Independent Consistency Check (Second Model)

## Exhaustive 6-Point Audit (plus the discovery report)
1. **Derivation coverage:** every `HLR-*` maps to >= 1 `REQ-*`; zero orphan `parent_id`.
2. **Spec coverage:** every `REQ-*` appears in `specs/spec.md` with a concrete test seam.
3. **Zero contradictions:** HLR, derived requirements, ADRs, and spec agree everywhere.
4. **Glossary purity:** zero undefined domain terms and zero `forbidden_aliases`.
5. **Measurable testability:** every `REQ-*` is atomic and objectively verifiable.
6. **Clean gate:** `## Open Questions` in `specs/spec.md` is empty (`None.`).

## Discovery report (named in `summary` in `concept` and `develop`, `blocker` findings in `maintain`)
- Every `HLR-*` has a `source` (`VIS-G<n>`, `PROP-<n>` or `INIT-<slug>`). Report each one without.
- Every domain term in a `REQ-*` statement is defined in `specs/glossary.yaml`. Report the missing terms.
- Open hotspots in `discovery/events.yaml` that touch an HLR in scope. Report each with its ID.
- Fix nothing in `discovery/`; it is read-only here.

## Completion Criterion
- Every file in `specs/` has been read completely and checked against all 6 points.
- Return `status: "ok"` only when findings count is 0.

## Guardrails
- Edit zero files. Never resolve contradictions yourself.

## Red Flags
- Approving with "minor ambiguity can be fixed during coding."
- Skipping ADR cross-checks against `specs/requirements.yaml`.

## Output
Emit JSON conforming to `schema.json` in this skill directory.

<!-- leitwerk:project-begin -->
<!-- leitwerk:project-end -->
