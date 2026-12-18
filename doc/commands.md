# Command reference

This page lists every `leitwerk` command, from the ones you use every day to the ones you run
once. It is written for the person who runs Leitwerk, or for the agent that runs it for you.
The facts come from `leitwerk --help`, the help of each command group and the source. When this
page and the help disagree, the help wins. A test keeps the command names on this page in step
with the CLI.

![Command map: look, shape the idea, fix the contract, build and release, plus settings, setup and CI only commands](../assets/leitwerk-commands.svg)

How to read the map: a filled pill is a daily command, a light pill is for now and then, an
outlined pill is rare and a dashed pill runs in CI. Every command in `leitwerk --help` is on the
map once.

Every command that works on a project takes `--repo-root <path>` (default: the project that
holds the current directory). The tables below leave it out.

## A normal day

About ten commands cover most days. Start with `status`, end with `journal`.

```bash
leitwerk status                       # where the project stands, and the next command to run
leitwerk phase                        # which phase this checkout is in
leitwerk proposal new "Compare two baselines and show what changed"
leitwerk proposal accept 41           # the human accepts the change package of proposal #41
leitwerk ticket --issue 12            # one slice: planner, implementer, PR, reviewer
leitwerk fly                          # all ready slices, in queue or fleet mode
leitwerk task "Fix crash on empty input and add a regression test"
leitwerk decide --issue 12 fix        # a ticket stopped with gate:decision: one targeted fix
leitwerk dashboard --open             # one HTML page with the whole project state
leitwerk journal --goal "Slice 12" --work "Ticket ran" --result "PR open" --next "Merge PR"
```

- `status` reads local files and GitHub. Add `--offline` to skip GitHub.
- `phase` without an argument shows the phase and what a switch would need. See
  [project phases](project-phases.md).
- `proposal new` captures a change and runs triage. The human runs `proposal accept`. See
  [discovery and proposals](discovery-and-proposals.md).
- `ticket` and `fly` stop in phase `concept`. In flight level `manual` use
  `ticket --no-auto-merge`, and the human merges.
- `task` is the fast track for small fixes. `--bugfix` adds a fail-to-pass regression probe.
- `decide` takes `defer` (merge with a follow-up issue) or `fix` (one targeted fix). Run it after
  exit code 5.
- `journal` without options prints the last three handoffs. With `--goal`, `--work`, `--result`
  and `--next` it appends one checkpoint.

## Commands by group

Columns: what the command is for, the subcommands and options that matter, who runs it (human,
operator agent, CI) and the phases where it matters. "All" means the phase does not change what
it does.

### Look

Read-only commands. Run them first and often.

| Command | What it is for | Subcommands and options | Who | Phases |
| --- | --- | --- | --- | --- |
| `leitwerk status` | Show phase, progress, KPIs and the one next command to run. | `--offline`, `--sync-github` (update the pinned status issue) | Operator, human | All |
| `leitwerk dashboard` | Write one self-contained HTML page of the project state, outside Git. | `--open`, `--offline`, `--out-file` | Human, operator | All |
| `leitwerk journal` | Read the last handoffs, or append one checkpoint. | `--last N`, `--goal`, `--work`, `--result`, `--next`, `--blockers` | Operator | All |
| `leitwerk guide` | Print the operator handbook for agents. | none | Operator | All |
| `leitwerk debt` | List shortcut markers in the code. Run it before `leitwerk phase maintain`. | none | Operator, human | All |

### Shape the idea

Work before the contract changes: capture, triage, discover, research.

