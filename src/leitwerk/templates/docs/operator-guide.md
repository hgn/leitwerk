# Leitwerk Operator Guide

You are the operator. A human talks to you. You run Leitwerk on the human's behalf.
The human decides and merges. You never merge.

Project state is in GitHub issues, PRs and files. It is never in chat. The operator journal is
`.leitwerk/orchestrator.jsonl`. At the start of each session run `leitwerk status` and
`leitwerk journal` to see the last three checkpoints. Verify current modes and GitHub state.
Append after a phase change or handoff. Commit entries through the PR workflow. Omit secrets.
Use `leitwerk work-mode` to inspect ticket scope. In the default `individual` mode, assignees
take precedence over the issue author. Use `all` only for an agreed takeover. Restore
`individual` afterwards. Always preview the queue with `leitwerk fly --dry-run`.

## The loop

1. Find the next ticket with `leitwerk status` (open issues, labels, PRs).
2. Run the work through Leitwerk. Do not write implementation code yourself.
3. Read the result. Check the review findings (see below).
4. Tell the human what happened. Ask for decisions. The human merges.

## Which command, when

- `leitwerk ticket --issue N`: one full vertical slice (planner, implementer, PR, reviewer).
  Use `--no-auto-merge` when the human wants to inspect the PR first.
  Test-first: when the issue has a label from `[implementation.test_first]` (default
  `type:slice`) or names `REQ-NNNN` IDs, `component-test-author` runs after the planner and
  commits blind tests under `tests/component` first. A passing component_test stage at that
  point is only a warning in the journal. The implementer may not change `tests/component`.
  The merge gate (`leitwerk/review`) fails when a requirement ID of the issue appears in no
  file under `tests/component`; with `contract_paths` set, only for PRs that touch them. The
  label `test-first:waived` on the issue skips trigger and gate. The ratchet metric
  `blind_component_requirements` may not decrease.
- `leitwerk proposal new "text"`: the entry for every new idea or change request. Triage
  classifies it. See Proposals below.
- `leitwerk task "text"` or `leitwerk task --issue N`: fast track for a small bugfix or
  maintenance change.
- `leitwerk run <role> --prompt "text"`: run one role once. Add `--skill NAME` for a skill
  and `--issue N` to bind the run to an issue. Use it to re-run a single step,
  for example `leitwerk run implementer --issue N --prompt "Fix finding F1: ..."`.
- `leitwerk run reviewer ...`: independent review of a PR.
- `leitwerk review-status --show`: show the `leitwerk/review` status of the PR head.
  `--approve --reason "..."` is a human override. Use it only when the human says so.
- `leitwerk fitness`: architecture rules and secret checks from `.leitwerk/config/fitness.toml`.
  There is no file size limit. Old `[size_limits]` keys are ignored.
- `leitwerk validate`: check files, line caps, prose rules, specs and registries.
- `leitwerk implementation-check --in-container`: run the project build, lint and tests.
- `leitwerk debt`: list shortcut markers. The quality check reviews each of them.
- `leitwerk dashboard --open`: HTML report with progress, board and traceability.
- `leitwerk status`: where the project stands now.
- `leitwerk protect`: set branch protection that requires the review gate. Use `--dry-run` first.
- `leitwerk doctor`: check the host setup.
- `leitwerk model-profile`: show or switch the model profile of the user.
- `leitwerk upgrade`: update managed files. Run `leitwerk validate` after it.

Use `leitwerk <command> --help` for all options.

## Proposals: the entry for every change

When the human says "let us change X" or "we need Y", do not edit `specs/` and do not guess
the level (vision, HLR, REQ, `spec.md`, ADR, ticket). Run
`leitwerk proposal new "<one sentence>"`. It opens a GitHub issue with the label `proposal`
and runs triage with the `discoverer` role. Triage posts a change package as an issue comment:
one draft per level and a machine-readable `# leitwerk:change-package` block with the levels,
the touched IDs, the route and the overlaps with other open proposals.

| Route | Meaning | Next step |
|---|---|---|
| `discover` | `discovery/vision.md` is still all `[OPEN]` | `leitwerk discover --proposal N` for a new project, or `leitwerk discover --catch-up --proposal N` when HLRs already exist |
| `shape` | Vision, HLR or ADR touched, or more than three REQs | `leitwerk shape N`, then the baseline candidate |
| `baseline` | Only REQ, `spec.md`, glossary or events | Candidate for the next freeze |
| `ticket` | The contract stays the same | `leitwerk task` after `accept` |
| `park` | An open question blocks the classification | Answer it, then `leitwerk proposal triage N` |

