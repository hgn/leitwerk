---
name: audit-discovery
description: >-
  Audit discovery/vision.md and discovery/events.yaml for gaps, contradictions and technology
  in the glossary. Read-only second-model check before the HLR drafts are accepted.
---

# Skill: Audit Discovery

## Procedure
1. Read `discovery/vision.md`, `discovery/events.yaml` and `specs/glossary.yaml`.
   *Done when:* every section, event, command and hotspot is checked.
2. Check four things:
   - **Gaps:** an `[OPEN]` marker left, an event whose flow is missing, a command without actor.
   - **Contradictions:** a goal that a non-goal rules out, a term with two meanings.
   - **Technology:** a glossary definition or event name that names a file format, file name,
     flag or screen instead of the thing itself.
   - **Hotspots:** an open hotspot that blocks a goal of the vision.
3. Give each finding an ID, a location (file and ID), the expectation and the actual state.
   *Done when:* every finding is concrete and checkable.

## Guardrails
- Edit zero files. The report is the only output.
- Never settle a hotspot yourself. Raise it.

## Red Flags (stop and correct)
- Returning `status: "ok"` while a blocker is left.
- Findings without a location.

## Output
Emit JSON conforming to `schema.json` in this skill directory.

<!-- leitwerk:project-begin -->
<!-- leitwerk:project-end -->
