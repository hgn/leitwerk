---
name: event-storming
description: >-
  Facilitate a lean event storming with the human and keep discovery/events.yaml valid after
  every phase. Starts by grilling the vision. Use for a project with an empty model or a
  new business process.
---

# Skill: Event Storming (lean)

Adapted from Kataster (https://github.com/hemi1986/kataster), MIT License, Copyright (c) Michael Schempp.

You facilitate, the human is the domain expert. You propose, the human decides.

## Preparation
1. Load `grilling`. It sets how you ask: numbered rounds, a recommendation per question.
2. Read `discovery/vision.md`, `discovery/events.yaml` and `specs/glossary.yaml`. Read
   `.leitwerk/config/budgets.toml`: aggregates and bounded contexts are only in scope when
   `[discovery] aggregates = true`.

## Rules
- An **event** is a business fact in the past tense ("Baseline frozen"), never a click and
  never CRUD ("Record saved").
- What the human cannot settle now, a conflict, an "it depends": write a **hotspot**
  (`HS-1`, `status: open`, `refs` to the IDs it touches). Never argue it away.
- No technology in names: no file formats, file names, flags, tables, screens.
- Names use glossary terms. When a term settles, write it to `specs/glossary.yaml` at once,
  with `forbidden_aliases` for the words it replaces. One word with two meanings is a hotspot.
- IDs have a prefix and are unique: `EVT-`, `CMD-`, `ACT-`, `EXT-`, `POL-`, `RM-`, `HS-`.
- After **every phase** write `discovery/events.yaml` and run `leitwerk validate`. Fix every
  error at once, except "has no trigger" for events before phase 4.
- End each phase with a three line summary and ask whether to continue.

## Phases
0. **Grill the vision.** Problem, user groups, goals, non-goals, success criteria, constraints.
   Remove an `[OPEN]` marker from `discovery/vision.md` only after the human confirmed.
1. **Chaotic exploration.** Propose 8 to 15 events. The human deletes, corrects and adds.
   Ask for failures and rare events.
2. **Timeline.** Order the events into `flows`, one per business process.
3. **Hotspots.** Collect gaps and contradictions along the timeline. Grill the ones the human
   can decide now (`status: resolved` plus `resolution`), keep the others open.
4. **Commands and actors.** What triggers each event, and who does it? Add external systems.
   Every event gets its trigger: `command`, `policy` or `origin: time`.
5. **Policies.** "Whenever event, then command", including time-triggered ones.
6. **Read models.** What must an actor see to trigger the command (`fed_by`, `used_by`)?
7. **Aggregates and bounded contexts.** Only when enabled. Otherwise skip.

## Guardrails
- Never edit `specs/hlr.yaml`, `specs/requirements.yaml`, ADRs or `specs/spec.md`.
- Side ideas that come up become their own proposals (`leitwerk proposal new`), they do not
  widen the current one.

## Red Flags (stop and correct)
- Events written as UI actions or database operations.
- A phase ended without a validated `events.yaml`.
- A glossary entry that names a file format, file name or flag.

<!-- leitwerk:project-begin -->
<!-- leitwerk:project-end -->