- `leitwerk proposal accept N` is the human's command. It adds the label `accepted`, and
  `baseline-next` when the package touches the contract. HLR drafts of the package are written
  verbatim to `specs/hlr.yaml` on the branch `proposal/N-slug` as a commit of the local Git
  user with `Proposal: #N`. A package's non-goals also go in `specs/hlr.yaml` if it includes
  HLR drafts or changes at the vision or HLR level. Ticket non-goals stay in the change
  package.
  Review and merge that branch like any other.
- `leitwerk proposal park N --question "..."` and `reject N --reason "..."` need the text.
- `leitwerk proposal list` shows the proposals by state and route.
- `leitwerk proposal new --from N` turns a clarification, defect or fast-track issue into a
  proposal. `--retro` records a change that was already made.
- `leitwerk discover` guides a new project through vision, event storming, glossary, the
  Baseline 1 scope cut and HLR drafts in the package. Side ideas become proposals of
  their own.
- `leitwerk discover --catch-up --proposal N` reconstructs the vision and event model from
  existing specs and design notes. The session asks about gaps, confirms the model with the
  human and keeps the existing scope, HLRs and glossary. After validation it re-triages
  proposal N.
- `leitwerk shape N` runs the interactive session that turns a large proposal into a brief,
  `discovery/initiatives/<slug>.md`: frame, placement, impact, 2 to 5 slices, a cost range and
  exactly one recommendation (go, go with slice 1, spike first, more discovery, park, no). It
  works on the branch `proposal/N-slug`, commits the brief there and posts the refined change
  package with a link. No tickets. `--dry-run` runs the session in a scratch checkout and
  keeps and posts nothing. Push the branch yourself.
- `leitwerk research "<question>" [--topic slug]` checks `discovery/research/<slug>.md`
  (valid, expired, missing, invalid) and runs the read-only `researcher` only when the file is
  missing, expired or invalid. The tool writes the findings, each with a source URL, and the
  expiry from `research_expiry_months` in `[discovery]` of `budgets.toml` (default 12).
- `leitwerk validate` checks `discovery/events.yaml` (IDs, references, triggers, glossary
  aliases) and reports the `[OPEN]` markers left in `vision.md`. It also checks briefs (every section,
  2 to 5 slices, one allowed recommendation, a change package block) and research files
  (question, source URLs, `created`, `expires`; expired is a warning). It resolves `source` of
  HLRs (`VIS-G<n>` anchors in the goals of `vision.md`, `PROP-<n>` by format, `INIT-<slug>`
  against `discovery/initiatives/`) and `domain_ref` of REQs (`CMD-` and `EVT-` IDs of
  `events.yaml`). A dangling link is an error; both fields are optional.

### The proposal gate

`pr-gate` runs `leitwerk proposal-guard --base --head --pr`. A PR that changes
`specs/hlr.yaml`, `specs/requirements.yaml`, `specs/spec.md`, `specs/adr/`,
`specs/glossary.yaml` or `discovery/vision.md` must name `Proposal: #N` at the start of a line
in the PR body or in a commit message. Issue N must carry the label `accepted`, set by someone
with write access (a later removal or a label from anyone else does not count). A diff that
only changes `specs/baseline.lock.json` is exempt. Put the line in the PR body, then rerun the
check or edit the body; the gate also runs on `edited`.

The gate always fails. There is no warning period, no date and no switch, and it does not depend
on the phase. The old keys `proposal_gate` and `proposal_gate_since` are ignored, and
`leitwerk upgrade` removes them.

`leitwerk baseline freeze` records the Git tree hash of `discovery/` in `baseline.lock.json`
(`discovery_tree`, informative, never verified) and checks discovery: `[OPEN]` markers left in
the vision, open hotspots that touch an HLR, new HLRs without `source`. They are warnings in
`concept` and `develop` and errors in `maintain`. An invalid `events.yaml` is always an error.

`leitwerk status` and the dashboard show the proposals by route, parked proposals that a model
change affects, open hotspots, `[OPEN]` markers, HLRs without `source`, retro proposals and
expired research.

## Handle review findings