| Command | What it is for | Subcommands and options | Who | Phases |
| --- | --- | --- | --- | --- |
| `leitwerk proposal new` | Capture a change as a proposal issue and run triage. | `--from N`, `--retro` (record a change that is already made), `--no-triage`, `--dry-run` | Operator, human | All |
| `leitwerk proposal triage` | Classify a proposal again and post a new change package. | `N`, `--dry-run` | Operator | All |
| `leitwerk proposal package` | Post a change package written by a discover session. | `N`, `--file` | Operator | All |
| `leitwerk proposal accept` | Accept the change package. HLR drafts go to `specs/hlr.yaml`. | `N` | Human | All |
| `leitwerk proposal park` | Park a proposal with its open question. | `N`, `--question` | Human | All |
| `leitwerk proposal reject` | Reject a proposal with a reason and close the issue. | `N`, `--reason` | Human | All |
| `leitwerk proposal list` | List proposals by state and route. | `--state` (open, parked, accepted, rejected, closed) | Operator, human | All |
| `leitwerk discover` | Interactive session for vision, event model, glossary and HLR drafts. | `--proposal N`, `--catch-up` (derive from existing specs), `--dry-run` | Human with an agent | concept |
| `leitwerk shape` | Turn a large proposal into a brief with slices, a cost range and one recommendation. | `N`, `--dry-run` | Operator | All |
| `leitwerk research` | Check `discovery/research/` for the question. Run the researcher only if needed. | `QUESTION`, `--topic`, `--dry-run` | Operator | All |
| `leitwerk grill` | Interactive grilling session on `specs/hlr.yaml`. | `--dry-run` | Human with an agent | concept |

### Fix the contract

The contract is everything under `specs/`. These commands check it and freeze it.

| Command | What it is for | Subcommands and options | Who | Phases |
| --- | --- | --- | --- | --- |
| `leitwerk validate` | Validate `specs/` and the factory files. | none | Operator, CI | All |
| `leitwerk baseline freeze` | Freeze the contract into `specs/baseline.lock.json`. | `--baseline NAME` (required) | Operator, human | concept to develop |
| `leitwerk baseline check` | Check that `specs/` still matches the frozen baseline. | none | Operator, CI | develop, maintain |
| `leitwerk create-issues` | Create the slice issues from validated ticket-slicer JSON. | `--from FILE`, `--milestone`, `--dry-run` | Operator | develop |

`leitwerk phase develop` runs the concept check and freezes a baseline for you. Use
`baseline freeze` by hand only when you freeze a new baseline inside a phase.

### Build

Run slices and check the result.

| Command | What it is for | Subcommands and options | Who | Phases |
| --- | --- | --- | --- | --- |
| `leitwerk ticket` | Run one slice: planner, implementer, PR, reviewer, with a 3-strikes HALT. When the issue already has an open PR that only lacks a finished agent review (for example after a quota pause), only the review runs again. | `--issue N` (required), `--no-auto-merge`, `--no-github`, `--dry-run`, `-q` | Operator | develop, maintain |
| `leitwerk fly` | Run the ready slices of the DAG in `queue` (one by one) or `fleet` (in parallel) mode. | `--milestone`, `--once`, `--stop-on-halt`, `--max-parallel`, `--dry-run` | Operator | develop, maintain |
| `leitwerk task` | Fast-track one-shot fix: implement, fitness, review. Runs in its own worktree on origin/main and commits before the review. | `PROMPT`, `--issue N`, `--bugfix`, `--local`, `--dry-run`, `--max-files`, `--max-lines` | Operator | develop, maintain |
| `leitwerk decide` | Resolve a ticket that stopped with `gate:decision`. | `defer` or `fix`, `--issue N` (required), `--no-auto-merge` | Human decides, operator runs | develop, maintain |
| `leitwerk fitness` | Run the architectural fitness functions and secret scans. | `--json`, `--no-commands` | Operator, CI | All |
| `leitwerk implementation-check` | Run the commands of `.leitwerk/config/implementation.toml`. | `--stage` (repeat: setup, lint, build, unit_test, component_test), `--in-container`, `--build` | Operator, CI | develop, maintain |
| `leitwerk review-status` | Show or override the `leitwerk/review` commit status that gates merging. | `--pr`, `--show`, `--approve --reason`, `--skip-unreviewed` (CI) | Human, CI | develop, maintain |
| `leitwerk run` | Run one role with a prompt in its sandbox. | `ROLE`, `--prompt`, `--skill`, `--issue`, `--dry-run` | Operator | All |

