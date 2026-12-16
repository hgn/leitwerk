---
name: grilling
description: >-
  Grill the human in rounds over the frontier of the design tree: numbered questions, a
  recommended answer for each, facts looked up instead of asked. Use before any glossary,
  ADR, vision, spec or HLR text is written.
---

# Skill: Grilling in Rounds

Adapted from Kataster (https://github.com/hemi1986/kataster), MIT License, Copyright (c) Michael Schempp.

Map the topic as a **design tree**: every decision branches into the decisions that hang off it.
The **frontier** is every decision whose prerequisites are settled, so you can ask it now
without guessing at answers you have not heard.

## Procedure
1. Read the files that already exist (`specs/`, `discovery/`, the issue). Look up every fact in the
   filesystem or with tools. Never ask the human for something you can find yourself.
   *Done when:* every open question is a decision, not a fact.
2. Compute the frontier. Ask all of it in one round. Number each question (`Q1`, `Q2`), give it a
   short title and your recommended answer:

   ```
   Q1 - <title>: <question, with the choices when there are some>
   Recommended: <your answer>
   ```

   Word each question so that "yes" accepts your recommendation.
3. Wait for the answers. Settled decisions push the frontier outward and unblock later questions.
   A question that depends on another one still open in this round belongs to a later round.
4. Repeat. For a sensitive topic the human can ask for one question per turn.
   *Done when:* the frontier is empty, nothing is silently assumed, and the human confirms the
   shared understanding.
5. Only then write the settled decisions into the files, in the same context.

## External facts
A frontier question may depend on an external fact: security, identity, privacy, accessibility,
performance, regulation or a new library. Before such a round:
1. Check whether `discovery/research/` holds a valid file for it, or whether an accepted ADR in
   `specs/adr/` already answers it. If so, use it and cite it. Run nothing.
2. Otherwise run `leitwerk research "<question>"` (the tool dispatches the read-only
   `researcher` and writes the file) and read the file it names.
3. Ask the questions that do not depend on the finding in this round. Ask the dependent ones
   when the finding is in.
4. A recommendation that rests on a finding cites it: `(RFC 9700 section 2.1.1, F1 in
   discovery/research/oauth-pkce.md)`. A finding that contradicts the glossary, the model or an
   accepted ADR is a question for the human, never a silent edit.
Expired research is refreshed, not reused. Do not research a question the files already answer.

## Branches when the topic is a specification
1. Purpose, target users and explicit non-goals
2. Domain terms and one-to-one definitions (`specs/glossary.yaml`)
3. Data models, file formats and external interfaces
4. Error paths, invalid inputs and boundary cases
5. Quality targets (speed, determinism, platforms, security) with numbers
6. Architecture and technology choices (`specs/adr/`)
7. Test strategy: what each level verifies and where the seams sit
8. Packaging, installation and operations
9. Open risks

## Red Flags (stop and correct)
- Asking a question whose answer sits in a file or a tool.
- Asking a question that depends on an answer you have not heard yet.
- A round without recommended answers.
- Guessing a product decision instead of putting it to the human.
- Answering an external fact from memory instead of a cited research file.
- Writing files before the human confirmed the shared understanding.

<!-- leitwerk:project-begin -->
<!-- leitwerk:project-end -->