1. Read each finding. Verify it against `specs/` first. A finding that contradicts the specs
   is wrong.
2. Give every rejected finding a reason. Write the reason in the PR or issue.
3. Pass the accepted finding texts inline in the implementer prompt. Role sandboxes cannot
   read GitHub. A prompt that only says "fix the review" gives the role nothing to work with.
4. Test files belong to the test author roles (`component-test-author`, `holdout-test-author`).
   Do not ask the implementer to edit them. Run the right test author role instead.
5. After the fix, run the reviewer again. A different role does the review.
6. Component test changes by the test author roles go into their own PR. The role path guard
   rejects test edits in an implementer PR.

Review depth: the reviewer holds realistic input to the full contract and exotic input only to
the safety guarantees (rule `04-review-depth.md`). Only `blocker` findings give
`changes_requested`. `major` and `minor` findings do not block the merge. Leitwerk collects them
in one issue, `[DEFECT] Review follow-ups for #N`. Plan that issue as normal work.

## Project phase

The phase says what the project is doing right now: `concept`, `develop` or `maintain`. It is a
setting of this checkout, stored in `.leitwerk/local.toml` and not committed (`leitwerk phase`).
`leitwerk status` shows it. Without a phase, `ticket`, `fly` and `task` stop with
`no phase set in this checkout: run leitwerk phase <name>`. The round limits are in `[phase]` of
`.leitwerk/config/budgets.toml`.

- `concept`: design the product (ideas, vision, HLRs, REQs, ADRs, glossary). No implementation:
  `leitwerk ticket`, `fly` and `task` stop. Discovery, research and proposals work as always.
- `develop`: build features fast and make them work flawlessly for real use. The reviewer goes
  over everything with a light touch. It checks that each acceptance criterion and `REQ-*`
  behavior works for realistic input, that the happy paths and the normal error paths are
  correct, and that nothing crashes or hangs. It does not hunt for corner cases. Corner cases it
  notices by the way are `major` or `minor` findings and land in the `deferred` follow-up. A
  blocker is only a missing acceptance criterion or `REQ-*` behavior, a crash or hang on
  realistic input, a security problem, or a failing build or test. Re-reviews are delta
  reviews. Test authors cover acceptance criteria, spec examples and normal error paths. The
  loop allows `develop_review_rounds` reviews (default 2).
- `maintain`: full review depth and `maintain_review_rounds` reviews (default 4). Test authors
  add boundary cases. Breaking a public interface (library API, CLI, file and config formats,
  exit codes, documented output formats) is a blocker unless an accepted ADR or a spec change
  authorizes it. Such a change needs a migration note.

In `develop`, API stability plays no role. Breaking changes are free. There are no deprecation
shims, compatibility layers, aliases or migration code, and the reviewer never flags a
compatibility break.

The phases are ordered: `concept`, `develop`, `maintain`. Moving down is always free. Moving up
needs the check on the way. A human decides. `leitwerk phase <name>` also refuses while work
runs: an issue is `status:in-progress` or `status:in-review`, or a `ticket/*` or `task/*` pull
request is open (in work mode `individual`, only yours). It lists each item. There is no force
flag. Without GitHub access it refuses too, because it cannot see the work.

Both phase checks look only at what changed since they last passed. Their record is
`.leitwerk/phase-checks.yaml`: Leitwerk writes it and a pull request carries each change. Nobody
edits it by hand. `leitwerk phase <target>` runs the check, files its findings as issues, opens
a pull request with the record and stops: fix the findings, merge the pull request, pull and run
the same command again. When nothing changed since the last pass, the check passes at once, so
going down and up again costs nothing.

- `concept` to `develop` needs the concept check. The spec-auditor checks each new or changed
  HLR, REQ, ADR and glossary term against the rest of the contract, and the discovery-auditor
  checks `discovery/` when it changed. The component-test-author derives test cases (Given, when, then)
  for the main flows of each changed REQ and writes no test code. Leitwerk records the cases per
  REQ, and the ticket that builds the REQ gets them as input. A new baseline is frozen when the
  contract changed (`--baseline NAME` sets its name, else the number of the last lock name is
  raised). Contradictions and REQs without any test case become issues labeled
  `concept-check`. The pull request is `phase: concept check`. It adds no tests, so its CI stays
  green.
