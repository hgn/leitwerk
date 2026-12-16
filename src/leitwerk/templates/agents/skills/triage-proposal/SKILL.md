---
name: triage-proposal
description: >-
  Classify a proposal against vision, event model, glossary, HLRs, REQs, ADRs and spec.md
  into a change package with one draft per level. Use for every new or re-triaged proposal.
---

# Skill: Triage Proposal

Adapted from Kataster (https://github.com/hemi1986/kataster), MIT License, Copyright (c) Michael Schempp.

The human should not have to know the level of an idea. You classify it. Facts you look up
yourself, only decisions go to the human.

## Procedure
1. Read the proposal text, `discovery/vision.md`, `discovery/events.yaml`,
   `specs/glossary.yaml`, `specs/hlr.yaml`, `specs/requirements.yaml`, `specs/adr/` and
   `specs/spec.md`.
   *Done when:* you can name the IDs the proposal touches.
2. Answer one question per level. Every "yes" is a level in the package:

   | Question | Level |
   |---|---|
   | Does it change what the product is for, or for whom? | `vision` |
   | Can a user do something afterwards that was not possible before? | `hlr` |
   | Does the behavior of an existing goal change: rule, limit, error case, quality target? | `req` |
   | Does only the form change: option, field name, output format, layout? | `spec` |
   | Is there a decision in it that is expensive to reverse? | `adr` |
   | Are there new terms or flows? | `glossary`, `events` |
   | None of the above, the contract stays the same? | `ticket` |
   | Not decidable without more knowledge? | `open_question` |

3. Build the package, not one category. For each touched level list what is added (names)
   and what changes (existing IDs such as `HLR-0007`). One proposal may touch several levels.
4. Draft the text per level in `comment`: Markdown, one short section per level with the
   reason. For `hlr` also fill `hlr_drafts` (`id` null unless you reuse an ID), and
   `non_goals` when the proposal drops or adds one. Draft the wording, the human decides it.
5. Put a concrete question into `open_question` when a level is not decidable. The
   proposal is then parked. Leave it empty otherwise.
6. In `comment` end with one grilling round (numbered questions, a recommended answer each)
   so the human confirms or corrects the classification.

## Guardrails
- Edit zero files. The tool posts the comment, adds the route and finds overlaps.
- Name no route yourself. The tool derives it from the levels and the size.
- Never invent an ID. Look up the real ones.

## Red Flags (stop and correct)
- One category where the idea clearly spans several levels.
- A `ticket` level next to a contract level.
- Product decisions guessed instead of put into `open_question`.

## Output
Emit JSON conforming to `schema.json` in this skill directory.

<!-- leitwerk:project-begin -->
<!-- leitwerk:project-end -->