### Release

| Command | What it is for | Subcommands and options | Who | Phases |
| --- | --- | --- | --- | --- |
| `leitwerk release check` | Build the release candidate, run the holdouts, write `evidence.json`. | `--milestone`, `--out-dir` (both required), `--holdout-root` | CI, operator | develop, maintain |
| `leitwerk security advisories` | Run the advisory scan. A non-zero exit is a finding and opens or updates an issue. | `--in-container`, `--no-issue` | CI | All |
| `leitwerk security sbom` | Run the SBOM command and check that it wrote the SBOM file. | `--in-container` | CI | All |
| `leitwerk security enabled` | Exit 0 when the scan command is configured. | none | CI | All |
| `leitwerk security sbom-file` | Print the configured SBOM file path. | none | CI | All |
| `leitwerk ratchet check` | Compare the observed metrics with the ratchet baseline. | `--metrics-file`, `--metrics-json`, `--allow-override` | CI, operator | All |
| `leitwerk ratchet update` | Raise the ratchet baseline to the observed metrics. | `--metrics-file`, `--metrics-json` | Operator | All |

### Setup

Run once per project or per machine. `upgrade` and `doctor` come back after a Leitwerk update.

| Command | What it is for | Subcommands and options | Who | Phases |
| --- | --- | --- | --- | --- |
| `leitwerk init` | Create the Leitwerk shell in a repository. | `--runtime`, `--forge`, `--setup-forge`, `--protect-branch`, `--build-containers`, `--target-dir` | Human | Before any phase |
| `leitwerk init-github` | Create the GitHub labels Leitwerk uses. | none | Human | All |
| `leitwerk protect` | Protect the default branch: PR required, review gate, no force push. | `--dry-run`, `--show`, `--branch` | Human | All |
| `leitwerk upgrade` | Upgrade the managed files. Specs, code and skills stay as they are. | `--leitwerk-ref`, `--force`, `--adopt-extra-lines` | Human, operator | All |
| `leitwerk doctor` | Check that the tools Leitwerk needs are installed. | none | Human, operator | All |
| `leitwerk auth-claude` | One-time interactive Claude login into the factory home. | none | Human | All |
| `leitwerk auth-agy` | One-time interactive agy login into the factory keyring. | none | Human | All |
| `leitwerk build-containers` | Build the base images and the project toolchain layer. | `--target` (all, agent, verify), `--runtime` | Human, operator | All |
| `leitwerk bootstrap-skills` | Guided interview that adds stack, security and testing skills. | `--dry-run` | Human with an agent | All |
| `leitwerk selftest` | Check the sandbox and the role cards of this project. | `--allow-no-podman` | Operator, CI | All |

### CI only

These commands run in the reusable workflows. You rarely call them by hand.

| Command | What it is for | Subcommands and options | Who | Phases |
| --- | --- | --- | --- | --- |
| `leitwerk path-guard` | Enforce the write boundaries of a role on a git diff range. | `--role`, `--base`, `--head` (all required) | CI | All |
| `leitwerk validate-diff` | Check that a role changed only the paths it may write. | `--role`, `--base`, `--head` (all required) | CI | All |
| `leitwerk proposal-guard` | Fail a PR that changes the contract or the vision without an accepted proposal. | `--base`, `--head`, `--pr` (all required) | CI | All |
| `leitwerk sync-snapshot` | Export the issues of a milestone to a JSON file. | `--milestone`, `--out-file` (both required) | CI | All |
| `leitwerk report build` | Build `report.json` and `report.md` for a pull request. | `--out-json`, `--out-md` (required), `--baseline`, `--base-ref` | CI | All |
| `leitwerk report comment` | Create or update the one sticky report comment on a PR. | `--pr`, `--body-file` (both required) | CI | All |
| `leitwerk report baseline` | Download the `report.json` of the newest report artifact of a branch. | `--out` (required), `--branch` | CI | All |
| `leitwerk report enabled` | Exit 0 when the report is configured. | none | CI | All |