- `develop` to `maintain` needs the quality check. It covers every built REQ without a valid
  quality pass and every change merged after a review in `develop` that names no REQ (the
  newest 100 merged pull requests). It triages first: one reviewer run rates the tests of up to
  20 REQs (skill `rate-test-maturity`). `sufficient` passes at once without a full code review,
  `gaps` and `none` get the full check: the reviewer reviews at full depth (skill
  `review-quality`) and the test author adds boundary and error tests. The `deferred`
  follow-ups of the REQ must be closed or labeled `accepted` in every case. Each blocker and
  major finding becomes a ticket labeled `quality`. A REQ gets its pass as soon as it has no
  open finding, so progress stays between runs. The pull request is `phase: quality check`.
- `concept` to `maintain` needs both checks, concept first.

A `quality` ticket is reviewed at `maintain` depth even in `develop`, and it keeps the quality
pass of its REQs. A ticket reviewed in `develop` takes the pass from the REQs it names. A ticket
reviewed in `maintain` gives it. Changing the text of a REQ voids its pass. The ticket branch
carries this bookkeeping in its own pull request.

`leitwerk phase` without an argument shows the phase and what each switch needs, without calling
an agent: for example `To maintain: quality check open for 156 REQs, 3 changes without REQ`.
Once REQs are rated it adds the split: `(rated: 120 sufficient, 30 gaps, 6 none; 36 need a full
check)`.
Offline it shows `unknown (GitHub not reachable)`. `leitwerk status` marks each built REQ
`[done ✓]` or `[done ○]`. `leitwerk gate pilot-exit` is gone: it stops and names
`leitwerk phase maintain`.

Switching down is allowed at any time, for example back to `develop` to start a larger new
feature track. `leitwerk phase pilot` stops and names `develop`.

A new project starts in `concept` (set by `init` in the checkout that created it). Other
checkouts have no phase until someone runs `leitwerk phase <name>` there. Worktrees that Leitwerk
starts for a ticket take the phase of the checkout that starts them. A review records the phase
it ran in, in the `leitwerk/review` status and in the ticket metrics.

The phase shows in the header line of `ticket`, `task`, `run`, `fly`, `baseline` and `release`, in
`leitwerk status` and in the dashboard.

## Build caches and worktrees

- Build caches are project config. `[cache] env` in `.leitwerk/config/implementation.toml` maps an
  environment variable to a directory in the main checkout, for example
  `{ CARGO_TARGET_DIR = ".cache/cargo-target" }` or `{ UV_CACHE_DIR = ".cache/uv" }`. Leitwerk
  creates it under `.cache/` (gitignored), binds it into the verify container and the `bwrap`
  sandbox and sets the variable. No entry, no cache. `[runtime]` lists host toolchain binds
  (`bwrap_binds`, `bwrap_rw_binds`), `path_prepend` and `env` for `bwrap`.
- `leitwerk upgrade` adds both tables to a project that uses cargo and reports its old cache
  under `~/.cache/leitwerk/cargo-target`. Delete that directory by hand when you like.
- Ticket worktrees live in `<parent of the checkout>/<repo name>-worktrees/`. Leitwerk removes
  them once the pull request of their branch is merged or closed, and warns when it cannot.

## Model profiles

Which model runs a role is chosen per workstation. The profiles are in the committed file
`.leitwerk/config/model-profiles.toml`. The selection is in `.leitwerk/local.toml`, which Git
ignores. `leitwerk model-profile` shows the active profile and the effective roles.
`leitwerk model-profile <name>` selects a profile from the next run, `--none` returns to the
project `roles.toml`, `--list` lists the profiles with their specs, `--migrate` rewrites old
`adapter`, `model`, `effort` rows to specs. The human decides the profile. Do not edit
`roles.toml` to change a model. Each profile must set one model spec (`maker:model@effort/harness`, for example
`anthropic:claude-opus-5-5@high/claude`) for every project role and keep the implementer on a different model than the reviewer and test authors.
`leitwerk validate` checks every role in every profile. Profiles do not inherit from each other or
name fallback profiles. When a run stops with exit code 3, it stays paused. The user can inspect
profiles with
`leitwerk model-profile --list` and select one explicitly. Built-in profiles include
`balanced-claude-openai`, `balanced-openai-gemini`,
`openai-heavy`, `claude-heavy`, `openai-only`, `claude-only`, and `cheap`.

## Project changes to managed files

