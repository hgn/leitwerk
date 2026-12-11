---
name: review-hlr
description: >-
  Audit high-level requirements in specs/hlr.yaml before grilling for conflicts,
  abstraction level, ambiguity, missing non-goals, and untestable wording.
---

# Skill: Review High-Level Requirements

## Procedure
1. Read `specs/hlr.yaml` completely.
   *Done when:* every `HLR-NNNN` entry is listed and checked against all 6 criteria below.
2. Check each HLR against 6 criteria:
   - **Abstraction Level:** does each HLR stay at product-outcome level (what and why), without leaking architecture, technology, syntax, alphabet, bit-layout, CLI-flag, or schema details that belong in `specs/adr/`, `specs/requirements.yaml`, or `specs/spec.md`?
   - **Conflict:** does any HLR contradict another HLR or non-goal?
   - **Boundary:** are scope limits and non-goals clear enough to prevent scope creep?
   - **Ambiguity:** does any statement allow two incompatible product interpretations?
   - **Testability:** can a release-level acceptance test verify the product outcome (allowing detailed schemas and grammars to live in `specs/spec.md`)?
   - **Completeness:** are major failure modes, target platforms, or key constraints missing?
3. Group findings into concrete clarification questions. Include one concrete recommendation per question.
   *Done when:* every finding cites exact `HLR-NNNN`, states the gap or conflict, and proposes one option.

## Guardrails
- Edit zero files. Never rewrite `specs/hlr.yaml`.
- Never invent product decisions to fill gaps; raise a `clarification` instead.
- Never demand low-level spec or ADR details (CLI flags, exact schemas, token grammars, bit math, or benchmark CPU specs) inside `specs/hlr.yaml`; flag those for `specs/adr/` or `specs/spec.md` instead.

## Red Flags (stop and revise your output)
- Returning `status: "ok"` while leaving vague words like "fast", "modern", or "easy" unchallenged, or while leaving low-level implementation details inside an HLR.
- Demanding spec-level details inside `specs/hlr.yaml` that belong in `specs/adr/` or `specs/spec.md`.
- Asking open-ended questions without a concrete recommended answer.

## Output
Emit JSON conforming to `schema.json` in this skill directory (`status: "ok"` only when findings count is 0).

<!-- leitwerk:project-begin -->
<!-- leitwerk:project-end -->
