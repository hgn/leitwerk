---
name: research-codebase
description: >-
  Compact relevant codebase paths, data flows, interfaces, and invariants into a
  short artifact before plan-ticket runs. Use when starting a ticket in a non-empty codebase.
---

# Skill: Research Codebase (RPI Phase 1)

## Procedure
1. Read the ticket issue (`req_ids`, `allowed_paths`, `test_seam`) and linked entries in `specs/requirements.yaml` and `specs/adr/`.
   *Done when:* exact target requirements and ADRs are identified.
2. Locate only the relevant files in `implementation/` and `tests/component/` using targeted search.
   *Done when:* every module, public interface, and existing test touching the ticket seam is mapped by exact path and line range.
3. Trace the data flow and list existing invariants (types, file formats, exit codes, error handling) that the new Feature Slice must preserve.
   *Done when:* all touch points, caller boundaries, and test commands are verified from actual files (zero guesses).
4. Flag any contradiction between existing code and `specs/` immediately (`status: "halt"`, `kind: "clarification"`).

## Guardrails
- Edit zero files.
- Compact findings to facts, paths, and line ranges. Do not paste large code blocks.

## Red Flags (stop and correct)
- Guessing a filename, symbol, or test command without reading it.
- Reading unrelated modules and bloating context past the smart zone.

## Output
Emit compact research JSON conforming to `schema.json` in this skill directory for handoff to `plan-ticket`.

<!-- leitwerk:project-begin -->
<!-- leitwerk:project-end -->
