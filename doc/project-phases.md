# Project phases

Status: **accepted**, 2026-12-17. Rollout steps 2 to 4 are done (0.23.0 to 0.25.0). Replaces the phases `pilot` and `maintain`, the pilot exit
gate and the date-driven switch of the proposal gate. The rollout is in
[Rollout](#rollout).

![Project phases concept, develop and maintain: moving down is free, moving up needs the concept check and the quality check](../assets/leitwerk-project-phases.svg)

## Why

A project does not do the same thing all the time. Sometimes it designs the product, sometimes
it builds features as fast as it can, and sometimes it changes a product that people already
rely on. Each of these needs different rules for the agents: how deep a review goes, how many
tests are enough, whether an interface may break.

Leitwerk had two phases for this, `pilot` and `maintain`. Using them on a real project showed
five problems:

- **There was no phase for design.** Ideas, HLRs, REQs and ADRs were written while tickets
  were already running. Nothing stopped an implementation from starting on a half-finished
  concept.
- **The names described maturity, not work.** Going from `maintain` back to `pilot` read as
  "the product is a prototype again", which is wrong.
- **Leaving the pilot was all or nothing.** The pilot exit gate reviewed the whole of `main`
  and required every slice and every `deferred` issue to be closed, even for parts that were
  already solid.
- **A date switched behavior on its own.** The proposal gate changed from warning to blocking
  14 days after the upgrade, whether anyone was there or not.
- **The phase lived in a committed file.** A switch on a topic branch traveled to `main` with
  the next merge.

## The three phases

The phase says what the project is doing right now. There is one phase per checkout.

| Phase | What you do | What the agents do | What is blocked |
| --- | --- | --- | --- |
| `concept` | Design the product: ideas, vision, HLRs, REQs, ADRs, glossary. | Discovery, research and specification roles work with you as partners. | Any implementation: `leitwerk ticket`, `fly` and `task` stop. |
| `develop` | Build features fast and autonomously. New ideas and new REQs are still welcome. | Light review of acceptance criteria and normal error paths. Tests cover the main flows. Interfaces may break. | Nothing. |
| `maintain` | Change a product that people rely on. | Full review depth. Boundary and error cases are tested. Breaking an interface is a blocker unless an ADR or a spec change allows it. | Nothing, but every change is checked closely. |

Some rules are the same in every phase:

- A change to the contract (`specs/`, `discovery/vision.md`) needs an accepted proposal
  (`Proposal: #N` in the pull request). There is no date and no switch for this.
- Proposals, discovery and research are possible in every phase.

## Switching

One command does everything:

```sh
leitwerk phase                 # show the phase and what a switch would need
leitwerk phase develop         # switch to develop
```

The other commands and their exit codes are in the [command reference](commands.md).

The phases are ordered: `concept`, `develop`, `maintain`. The rule is:

> **Moving down is always free. Moving up needs every phase check on the way.**

| Switch | Needs |
| --- | --- |
| `maintain` to `develop`, `maintain` to `concept`, `develop` to `concept` | nothing |
| `concept` to `develop` | the concept check |
| `develop` to `maintain` | the quality check |
| `concept` to `maintain` | both checks |

**No switch while work is running.** `leitwerk phase` refuses to switch while any of these is
true for your checkout and your tickets:

- an issue carries `status:in-progress` or `status:in-review`,
- a pull request from a Leitwerk branch (`ticket/...`, `task/...`) is open, also one that waits
  on `gate:decision` or `gate:halt`,
- `leitwerk fly`, `ticket` or `task` is running.

The message names each item. There is no force option: finish or close the work first.
Slices that have not started, open proposals, specification pull requests and `deferred`
issues do not block a switch. A slice that starts later follows the rules of the phase it
starts in.

**When a check is needed,** `leitwerk phase <target>` runs it, files its findings as issues,
opens a pull request with the updated check record and stops:

```text
Concept check: 2 findings (#301, #302), record in PR #303.
Fix the findings, merge PR #303, then run `leitwerk phase develop` again.
```

Run the same command again until it switches. When nothing changed since the last passed
check, the check passes at once, so going down and up again without changes costs nothing.

## The phase checks

Both checks only look at what changed since they last passed. Their record is the file
`.leitwerk/phase-checks.yaml`. Leitwerk writes it, a pull request carries each change, and
nobody edits it by hand.

```yaml
concept:
  REQ-0141: {hash: 9f3c..., checked: 2026-12-20}
  ADR-0012: {hash: 41aa..., checked: 2026-12-20}
quality:
  REQ-0141: {hash: 9f3c..., passed: 2026-12-28}
```

The hash is the content hash of the element. When its text changes, the hash no longer matches
and the element counts as unchecked again.

Details of the first implementation (0.24.0): the hash is the first 16 hex digits of SHA-256 over
the model of an HLR, REQ or glossary term as sorted compact JSON, or over the normalized text of
an ADR file (LF line ends, no trailing space, no blank lines at the ends). Glossary terms are
keyed `TERM:<term>`. The pseudo element `DISCOVERY` holds the git tree hash of `discovery/`. A
third section `changes` (`PR-<number>: {checked: date}`) records the merged changes without REQ
that a quality check has covered. A fourth section `ratings` (0.27.0) holds per REQ the hash, the
test maturity rating, its reason, the missing test cases and the evidence counts. A pass given by
a rating carries `via: rating` and the reason in `quality`.

### Concept check (into `develop`)

For each new or changed HLR, REQ, ADR and glossary term:

1. **Consistency.** The spec-auditor checks it against the rest of the contract: no
   contradictions, no REQ without an HLR, no HLR without a REQ, no undefined terms. When
   `discovery/` changed, the discovery-auditor checks vision and event model against the
   contract.
2. **Test cases.** The component-test-author derives concrete test cases for the main flows of
   each changed REQ, in plain text (Given, when, then). It writes no test code, so the pull
   request adds nothing under `tests/` and CI stays green. The cases are recorded per REQ in
   `.leitwerk/phase-checks.yaml`. The ticket that builds the REQ gets them as mandatory input
   and writes the tests that cover them.
3. **Freeze.** When the contract changed since the last baseline, the check freezes a new one.

Blocking findings are contradictions and REQs without any test case. Open `[OPEN]` markers,
open proposals and style notes are listed but do not block.

### Quality check (into `maintain`)

The check looks at every built REQ without a quality pass, and at every change merged in
`develop` that names no REQ. A project that comes from a long pilot can have well over a
hundred built REQs without a pass. A full review plus a test author run for each of them would
take hundreds of agent runs, so the check triages first:

1. **Evidence, no agent.** Per REQ Leitwerk searches for the exact REQ ID as plain text in
   `tests/component`, `tests/scenarios`, the files under `implementation/` and, when the branch
   `holdout/main` exists in the checkout, the holdout manifest. It counts the tests that name
   the REQ, the open `deferred` issues of its slices and the `shortcut:` markers. A marker
   carries no REQ ID, so it counts for each REQ that its file names. The check is language
   neutral: it reads text and knows no test framework.
2. **Test maturity rating, in batches.** One reviewer run (skill `rate-test-maturity`) rates up
   to 20 REQs at once (`quality_batch_size` in the `[phase]` table of `budgets.toml`, default
   20). It gets the REQ text and criterion, the evidence, the test cases of the concept check
   and excerpts of the tests (cut at a fixed size per REQ and file, so the prompt is stable).
   The rating per REQ is `sufficient`, `gaps` or `none`, with a one sentence reason and the
   missing test cases as Given, when, then.
3. **Decision.** A REQ rated `sufficient` gets its pass at once (`via: rating` in the record).
   A REQ rated `gaps` or `none` gets the full check below, and the missing cases of the rating
   are part of the input of the reviewer and the component-test-author.

The trade-off is deliberate. A REQ rated `sufficient` gets no full code review: its tests are
the evidence, and a later change to it voids the pass like any other. The rating costs one run
per 20 REQs, so for 156 REQs it is 8 runs and the full check runs only for the REQs with weak
tests. The rating is a judgment of the tests, not a proof, which is why the rule is "lower
rating when unsure" and why the reason is kept in the record. Raise the bar by lowering the
batch size or by running a full review on a REQ whose pass looks too cheap (change its text, or
open a `quality` ticket for it).

The full check, per REQ rated `gaps` or `none`:

1. A full-depth review of its code and tests: boundary cases, safety, interface stability and
   `shortcut:` markers.
2. The component-test-author adds boundary and error cases.

For every REQ, rated or not, the `deferred` follow-ups of this REQ must be closed or labeled
`accepted` by a human, so a `sufficient` REQ with an open `deferred` issue waits. Its rating is
kept, and the pass follows without a new agent run once the issue is closed or accepted. Other
`deferred` issues do not block.

Ratings are stored per REQ with the content hash, so a re-run rates only what is open. Finished
batches survive a quota pause. A ticket reviewed in `develop` that names the REQ removes its
rating together with its pass.

Each finding becomes a fix ticket labeled `quality`. A `quality` ticket is reviewed at full
depth even in `develop`, and it keeps the quality pass of its REQs. A REQ gets its pass as soon
as it has no open findings, so progress is kept between runs.

REQs that are not built yet and slices that have not started do not block. They get their pass
when they are merged in `maintain`.

### When a REQ loses its quality pass

- Its text changes (the hash no longer matches).
- A ticket that names it is merged after a review in `develop`.

A ticket reviewed in `maintain` keeps the pass, and a REQ built in `maintain` gets it at
merge. A change in shared code does not take the pass from other REQs: the test suite that
runs before every merge guards them.

## Where the phase lives

The phase is a setting of your checkout, in `.leitwerk/local.toml`, next to the work mode and
the model profile. It is not committed. People on different topic branches can work in
different phases, and no merge changes anyone's phase.

- Worktrees that Leitwerk starts for a ticket take the phase of the checkout that starts them.
- Each pull request records the phase it was reviewed in. This, not the phase of `main`,
  decides whether its REQs lose their quality pass.
- A checkout without a phase has none. `leitwerk ticket`, `fly` and `task` stop with
  `no phase set in this checkout: run leitwerk phase <name>`. There is no silent default.
- CI does not need the phase.

The review round limits stay in `.leitwerk/config/budgets.toml` as shared project settings:
`develop_review_rounds` (default 2) and `maintain_review_rounds` (default 4). The quality check
reads `quality_batch_size` (default 20) from the same table; an older file without the key works.

## Seeing the phase

- `leitwerk phase` shows the phase, what each switch needs and what is running:

  ```text
  Phase: develop (this checkout)
  To concept:  free
  To maintain: quality check open for 156 REQs, 3 changes without REQ
  Running:     none
  ```

  Once REQs are rated, the line shows the split, for example `quality check open for 156 REQs
  (rated: 120 sufficient, 30 gaps, 6 none; 36 need a full check), 3 changes without REQ`.

- `leitwerk status` names the phase of the checkout and marks each built REQ with its quality
  pass: `[done ✓]` or `[done ○]`. The progress bar that was called "Phase 5/5" is now called
  "Progress 5/5", so "phase" means one thing only.
- The dashboard shows the phase in large type with the two other phases in small type below,
  a tile "Quality pass: N/M REQs", and the same ✓ or ○ per REQ on the traceability tab.

## What changes for you

### Commands

All commands of Leitwerk are in the [command reference](commands.md). The commands that changed:

| Before | Now |
| --- | --- |
| `leitwerk phase pilot` | `leitwerk phase develop` |
| `leitwerk phase maintain` plus `leitwerk gate pilot-exit` | `leitwerk phase maintain` |
| (none) | `leitwerk phase concept` |
| `leitwerk gate entry` | `leitwerk baseline freeze` |
| `leitwerk gate ticket` | `leitwerk baseline check` |
| `leitwerk gate exit` | `leitwerk release check` |

An old command stops with one line that names the new one and exits with code 2. There are no
silent aliases. The labels `gate:decision` and `gate:halt` stay as they are.

### Removed

- The date switch of the proposal gate: `proposal_gate` and `proposal_gate_since` are gone. The
  gate always blocks.
- The file size limits of `leitwerk fitness` (`[size_limits]` in `fitness.toml`) and the size
  hint in the implementer prompt. File size is a matter for the language skills of a project.
  Old keys are ignored. The line caps of `AGENTS.md` and `.agents/` stay.
- The pilot exit tracking issue `[GATE] Pilot exit review` and its marker comments. Existing
  issues stay on GitHub untouched.

### Upgrade

`leitwerk upgrade` migrates a project and reports each step:

1. Moves `[phase] current` from `budgets.toml` into `.leitwerk/local.toml` of the checkout that
   runs the upgrade: `pilot` becomes `develop`, `maintain` stays. Renames
   `pilot_review_rounds` to `develop_review_rounds`.
2. Creates `.leitwerk/phase-checks.yaml`. Every current HLR, REQ and ADR counts as concept
   checked. A project that was in `maintain` gets a quality pass for every built REQ; a project
   that was in `pilot` gets none.
3. Removes `proposal_gate` and `proposal_gate_since` and lists open specification pull
   requests without `Proposal: #N`, so they can get a retro proposal
   (`leitwerk proposal new --retro`).

Other checkouts of the project have no phase until someone runs `leitwerk phase <name>` there.

## Rollout

Each step is merged on its own with the full test suite green. Leitwerk goes to 0.23.0.

1. This document.
2. **Phase model:** names, the phase in `local.toml`, switch rules, `concept` blocks
   implementation, review phase per pull request, upgrade migration, proposal gate without
   date, size limits removed, rule `05-project-phase.md` and templates rewritten.
3. **Phase checks (0.24.0):** `phase-checks.yaml`, concept check with freeze, quality check with
   `quality` tickets, status and dashboard.
4. **Command names (0.25.0):** `baseline freeze`, `baseline check`, `release check`, hints for old
   names, `reusable-release.yml`.
5. **Trial upgrade** on a throwaway copy of a real project, then the upgrade of the project.

## Appendix: affected places

| Place | Change |
| --- | --- |
| `models.py` | `ProjectPhase` becomes `concept`, `develop`, `maintain`. `PhaseConfig` keeps the round limits only. `SizeLimitsConfig` and the proposal gate keys go; old keys load and are ignored. |
| `phase.py` | Phase read from and written to `local.toml`; switch rules; running-work check; prompt texts per phase. |
| `pilotexit.py` | Replaced by the quality check. |
| `cli.py` | `phase` command, `baseline` and `release` groups, hints for old `gate` commands, `concept` stop in `ticket`, `fly`, `task`; implementer prompt without size hint; `decide defer` rule per phase. |
| `autopilot.py`, `worktree.py` | Pass the phase of the starting checkout to ticket worktrees; stop in `concept` and without a phase. |
| `github.py`, `decide.py`, `decisions.py` | Review phase in the `leitwerk/review` status; `quality` label. |
| `proposalgate.py` | Always enforce; no date, no mode. |
| `discoverygate.py`, `gates.py` | Discovery findings are errors in `maintain`, warnings otherwise; entry gate becomes `baseline freeze`, ticket gate `baseline check`, exit gate `release check`. |
| `fitness.py` | Size check and size hint removed. |
| `status.py` | Phase of the checkout; "Progress n/5"; quality mark per REQ. |
| `dashover.py`, `dashflow.py`, `dashtrace.py` | Phase tile with the other phases in small type; quality tile and marks; no pilot exit; entry pill `baseline freeze`. |
| `scaffold.py` | Upgrade migration steps; `init` writes no phase into `budgets.toml`. |
| `templates/agents/rules/05-project-phase.md` | Rewritten for three phases. |
| `templates/agents/rules/04-review-depth.md`, `roles/reviewer.md`, skills `review-pr`, `implement-ticket`, `write-component-tests`, `write-holdout-tests`, `consistency-check`, `slice-tickets` | Phase names and commands. |
| `templates/agents/skills/review-pilot-exit` | Becomes the quality review skill. |
| `templates/config/budgets.toml`, `fitness.toml` | Round limits renamed; size limits and proposal gate keys removed. |
| `templates/root/AGENTS.md`, `templates/docs/operator-guide.md` | Phase names, commands, switch rules. |
| `templates/specs/hlr.yaml` | Phase names in comments. |
| `.github/workflows/reusable-release.yml` | Calls `leitwerk release check`. |
| `README.md`, `doc/discovery-and-proposals.md` | Phase names, commands, proposal gate without date. |
| `assets/leitwerk-phases.svg` | The pilot to maintain band becomes concept, develop, maintain. |
| Tests | Every rule in this document gets a test; existing phase tests are rewritten. |
