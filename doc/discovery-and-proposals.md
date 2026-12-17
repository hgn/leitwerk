# Discovery and proposals

Status: **accepted**, 2026-12-16. Rollout steps 1 to 3 are built: `leitwerk proposal`,
`leitwerk discover`, `leitwerk shape`, `leitwerk research`, the templates, the schema and the
`validate` checks (steps 1 and 2), and the wiring into the contract, the lock, the baseline freeze,
`pr-gate`, status and the dashboard (step 3). The later steps are in [Rollout](#rollout).

![Leitwerk phases from proposal to release](../assets/leitwerk-phases.svg)

## Why

Leitwerk starts at `specs/hlr.yaml`. Everything before that (understanding the problem,
settling terms, walking through the flows, rejecting alternatives) has no fixed place. The
first project run with Leitwerk shows what that costs:

- **Discovery happens anyway, outside the chain.** Design notes, epics and long chat sessions
  hold the real thinking: flows, terms, rejected variants, open points. They have no schema, no
  review and no link to an HLR or a REQ.
- **HLRs carry load that does not belong to them.** Without a place for the why, HLRs grow into
  long paragraphs full of pointers into `spec.md`.
- **The glossary mixes domain and technology.** Definitions name file formats and file names
  instead of the thing itself.
- **Open questions surface late.** Most `clarification` issues appear during specification or
  implementation. Many of them are visible before the first HLR if someone looks.
- **Ideas do not arrive sorted.** "We should be able to compare two baselines" can be a new
  goal, a new REQ under an existing HLR, a new CLI option or just a better screen. Today the
  human has to classify it before choosing a path, and that is the hard part.
- **HLRs keep coming.** Every new baseline brings new goals, and each one needs the same
  groundwork again.

[Kataster](https://github.com/hemi1986/kataster) (MIT) solves this part well: grilling instead
of guessing, event storming, a glossary free of technology, open points as first-class objects,
shaping of large ideas, and research as evidence with an expiry date. This design adopts those
parts and fits them to Leitwerk's contract model.

## Goals

1. **One entry for every change.** Every idea, large or small, at any level, enters through
   `leitwerk proposal new`. The agent classifies it, not the human.
2. **A gate, not an offer.** No change to the contract (`specs/`) or the vision merges without
   an accepted proposal. `pr-gate` checks this deterministically.
3. **Groundwork before the first HLR.** A new project gets a reviewed vision, an event model and
   a domain glossary first. HLRs derive from them and point back.
4. **The same mechanism later on.** A project in baseline 7 uses the same entry. The model is
   richer, so most proposals land at REQ, spec or ticket level instead of the vision.
5. **Traceable origin.** The chain becomes vision goal → proposal → HLR → REQ → ticket → code
   and test.

The contract stays as strict as today. The human owns HLRs, baselines stay frozen, and
author ≠ verifier ≠ merger still holds. Discovery explains, the contract decides.

## What we adopt from Kataster

| Kataster | Adopted | Reason |
|---|---|---|
| Grilling in rounds over the frontier: every question answerable now, numbered, each with a recommended answer, "yes" accepts the recommendation | **Yes**, replaces `grill-me` | Far fewer round trips than one question per turn, without asking ahead of open answers. |
| Facts are the agent's job, decisions are the human's | **Yes** | Already a Leitwerk rule, carried into the new skills. |
| Vision document with `[OPEN]` markers | **Yes** | A place for problem, users, goals, non-goals, success criteria and constraints. |
| Event storming in `events.yaml`: events, commands, actors, external systems, policies, read models, flows | **Yes, lean** | Events and commands give REQs a domain origin. Aggregates and bounded contexts stay optional, because many Leitwerk projects are tools rather than business applications. |
| Hotspots (`HS-n`) as objects | **Yes** | Open points become visible early instead of as a late `clarification` issue. |
| Glossary free of technology, terms written the moment they settle | **Yes**, applied to `glossary.yaml` | Leitwerk's glossary with `forbidden_aliases` is already stricter. Only the split between domain and technology is missing. |
| `/shape`: frame, place, slice, cost range with confidence, one recommendation | **Yes**, as `leitwerk shape` | The missing groundwork for a new baseline. |
| Research as evidence with expiry, read-only researcher, findings are data | **Yes** | Fits regulated projects: standards and third-party libraries get cited sources. |
| Intake that routes a ticket or idea | **Yes**, as the proposal triage | Removes the classification burden from the human. |
| `q`: query the model without reading whole files | **Later** | Saves tokens, needed once the model is large. |
| `/adopt` with an as-is model and a gap register | **Later** | Would strengthen the brownfield path. A project of its own. |
| User stories with Gherkin, at most four scenarios | **No** | Leitwerk has atomic REQs with criteria plus tickets. A second requirement layer duplicates them. |
| Review lanes by risk, down to "no review" | **No** | Conflicts with author ≠ verifier ≠ merger. |
| `/marathon` and its own orchestrator | **No** | Leitwerk has the `queue` and `fleet` flight levels. |
| Throwaway prototype branch | **Optional** | Useful for open UI questions. |

## Repository layout

A new top-level directory `discovery/`, next to `specs/`, not inside it:

```text
discovery/
  vision.md               problem, users, goals, non-goals, success criteria, constraints
  events.yaml             event model with hotspots, schema-checked by leitwerk validate
  initiatives/<slug>.md   one brief per shaped proposal
  research/<topic>.md     research findings with sources and an expiry date
```

`discovery/` lives outside `specs/` because it has to keep evolving after a freeze without
forcing a new baseline. To keep the link provable, `leitwerk baseline freeze` records the Git tree
hash of `discovery/` in `baseline.lock.json` as **origin** (`discovery_tree`, computed from the
working copy, sha1 or sha256 as the repository uses). It is not verified; it documents which
discovery state the baseline rests on.

**Precedence.** `discovery/` is not part of the contract precedence. If an HLR contradicts the
vision, the HLR wins and a hotspot or `clarification` issue is opened. HALT works as today.

**Links into the contract.** HLRs get an optional `source` field, REQs an optional
`domain_ref`:

```yaml
- id: HLR-0013
  title: Compare two baselines
  source: [VIS-G3, PROP-42]
  statement: ...

- id: REQ-0201
  parent_id: HLR-0013
  domain_ref: [CMD-CompareBaselines, EVT-BaselinesCompared]
  ...
```

Both fields are optional and `leitwerk validate` resolves them: `VIS-G<n>` against the goal
anchors in `vision.md` (a list item `- VIS-G1: ...` under Goals), `INIT-<slug>` against
`discovery/initiatives/<slug>.md`, `CMD-` and `EVT-` against `events.yaml`. `PROP-<n>` is checked
by format only, because validation stays offline. The baseline freeze asks for `source` on every HLR
that is new in the baseline: a warning in `concept` and `develop`, an error in `maintain`. `domain_ref` stays a
hint. `proposal accept` writes `source: [PROP-N]` into the HLR drafts, next to the origins the
draft names.

## The proposal gate

### Capture

A proposal is a GitHub issue with the label `proposal`. One sentence is enough, from any
device. `leitwerk proposal new "<text>"` creates the same issue and starts triage. The issue is
the inbox: project state lives in GitHub, not in chat.

### Triage

The `discoverer` reads the proposal against the vision, the event model, the glossary, the
HLRs, the REQs, the ADRs and `spec.md`, and answers one question per level. It looks up facts
itself; only decisions go to the human.

| Question | If yes, level touched |
|---|---|
| Does it change what the product is for, or for whom? | Vision: goal, user group, non-goal |
| Can a user do something afterwards that was not possible before? | HLR, new or changed |
| Does the behavior of an existing goal change: rule, limit, error case, quality target? | REQ, new or changed |
| Does only the form change: option, field name, output format, layout? | `spec.md` |
| Is there a decision in it that is expensive to reverse? | ADR |
| Are there new terms or flows? | Glossary, `events.yaml` |
| None of the above, the contract stays the same? | Ticket or `leitwerk task` |
| Not decidable without more knowledge? | Hotspot with a concrete question, proposal parked |

The result is not one category but a **change package**: one proposal may drop a non-goal, add
an HLR, bring three REQs, an ADR and a new term. The package is posted as an issue comment, one
draft per level with its reason, plus a machine-readable block:

```yaml
# leitwerk:change-package
proposal: 42
levels: [hlr, req, spec, glossary, events]
touches:
  hlr: {add: 1, change: [HLR-0007]}
  req: {add: 3, change: [REQ-0142]}
  glossary: {add: [baseline diff]}
route: shape
overlaps: [PROP-37]   # open proposals that touch the same IDs
```

The block lets triage detect overlaps with other open proposals and lets the specifier merge
packages later. The human confirms or corrects the classification in one grilling round.

### Route

The highest level touched and the size pick the path:

| Package | Route |
|---|---|
| No vision yet (empty model) | `leitwerk discover --proposal N` for a new project, or `leitwerk discover --catch-up --proposal N` when HLRs already exist |
| Vision or HLR touched, more than three REQs, or a new ADR | `leitwerk shape`, then baseline candidate |
| Only REQ, `spec.md`, glossary or events | Baseline candidate directly |
| Contract unchanged | Ticket or `leitwerk task`, right away |
| Undecidable | Hotspot, proposal parked |

### Timing

A frozen baseline is never touched. Everything that changes the vision, an HLR, a REQ, an ADR
or `spec.md` becomes a **candidate for the next freeze** (label `baseline-next`). The next
freeze can be a minor one right away (`baseline-5.1`) or collect several candidates; the human
decides. Before a freeze the specifier reads all candidates together, resolves the overlaps
the packages name and writes the deltas in one go. Only contract-neutral proposals run at once.

Parking is a valid outcome. A parked proposal keeps its package and its open question. When the
model changes (a new term, a resolved hotspot), `leitwerk status` lists the parked proposals it
affects, and `leitwerk proposal triage N` classifies one again.

### Commands

| Command | Effect |
|---|---|
| `leitwerk proposal new "<text>"` | Creates the issue and runs triage |
| `leitwerk proposal new --from N` | Creates a proposal from a clarification, defect or fast-track issue |
| `leitwerk proposal new --retro` | Records a change that was already made; counted separately in the dashboard |
| `leitwerk proposal triage N` | Classifies again, for example after a model change |
| `leitwerk proposal accept N` | The human accepts the package: label `baseline-next`, or a ticket at once |
| `leitwerk proposal park N` | Parks it with its open question |
| `leitwerk proposal reject N` | Rejects it with a reason |
| `leitwerk proposal list` | Open, parked, accepted and rejected proposals |
| `leitwerk proposal package N --file F` | Posts a change package written by a discover or shape session; route and overlaps are recomputed |

`accept` is a human command. When the package contains HLR drafts, `accept` writes the accepted
text verbatim into `specs/hlr.yaml` on the proposal branch, as a commit by the human who ran it,
with `source: [PROP-N]`.
Agents still cannot edit `hlr.yaml`: the human decides the wording, the tool only types it.

### Enforcement

**Must pass the gate:** every change to `specs/hlr.yaml`, `specs/requirements.yaml`,
`specs/spec.md`, `specs/adr/`, `specs/glossary.yaml` and `discovery/vision.md`. `pr-gate` checks
this without an LLM (`leitwerk proposal-guard --base --head --pr`): a PR that changes one of
these files must name `Proposal: #N` at the start of a line in the PR body or in a commit
message, and issue N must carry the label `accepted`. Only a label set by someone with write
access counts (owner, member or collaborator, read from the label events and the permission of
the person who set it); a later removal ends it. Otherwise the check fails. This applies to
humans too. A diff that changes only `specs/baseline.lock.json` touches no contract file and
passes.

The gate always fails. There is no warning period, no date and no mode, and the phase does not
matter. The old keys `proposal_gate` and `proposal_gate_since` of `[discovery]` are ignored, and
`leitwerk upgrade` removes them. The workflow also runs on `edited`, so adding the line to the PR
body is enough.

The check runs at merge, not at write. Work on a proposal happens on its own branch
(`proposal/<N>-<slug>`), and discovery may write the glossary or `events.yaml` there while the
proposal is still in triage. One proposal may span several PRs; it closes when the baseline
that contains it is frozen.

**Does not need the gate:** defects (a deviation from the contract, not a change of it; they go
through `triage-defect`), contract-neutral tickets, refactoring, dependency updates, typo fixes
in documentation. Anyone in doubt runs `proposal new` anyway: a contract-neutral proposal turns
into a ticket in the same run.

**Operator rule.** A new line in `AGENTS.md`: when the human says "let us change X" or "we need
Y", the operator runs `leitwerk proposal new` first and does not write into `specs/` itself.

**Links from other flows.**

- A `clarification` issue whose answer changes `specs/` is resolved through
  `leitwerk proposal new --from N`. The clarification and defect templates and the text of
  the clarification issue say so.
- A `defect-analyst` finding that the contract itself is wrong (not the code) opens a proposal
  instead of a fix ticket.
- A fast-track task that grows into a spec change halts as today, and the halt message points
  to `leitwerk proposal new --from N`.

## Discover: a project with nothing yet

`leitwerk discover` is the route of the first proposal, because with an empty model every idea
touches the vision. Further ideas that come up during discovery become proposals of their own
and are not folded into the first one.

1. **Grill the vision.** The agent reads the existing files and the collected proposals, looks
   up facts itself and grills the human in rounds until `vision.md` has no `[OPEN]` left. Then
   the human confirms the shared understanding.
2. **Event storming, lean.** Events in the past tense ("Baseline frozen", not "Button
   clicked"), then flows, hotspots, commands and actors, external systems, policies and read
   models. Aggregates and contexts only when the project is a business application.
   `events.yaml` is written and validated after every step.
3. **Glossary on the way.** Every settled term goes into `specs/glossary.yaml` at once, without
   file names, formats or flags. The same word with two meanings becomes a hotspot.
4. **Baseline 1 scope cut.** A short shape over the whole model: which goals go into Baseline
   1, which become non-goals for now, which become parked proposals. The smallest end-to-end
   slice comes first.
5. **HLR drafts.** The agent proposes 4 to 8 HLRs with `source` and non-goals inside the change
   package. The human accepts, edits or rejects them through `proposal accept`.
6. **On as today:** `review-hlr`, specifier, `consistency-check`, `baseline freeze`.

A project with existing HLRs and an empty vision runs `leitwerk discover --catch-up --proposal N`.
The session reconstructs the vision and event model from the HLRs, REQs, glossary and design
notes. The human answers questions about gaps and confirms the result. Catch-up preserves the
existing scope, HLRs and glossary. After validation, it re-triages proposal N against the
reconstructed model.

## Shape: a large proposal

Triage sends a proposal here when it touches the vision or an HLR, more than three REQs, or
needs a new ADR. The human can also ask for it directly.

1. **Frame.** Problem, benefit, non-goals, fit with the vision. A change of the vision is the
   human's decision.
2. **Place.** Which components, events and terms change, what is new? At least one alternative
   with its consequences.
3. **Evidence.** Research only when an external fact carries the placement or the cost.
4. **Slice.** 2 to 5 independently useful slices, the smallest end-to-end one first.
5. **Cost.** Range, risk, confidence and basis (number of new events, REQs, ADRs). Never a
   single number. An unknown is a line in the brief, not a silent surcharge.
6. **Recommend.** Exactly one of: go, go with slice 1, spike first, more discovery, park, no.
7. **Result.** `discovery/initiatives/<slug>.md` with the refined change package. No tickets.
   On go, the package becomes a baseline candidate; the specifier, `baseline freeze` and
   `slice-tickets` follow as today.

## Day-to-day upkeep

- The specifier checks new terms against the glossary and new REQs against `events.yaml`. A REQ
  without a domain origin is a hint, not an error.
- `defect-analyst` and `exploratory-qa` may open hotspots but not resolve them.
- `rule-hygiene` and the retrospective flag expired research.

## Roles, skills and models

| New or changed | Kind | Task | Writes | Model |
|---|---|---|---|---|
| `discoverer` | new role | Runs triage, discover and shape with the human | `discovery/`, `specs/glossary.yaml`, change packages | The interactive session model, because it grills the human live |
| `researcher` | new role | Reads web and repository, writes nothing; findings are data | nothing (`leitwerk research` writes `research/`) | A cheap model |
| `discovery-auditor` | new role, like `review-hlr` | Checks vision, model and briefs for gaps, contradictions and technology in the glossary | report | A different model than `discoverer` |
| `grilling` | replaces `grill-me` | Rounds over the frontier, numbered, a recommendation per question | | |
| `triage-proposal`, `event-storming`, `shape`, `research` | new skills | as described above | | |
| `specifier` | changed | Reads `discovery/` and the accepted packages, merges overlapping packages, sets `domain_ref` on REQs; `source` on HLRs comes from `proposal accept`, because the specifier cannot edit `hlr.yaml` | | |
| `consistency-check` | changed | Reports HLRs without `source`, REQ terms missing from the glossary, open hotspots in scope (the `spec-auditor` mounts `discovery/` read-only for it) | | |

Author ≠ verifier holds here too: whoever runs the discovery does not audit it.

## Deterministic checks

`leitwerk validate` gains:

- The schema of `events.yaml`: unique IDs with prefix (`EVT-`, `CMD-`, `ACT-`, `EXT-`, `POL-`,
  `RM-`, `HS-`), every reference resolvable, every event with a trigger.
- `vision.md`: the number of remaining `[OPEN]` markers.
- `source` and `domain_ref` resolve.
- Glossary coverage: event and command names use glossary terms only, no `forbidden_aliases`.
- Research files: required fields, sources, `expires`. Expired is a warning.

`leitwerk baseline freeze` gains a discovery check:

| Condition | `concept`, `develop` | `maintain` |
|---|---|---|
| `vision.md` has no `[OPEN]` | warning | error |
| No open hotspot touches an HLR in scope | warning | error |
| Every new HLR has `source` | warning | error |
| `events.yaml` is valid | error | error |

An open hotspot touches an HLR when its question or resolution names the HLR ID, or when one
of its refs is the `domain_ref` of a REQ derived from that HLR. A new HLR is one that the last
committed baseline did not have. The proposal trace is not part of this table: `pr-gate`
checks it per PR (see Enforcement), and it always fails.
`leitwerk status` and the dashboard show the same numbers: open proposals by route, parked
proposals (and those a model change affects: a named hotspot is resolved now, or a glossary term
the package adds exists now), open hotspots, `[OPEN]` markers in the vision, HLRs without
origin, retro proposals, expired research.

## Walkthroughs

Both cases were played through against this design. The refinements they forced are already
part of the sections above; each step names the one it needed.

### A: a new project

1. `leitwerk init` creates `discovery/` with an empty `vision.md` (all `[OPEN]`) and an empty
   `events.yaml`, next to the empty `specs/` files.
2. The human writes one sentence: `leitwerk proposal new "Offline tool that traces
   requirements to code and tests"`. Triage finds no vision and routes to `discover`.
3. `discover` grills the vision in rounds, runs the lean event storming and fills the glossary,
   all on the branch `proposal/1-...`. *Refinement: the gate checks at merge, not at write;
   otherwise discovery could not write the glossary before acceptance.*
4. Halfway through, the human adds "and an Excel export". The agent opens proposal #2 for it
   instead of widening #1. *Refinement: side ideas become their own proposals.*
5. Discovery ends with the Baseline 1 scope cut: three goals in, the export parked as #2.
   *Refinement: without the cut, Baseline 1 grows to everything discovery found.*
6. The package for #1 contains vision, model, glossary and five HLR drafts. The human edits two
   drafts and runs `proposal accept 1`, which writes the accepted HLRs into `hlr.yaml` as the
   human's commit. *Refinement: HLRs stay the human's decision without forcing the human to
   copy text by hand.*
7. `review-hlr`, specifier, `consistency-check` and `baseline freeze --baseline baseline-1` run as
   today. Every changed contract file names `Proposal: #1`, so `pr-gate` passes. The lock records
   the `discovery/` tree as origin. #1 closes with the freeze.
8. Slicing, tickets, reviews and release run unchanged.

Result: the concept works for an empty project, and the first proposal is just the special case
"everything is new".

### B: new features in a running project

The project is in `develop`, Baseline 4 is frozen, Baseline 5 is being specified.

**B1, a large feature.** `proposal new "Compare two baselines and show what changed"`. Triage
finds a new user capability under an existing goal: one new HLR, about four REQs, a CLI section
in `spec.md`, one new term, two events. Route: shape. Shape places it, offers a CLI-first slice
and a GUI slice, a cost range with medium confidence, and recommends "go with slice 1". The
human accepts; the package gets `baseline-next`. *Refinement: "next baseline" means the next
freeze, which may be a minor one right away if the human does not want to wait.*

**B2, two proposals touch the same REQ.** A second proposal changes the report format, which
REQ-0142 also covers. Triage marks the overlap with #42 in both packages. The specifier
resolves both at the next freeze in one delta. *Refinement: the machine-readable package block
with the touched IDs; without it overlaps surface only as merge conflicts in `specs/`.*

**B3, a small behavior change.** "Show the coverage percentage in the window title". Triage:
a REQ change under the existing GUI HLR, nothing above. Route: baseline candidate directly, no
shape. In `develop` a minor freeze takes minutes.

**B4, contract-neutral.** "Cache the parsed sources so a second run is faster". Triage: no
behavior in the contract changes (no performance REQ exists in `develop`). Route: ticket at once.
The human did not have to decide that it was "only a ticket".

**B5, a contradiction during a ticket.** The implementer halts: two REQs contradict each other.
The `clarification` issue is answered by the human, and the answer changes `spec.md`. The
spec PR would fail `pr-gate` without a proposal, so the operator runs `proposal new --from N`;
triage classifies it as a REQ change, the human accepts, the fix goes into the next minor
freeze. *Refinement: clarifications and defects that change the contract are routed through
proposals.*

**B6, the human talks to the operator.** "Let us add a JSON output to the status command." The
operator runs `proposal new` instead of editing `spec.md`. *Refinement: the operator rule in
`AGENTS.md`.*

Result: the concept holds for running projects. The human never has to know the level up front,
and every contract change has a recorded origin.

### What the walkthroughs did not settle

- **Cost of triage.** Each proposal reads vision, model and specs. Fine for small projects; for
  large ones `leitwerk q` (later) keeps it cheap.
- **Parallel proposals on the same branch base.** Two proposal branches that both edit the
  glossary conflict in Git. The specifier's merge at freeze time handles content, Git conflicts
  remain ordinary rebases.

## Rollout

| Step | Content | Result |
|---|---|---|
| 1. Foundations | `leitwerk proposal` with triage, `grilling` in rounds, `discoverer`, templates for `vision.md` and `events.yaml`, schema and `validate` | A proposal on an empty project routes to `discover` and ends with HLR drafts |
| 2. Shaping | `leitwerk shape`, `researcher`, `research`, brief template | A brief with recommendation and change package |
| 3. Wiring | `source`, `domain_ref`, origin in the lock, `pr-gate` proposal check, `consistency-check`, gate table, dashboard tile, operator rule | The chain vision → proposal → HLR → REQ is visible and enforced |
| 4. First project | `discover` in catch-up mode on an existing project, one running epic as the first brief | A real run and feedback into Leitwerk |
| 5. Glossary cleanup | Move technology details from glossary definitions into `spec.md` | A domain glossary, frozen with the next baseline |
| 6. Later | `leitwerk q`, `leitwerk adopt` with an as-is model and a gap register | A stronger brownfield path |

## Open decisions

Each with the recommendation.

1. **Proposal gate for every contract change, checked in `pr-gate`?** Yes, for `specs/` and
   `vision.md`; not for defects and contract-neutral work. It always fails: there is no
   warning period.
2. **Inbox: GitHub issue or file under `discovery/proposals/`?** Issue, because it can be
   captured anywhere and project state belongs in GitHub.
3. **Grilling in rounds or one question at a time?** Rounds over the frontier as the default;
   one question per turn as an option for sensitive topics.
4. **`discovery/` next to `specs/`, with its tree hash in the lock?** Yes. Inside `specs/` every
   discovery edit would force a new baseline.
5. **Event storming lean or full DDD?** Lean by default, aggregates and bounded contexts as an
   option in `.leitwerk/config/`.
6. **Hotspots in `events.yaml` or as issues?** In the file. A hotspot that blocks a running
   specification also becomes a `clarification` issue.
7. **`hlr.yaml` stays human-only?** Yes. The agent drafts, `proposal accept` writes the accepted
   wording as the human's commit.
8. **Who runs discovery?** The interactive session model, because discovery is a conversation,
   audited by a different model.

## Credits

Grilling in rounds, event storming, the shape brief and research as evidence follow
[Kataster](https://github.com/hemi1986/kataster) by Michael Schempp, MIT license. Text and
schemas taken over carry the copyright notice of the original in the files that contain them.