Never edit the template text of `AGENTS.md`, rules, skills or role cards: `leitwerk upgrade` skips
a changed file, and `--force` loses the change. Put project text between
`<!-- leitwerk:project-begin -->` and `<!-- leitwerk:project-end -->` (the markers stay in place).
For role card lists use `project_mount_ro`, `project_mount_rw`, `project_hidden` and
`project_skills` in the front matter, for example `project_skills: [rust-idioms]`. Upgrade keeps
both and moves old extra list entries into the project keys. Extra lines in the `AGENTS.md`
layout section: `leitwerk upgrade --adopt-extra-lines` moves them into the block.
`AGENTS.md` may have 120 lines in total, and all project blocks together may have 40 lines
(`[line_limits] agents_md_project`). Leitwerk keeps its own part small.

## Handle gate:decision

The review round limit is the smaller of the phase rounds and `max_iterations_per_ticket`. At the
limit with blockers left, `leitwerk ticket` does not HALT. It labels the issue and the PR
`gate:decision`, comments the remaining blockers on the PR, leaves the PR open and exits with
code 5. The operator decides:

1. `leitwerk decide --issue N defer`: merge with follow-up. Use it only if no remaining blocker
   concerns a missing acceptance criterion. It files the blockers in a `deferred` issue, removes
   `gate:decision` and runs one confirmation review that does not report them again. If the
   reviewer approves, the review status passes and the human merges. In phase `maintain`,
   deferring blockers is refused.
2. `leitwerk decide --issue N fix`: one targeted fix. The implementer gets only the listed
   blockers, then one more review runs. If blockers remain, `gate:decision` is set again.

When the trusted gate marker lists no blockers, either action releases the gate and runs a
confirmation review. After approval, the human merges.

You never approve the PR yourself. The reviewer sets the review status.

## Write issues for new readers

Every issue you write or ask a role to write is for a developer who is new to the project. Use
plain English (about 80% ASD-STE100), explain terms and avoid internal jargon without
explanation.

## Resume after a HALT

A HALT (exit code 2, label `gate:halt`) means a human decision is needed.

1. Read the comment on the issue. It names the cause.
2. Fix the cause. This can be a spec change, a clarification answer or a fixed test.
   For a product contract change, update `specs/` or `specs/adr/` first (ask the human).
3. Remove the label: `gh issue edit N --remove-label gate:halt --add-label status:open`.
4. Re-run only the role that is needed. Do not repeat the full ticket loop.

## Spec contradictions

If specs, issue, plan or tests contradict each other, stop. Precedence is
`specs/hlr.yaml` > `specs/requirements.yaml` > `specs/adr/` > `specs/spec.md` > issue > plan.
Do not resolve the conflict yourself. Open an issue with the `clarification` label and ask
the human.

## The merge gate

- The commit status `leitwerk/review` must be `success` before a PR can merge.
- `leitwerk protect` makes GitHub enforce it with branch protection.
- A PR that changes nothing the review covers (no implementation changes) gets the status
  automatically.
- After "update branch" (main merged into the PR), the gate carries a `success` over to the new
  head when the PR's own change is unchanged (equal `git patch-id`). If the own change differs,
  the status stays missing and you must run the reviewer again.
- Only the human merges. You report that the PR is ready and wait.

## Git hygiene for agents

Create a branch from the remote default branch without tracking it:

```bash
git switch -c my-branch --no-track origin/main
```

Push with an explicit refspec:

```bash
git push -u origin HEAD:refs/heads/my-branch
```

With `push.default=upstream`, a branch created from `origin/main` would otherwise push to
`main`.

If `gh pr create` or `gh pr edit` fails, use the REST API:

```bash
gh api repos/<owner>/<repo>/pulls -f title="..." -f head=my-branch -f base=main -f body="..."
```

Rules:

- Never merge a PR.
- Never force-push without asking the human.
- Never rewrite commits that are already pushed.

## Exit codes and pauses

- 0: success.
- 1: error. Read the message and fix the cause.
- 2: HALT. A human decision is needed (see above).
- 3: PAUSED, provider quota or rate limit. Wait for the reset or choose a profile explicitly.
  Leitwerk does not switch profiles or retry the role automatically.
- 4: PAUSED, expired login. Run `leitwerk auth-agy` or `leitwerk auth-claude`.
- 5: DECISION, review round limit reached with blockers left (label `gate:decision`). See
  "Handle gate:decision" and run `leitwerk decide`.