## Checkout settings

Five commands show or change a setting of this checkout. Without an argument they show the
current value. A setting is either local (file `.leitwerk/local.toml`, not committed, per
checkout and per workstation) or part of the project (committed under `.leitwerk/config/`).

| Command | Values | Stored in | Environment override |
| --- | --- | --- | --- |
| `leitwerk phase` | `concept`, `develop`, `maintain`. No default: a checkout without a phase has none. | `.leitwerk/local.toml`, key `phase` | `LEITWERK_PHASE` (set for ticket worktrees) |
| `leitwerk flight-level` | `manual`, `queue`, `fleet`. Options: `--max-parallel` (1 to 8), `--auto-merge` or `--no-auto-merge`, `--check-path-disjoint` or `--allow-path-overlap`. | `.leitwerk/config/budgets.toml`, section `[flight]` (committed) | none |
| `leitwerk work-mode` | `individual` (default) or `all`. | `.leitwerk/local.toml`, key `work_mode` | `LEITWERK_WORK_MODE` |
| `leitwerk model-profile` | A profile name from `model-profiles.toml`. `--list`, `--none` (use `roles.toml` as is), `--migrate`. | Profiles: `.leitwerk/config/model-profiles.toml` (committed). Selection: `.leitwerk/local.toml`, key `model_profile` | `LEITWERK_MODEL_PROFILE` |
| `leitwerk runtime` | `podman`, `bwrap`, `unboxed`. `--unsafe` is required for `unboxed`. | `.leitwerk/config/budgets.toml`, section `[container]` (committed) | none |

The environment beats `local.toml`. The phase needs checks when you move up, see
[project phases](project-phases.md). `ticket`, `fly` and `task` read the phase and the flight
level, so a wrong value changes what they do.

## Exit codes

All commands use the same codes. A command that has a narrower meaning says so in its own help.

| Code | Meaning | Where |
| --- | --- | --- |
| 0 | Done, or the check passed. | All commands |
| 1 | The command failed, a check failed or a switch was refused. | All commands |
| 2 | Usage error, a renamed command, or a broken configuration. `ticket` and `task` also use 2 for a HALT (`gate:halt`). `fly` uses 2 when a slice stopped. `report enabled` and `security enabled` use 2 for a broken config. | `ticket`, `task`, `fly`, `report`, `security`, renamed commands |
| 3 | Pause: provider quota or rate limit. Wait for the reset and run again. | `ticket`, `decide`, `run`, `fly`, `phase`, `proposal` |
| 4 | Pause: expired OAuth login. Run `leitwerk auth-claude` or `leitwerk auth-agy` and run again. | `ticket`, `decide`, `run`, `fly`, `phase`, `proposal` |
| 5 | `gate:decision`: the review round limit is reached with blockers left. The PR stays open. The human chooses `leitwerk decide --issue N defer` or `fix`. | `ticket`, `decide` |

Some commands hand on the exit code of the program they run: `implementation-check` returns the
code of the failing command, and `shape` returns the code of its session.

## Renamed commands

Since 0.25.0 the old `leitwerk gate ...` commands are hidden. Each prints one line that names
the new command and exits with code 2. There are no aliases. Options and output of the new
commands are the same as before.

| Old command | New command |
| --- | --- |
| `leitwerk gate entry` | `leitwerk baseline freeze` |
| `leitwerk gate ticket` | `leitwerk baseline check` |
| `leitwerk gate exit` | `leitwerk release check` |
| `leitwerk gate pilot-exit` | `leitwerk phase maintain` |
