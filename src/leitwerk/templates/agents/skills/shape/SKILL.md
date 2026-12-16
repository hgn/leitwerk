---
name: shape
description: >-
  Shape a large proposal into a brief: frame it, place it, slice it, give a cost range with
  confidence and exactly one recommendation. Use when triage routes a proposal to shape or the
  human asks for it. Creates no tickets.
---

# Skill: Shape a Large Proposal

Adapted from Kataster (https://github.com/hemi1986/kataster), MIT License, Copyright (c) Michael Schempp.

Shaping is the groundwork for a baseline candidate. It answers four questions and then stops:
should we do this, where does it belong, what does it touch, what does it roughly cost. It
creates **no tickets** and edits nothing in `specs/` except new glossary terms.

The tool has put a skeleton at `discovery/initiatives/<slug>.md` on the branch
`proposal/<N>-<slug>`. Fill that file. In a dry run write no file: show the brief in the
conversation instead.

## Procedure
1. **Intake.** Read the proposal, its latest change package, `discovery/vision.md`,
   `discovery/events.yaml`, `specs/glossary.yaml`, `specs/hlr.yaml`, `specs/requirements.yaml`,
   `specs/adr/` and `specs/spec.md`. Look up facts yourself. Summarize the proposal in 3 to 5
   lines under `## Source` and let the human confirm it. A proposal is evidence, not a
   specification.
2. **Frame.** Run the `grilling` skill on problem, users, outcome, must/should/won't, non-goals
   and fit with the vision. Name at least one non-goal. A change of the vision is always put to
   the human, never settled by you.
   *Done when:* the human confirmed the shared understanding.
3. **Place.** Which components, events and terms change, and what is new. Give at least one
   alternative with its consequence and a confidence. New terms go into `specs/glossary.yaml`
   at once, without file names, formats or flags.
4. **Evidence.** Only when an external fact carries the placement or the cost (a standard, a
   library capability, a regulation), run `leitwerk research "<question>"` and read the file it
   names. Link every file you rely on under `## Evidence`. No research for every proposal.
5. **Impact.** Split the answer into change and build new: domain, code, interfaces, data,
   rules, tests, ops. Leave no row implicit.
6. **Slice.** Two to five independently useful slices, the smallest end-to-end one first. For
   each: outcome, touched components, dependencies, size (XS to XL), confidence. If the idea
   cannot be sliced, say so. That is a finding.
7. **Cost.** Scope, range, risk, confidence, basis (counts of new events, REQs, ADRs,
   interfaces) and what would raise the confidence. Never a single number. An unknown is a
   line in the brief, not a silent surcharge. A spike is a cost with a question and a timebox.
8. **Recommend.** The first line of `## Recommendation` is exactly one of: `go`,
   `go with slice 1`, `spike first`, `more discovery`, `park`, `no`. The reasons follow below.
   The human decides.
9. **Package.** Refine the change package block at the end of the brief: levels, touches, HLR
   drafts, non-goals, open question. Keep `proposal`, `route` and `overlaps`
   as they are: the tool recomputes the last two when it posts the package.
10. Run `leitwerk validate` and fix what it reports.

## Guardrails
- Never edit `specs/hlr.yaml`, requirements, ADRs or `specs/spec.md`.
- Never create tickets and never touch `.github/`.
- The brief is a proposal. The human accepts it with `leitwerk proposal accept`.
- An estimate is a range with a basis, never a commitment.
- The analogue or the old system is evidence, never the model of the new one.
- Use only terms from `specs/glossary.yaml`. A missing term becomes a glossary entry or a
  hotspot, not a private word.
- Every brief ends in a recommendation. Do not use shaping to avoid a decision.

## Red Flags (stop and correct)
- A placement without an alternative.
- A cost without a range, or an unknown hidden inside a number.
- A recommendation with two values, or one outside the list.
- A vision change written into the brief as if it were settled.
- A section that still holds an open marker.
- A fact about a standard or a library taken from memory.

<!-- leitwerk:project-begin -->
<!-- leitwerk:project-end -->
