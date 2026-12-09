---
name: review-hlr
description: >-
  Audit high-level requirements in specs/hlr.yaml before grilling for conflicts,
  ambiguity, missing non-goals, and untestable wording.
---

# Skill: Review High-Level Requirements

## Procedure
1. Read `specs/hlr.yaml` completely.
   *Done when:* every `HLR-NNNN` entry is listed and checked against all 5 criteria below.
2. Check each HLR against 5 criteria:
   - **Conflict:** does any HLR contradict another HLR?
   - **Boundary:** are scope limits and non-goals clear enough to prevent scope creep?
   - **Ambiguity:** does any statement allow two incompatible interpretations?
   - **Testability:** can an external holdout test verify this HLR at release?
   - **Completeness:** are failure modes, target platforms, or key constraints missing?
3. Group findings into concrete clarification questions. Include one concrete recommendation per question.
   *Done when:* every finding cites exact `HLR-NNNN`, states the gap or conflict, and proposes one option.

## Guardrails
- Edit zero files. Never rewrite `specs/hlr.yaml`.
- Never invent product decisions to fill gaps; raise a `clarification` instead.

## Red Flags (stop and revise your output)
- Returning `status: "ok"` while leaving vague words like "fast", "modern", or "easy" unchallenged.
- Asking open-ended questions without a concrete recommended answer.

## Output
Emit JSON conforming to `schema.json` in this skill directory (`status: "ok"` only when findings count is 0).
