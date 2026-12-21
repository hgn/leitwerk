# Leitwerk

> **Specification-driven software engineering with autonomous AI agents.**

**Leitwerk** is an open-source implementation of an **automated agentic software factory** for any programming language. You define what the software must do and set the engineering guardrails; Leitwerk orchestrates independent AI agents to plan, build, test, review, and deliver verified pull requests, one task at a time or in parallel.

### Why Leitwerk Exists

Standard AI coding assistants (chat windows, autocomplete, interactive IDE prompts) still leave **you** as the bottleneck: you prompt every step, watch the output, run checks, and stitch pull requests together by hand. Leitwerk shifts your role from writing boilerplate line by line to **owning requirements, architecture, and final release decisions**.

At the same time, simply letting coding agents run unattended fails in predictable ways: agents grade their own homework, edit tests to make checks pass, burn tokens in endless retry loops, leak secrets, or let architecture rot over time. Leitwerk combines **automated delivery** with **deterministic engineering guardrails**:

- **Locked requirements:** You write and approve the specifications. Coding agents can read them, never rewrite them.
- **Independent second-model review:** One AI model writes the code; a different AI model audits requirements, writes blind tests, and reviews every change. One provider is enough.
- **Hidden acceptance tests:** Final end-to-end tests stay completely out of the coding agent's sight until release checks run.
- **Automated architecture and secret checks:** Fast, deterministic rules check file sizes, module boundaries, anti-patterns, and leaked secrets before any code is pushed or reviewed.
- **Right-sized workflows:** Use the full spec-driven pipeline for new features, or a single one-shot command (`leitwerk task`) for small bugfixes and maintenance tasks.
- **Configurable safety and speed:** Pick your isolation runtime (`podman`, `bwrap`, or `unboxed`) and automation level (manual, sequential queue, or parallel worktrees).
- **Install once, reuse across projects:** Keep the engine in one central `uv` CLI (`leitwerk`). Implementation repositories hold only their own specs, code, and toolchain, and pull updates with `leitwerk upgrade`.
- **One entry for every change:** Ideas do not arrive sorted. `leitwerk proposal new "<one sentence>"` takes any idea, works out which levels it touches (vision, HLR, REQ, ADR, spec, or none), and picks the path. No contract change merges without an accepted proposal.

### How Work Flows Through Leitwerk

![Leitwerk phases: propose, discover, specify, freeze, slice, build, release, with the project phase moving from concept to maintain](assets/leitwerk-phases.svg)

Every idea enters as a **proposal** (1). Triage reads it against the vision, the event model and the specs and turns it into a change package: one draft per level it touches. A project with nothing yet goes through **discovery** (2) first: vision, a lean event storming, the domain glossary and a Baseline 1 scope cut. Large proposals are shaped into slices with a cost range and one recommendation. The human writes the **specification** (3) from there and **freezes** it as a baseline (4). Frozen specs are **sliced** into tickets and blind tests (5), **built** test-first with independent review (6) and **released** through hidden acceptance tests (7). Anything new that comes up on the way (an idea, a clarification, a gap in the spec) goes back through a proposal; a proposal that leaves the contract unchanged goes straight to a ticket. Underneath, the project is in one of three phases, `concept`, `develop` or `maintain`, and moving up needs a phase check.

The design behind stages 1 and 2 is in [doc/discovery-and-proposals.md](doc/discovery-and-proposals.md).

The project phases `concept`, `develop` and `maintain` replace `pilot` and `maintain` (since 0.23.0), with one command to switch. Moving up needs the concept check or the quality check (since 0.24.0). Why, how to switch and what changes is in [doc/project-phases.md](doc/project-phases.md).

![Project phases concept, develop and maintain: moving down is free, moving up needs the concept check and the quality check](assets/leitwerk-project-phases.svg)

### Commands

Every command, grouped by what you do and sorted from daily to rare, is in the
[command reference](doc/commands.md): a normal day, one table per group, the settings of a
checkout, the exit codes and the renamed commands.

![Command map: look, shape the idea, fix the contract, build and release, plus settings, setup and CI only commands](assets/leitwerk-commands.svg)

---

## 1. Getting Started: Two Entry Paths

Leitwerk is **primarily designed and optimized for new projects (Path A)**. Adopting an existing repository (Path B) is supported, but requires upfront structural and specification preparation before automated tasks run cleanly.

### Path A (Primary, Recommended): Starting a New Project (Greenfield)

```bash
# 1. Install the Leitwerk CLI once (or run directly via uvx)
uv tool install git+https://github.com/hgn/leitwerk@v0.13.0

# 2. Initialize a new repository and bootstrap Leitwerk (pure Python, no shell scripts)
mkdir my-project && cd my-project
git init -b main

# Interactive wizard (asks for runtime, forge, forge owner, and forge label setup):
leitwerk init

# Or explicit non-interactive setup (choose your isolation level upfront):
#   Podman (full container isolation; builds layered containers automatically):
leitwerk init --runtime podman --forge github --forge-owner @your-handle --setup-forge
#   Bubblewrap (fast Linux kernel sandbox, no container image build):
leitwerk init --runtime bwrap --forge github --forge-owner @your-handle --setup-forge
#   Unboxed (zero-setup host run, uses existing CLI logins directly, no sandbox):
leitwerk init --runtime unboxed --unsafe --forge github --forge-owner @your-handle --setup-forge

# 3. Verify your selected runtime and isolation locks
leitwerk doctor
leitwerk selftest

# 4. Complete one-time isolated OAuth logins (skip if using '--runtime unboxed --unsafe')
leitwerk auth-agy
leitwerk auth-claude

# 5. See where the project stands and follow the exact next command
leitwerk status
leitwerk dashboard --open
```

> [!TIP]
> `--runtime podman` automatically builds the layered project containers (`--no-build-containers` skips the build). `--forge` accepts `github` or `none` today and reserves `gitlab`, `gitea`, and `jira` for future forge adapters. You can switch runtimes at any time with `leitwerk runtime`.

### Path B (Secondary): Onboarding an Existing Repository (Brownfield)

> [!NOTE]
> Existing repositories are **not** Leitwerk's primary optimization target. Because Leitwerk enforces strict path boundaries, frozen specifications, and isolated build/test seams, prepare an existing codebase before running automated tasks.

Complete these manual preparation steps after installing `leitwerk` and running `leitwerk init` on a branch of your existing repository:

1. **Align directory boundaries (`implementation/` and `tests/component/`):**
   - Leitwerk's mount matrix and host path guards assume application code and unit tests live under `implementation/` and black-box component tests live under `tests/component/`.
   - Move existing source trees into `implementation/` (or plan a clean migration PR) so coding agents only ever receive write access to `implementation/`.
2. **Backfill the binding contract (`specs/`):**
   - Capture the existing product's core goals and non-goals in `specs/hlr.yaml`.
   - Record settled tech-stack and architecture choices as `accepted` ADRs in `specs/adr/`, and turn key layer boundaries into deterministic rules in `.leitwerk/config/fitness.toml`.
   - Define domain terms in `specs/glossary.yaml`, derive requirements for upcoming work, and freeze Baseline 1 with `leitwerk baseline freeze --baseline baseline-1`.
3. **Wire your existing runtime and build environment:**
   - **Full container isolation (`podman`):** Port compilers and SDKs from your existing `Dockerfile`, devcontainer, or CI setup into the project-owned `.leitwerk/containers/Containerfile.toolchain`, then run `leitwerk build-containers`.
   - **Reuse your host toolchain immediately:** Switch to `leitwerk runtime bwrap` (Linux kernel sandbox, no image build) or `leitwerk runtime unboxed --unsafe` (direct host execution, no sandbox).
   - Map your existing lint, build, and test commands into `.leitwerk/config/implementation.toml` and verify with `leitwerk implementation-check --in-container --build` (or `leitwerk implementation-check` on host).
4. **Reconcile existing GitHub Actions workflows:**
   - `leitwerk init` installs thin reusable workflow wrappers (`pr-gate.yml`, `ci.yml`, `nightly.yml`, `release.yml`, `dispatch.yml`). Review your pre-existing `.github/workflows/` files to avoid duplicate CI jobs or conflicting required check names.
   - Push the isolated orphan branch `holdout/main` (`git push origin holdout/main`).
5. **Start conservatively:**
   - Start with small maintenance PRs via `leitwerk task` or manual Feature Slices (`leitwerk ticket --issue <nr> --no-auto-merge`) until the contract, toolchain, and review loop are proven on your codebase.

### Upgrading Leitwerk in Any Project
Pull future factory improvements without touching `specs/`, `implementation/`, `Containerfile.toolchain`, `implementation.toml`, `fitness.toml`, `ratchet.json`, or custom skills:

```bash
uv tool upgrade leitwerk
leitwerk upgrade
```

### Project changes to managed files
`leitwerk upgrade` skips a managed file that you changed, so template updates never reach it. Put project changes into the parts that upgrade keeps. There are two mechanisms.

**Protected blocks** (Markdown files: `AGENTS.md`, rules, skills, role cards). Write your text between the two marker lines. Upgrade renders the new template and puts your block text back. `AGENTS.md` may have 120 lines in total and all its project blocks together 40 (`[line_limits] agents_md_project`); Leitwerk keeps its own part under 80 lines so your blocks keep their room. A file whose only changes are inside blocks counts as unmodified and is updated.

```markdown
- `.agents/`: Rules (`rules/`), role cards (`roles/`), skills (`skills/`).
<!-- leitwerk:project-begin -->
- `docs/`: Project documentation (read-only for implementers).
<!-- leitwerk:project-end -->
```

**Project keys in role cards.** A list cannot sit in an HTML comment, so a role card has the keys `project_mount_ro`, `project_mount_rw`, `project_hidden` and `project_skills`. Leitwerk adds them to the template lists when it loads the card (template entries first, no duplicates), and `leitwerk validate` checks the result.

```yaml
skills: [implement-ticket, systematic-debugging, verification-before-completion, token-efficiency]
project_skills: [rust-idioms, security-review]
project_mount_ro: [docs]
```

Changes outside the blocks and keys keep the old behavior: upgrade skips the file and reports it, and `--force` overwrites it (blocks and keys stay even then).

Migration for older projects: when a role card differs from the new template only by extra list entries, upgrade moves them into the project keys and reports it. Extra lines in the `AGENTS.md` section "Layout and Boundaries" are reported but not moved. Run `leitwerk upgrade --adopt-extra-lines` to move them into the first block.

---

## 2. Two Daily Working Modes: Full Spec Flow vs. Fast-Track

Not every change needs a full specification freeze. Leitwerk gives you two disciplined paths so you never feel forced to bypass the factory for a small fix:

| Mode | Command | Best For | Pipeline | Merge Policy |
| :--- | :--- | :--- | :--- | :--- |
| **Fast-Track (One-Shot)** | `leitwerk task "..."` or `leitwerk task --issue <nr>` | Small bugfixes, chores, refactors (`<= 8` files, `<= 300` diff lines) | `implementer` -> scope guard -> `fitness` & secret scan -> second-model `reviewer` (max 2 attempts) | **Always human merge** (`require_human_merge = true`) |
| **Full Spec Workflow** | `leitwerk ticket --issue <nr>` or `leitwerk fly` | New features, baselines, multi-Feature-Slice architecture work | Frozen `specs/` -> `planner` -> `implementer` -> `fitness` & secret scan -> second-model `reviewer` -> hidden `holdout/main` at release | Manual (`--no-auto-merge`) or auto-merge on approval |

### Fast-Track One-Shot Tasks (`leitwerk task`)
Fix a bug or run a small refactor in a single command without running `ticket-slicer`, without re-freezing `baseline.lock.json`, and without a separate planner step:

```bash
# Run a bugfix with independent fail-to-pass regression verification (base vs. fix)
leitwerk task --bugfix "Fix crash on empty CSV input and add regression test"

# Run directly from an existing GitHub bug report issue (auto-enables fail-to-pass for type:defect)
leitwerk task --issue 14

# Preview scope caps or keep changes on a local task/* branch only
leitwerk task "Clean up parser error messages" --dry-run
leitwerk task "Clean up parser error messages" --local
```

Fast-track is **never** an unguarded backdoor:
- `specs/` and `specs/adr/` remain strictly read-only. If a task requires changing requirements or architecture, the agent or reviewer halts and points you to the full spec workflow.
- Hard deterministic limits in `.leitwerk/config/budgets.toml` (`[fast_track]`: `max_changed_files = 8`, `max_diff_lines = 300`, `max_iterations = 2`) halt oversized changes **before** spending review tokens.
- **Independent bugfix regression probe (`--bugfix` / `type:defect`):** For bugfixes (not pure refactorings), Leitwerk runs the new regression test twice: once against the unfixed base commit in a temporary worktree and once against the fix. Both outputs go to the second-model reviewer; a build or setup error does not count as reproduction, and a test that passes on both versions triggers a revision request.
- A task runs in its own worktree `leitwerk-task-<id>-*` (next to the ticket worktrees, started from `origin/main`), so the checkout you start it in is never edited, whatever branch it has. The change is committed and the PR opened before the review, so `leitwerk/review` is set on the reviewed commit.
- Deterministic fitness checks and secret scanning run before any push or review, and a different AI model explicitly reports `Spec/ADR impact` in the review summary. Every `[FAST-TRACK]` PR includes a human merge checklist to catch subtle spec or ADR follow-ups before merging.

### Which Path Should I Use? (Typical Everyday Patterns)

Not sure which row fits? Run `leitwerk proposal new "<one sentence>"`: triage classifies the idea and picks the path, including "contract unchanged, straight to a ticket".

| Situation | Path to Use | Concrete Examples | How Specs and ADRs Stay in Sync |
| :--- | :--- | :--- | :--- |
| **Below the specification threshold** (no change to external behavior, interfaces, or architecture) | **Fast-Track** (`leitwerk task`) | - Fix a crash on empty CSV input + regression test<br>- Fix an off-by-one bug against an existing requirement<br>- Split an oversized internal file or clean up helper functions<br>- Fix a flaky unit test or compiler warning | `specs/` stays `:ro`; second-model reviewer states `Spec/ADR impact`; human merge checklist confirms zero drift |
| **New feature or changed external behavior** (CLI flags, APIs, file formats, user flows) | **Full Spec Workflow** (start with `leitwerk proposal new`) | - Add a new `export --format reqif` command<br>- Change an existing API schema or error contract<br>- Add a new UI view or search filter | `leitwerk proposal new` -> triage and shape -> `proposal accept` -> `leitwerk grill` -> `consistency-check` -> freeze next baseline (`baseline-2`) -> slice & blind tests -> `leitwerk ticket` / `leitwerk fly` |
| **Architectural or dependency change** (new database, framework, library, or module boundary) | **Full Spec Workflow** (start with an ADR) | - Introduce SQLite or Postgres storage<br>- Add a major third-party library<br>- Split a monolith into `core/` and `ui/` layers | `leitwerk proposal new` (triage drafts the ADR) -> write or supersede the ADR in `specs/adr/` -> add deterministic boundary rule in `.leitwerk/config/fitness.toml` -> freeze baseline -> run tickets |
| **Large multi-module refactoring** (`> 8` files or `> 300` diff lines) | **Full Spec Workflow** (Feature Slice tickets) | - Reorganize package layout across 20 files<br>- Migrate internal data structures across modules | Break into small dependency-ordered slice tickets so each PR stays reviewable and testable |
| **Fast-track task unexpectedly grows into a spec/ADR change** | **Escalate to Full Spec Workflow** | - A "quick bugfix" reveals an undefined edge case or requires a new dependency | Agent/reviewer halts (or you spot it in the PR checklist) -> `leitwerk proposal new --from <issue>` -> record the accepted decision in `specs/` or `specs/adr/`, then continue |

---

## 3. The Specification Chain: From Intent to Frozen Contract

Newcomers often ask what belongs in `specs/hlr.yaml`, when to write an ADR, and why `requirements.yaml` and `spec.md` both exist. Each file lives at one clear abstraction level, with strict conflict precedence (**`hlr.yaml` > `requirements.yaml` > `specs/adr/` > `spec.md`**):

```mermaid
flowchart LR
  HLR["1. specs/hlr.yaml<br/>Human: What & Why + Non-Goals"]
  A1["review-hlr<br/>(2nd Model Audit)"]
  GL["2a. specs/glossary.yaml<br/>Shared Terms & Forbidden Aliases"]
  ADR["2b. specs/adr/NNNN-*.md<br/>Hard Architecture Decisions"]
  REQ["3. specs/requirements.yaml<br/>Atomic, Testable REQ-NNNN"]
  SPEC["4. specs/spec.md<br/>CLI, Schemas, Flows, Test Seams"]
  A2["consistency-check<br/>(2nd Model Audit)"]
  LOCK["Baseline freeze: baseline.lock.json<br/>SHA-256 Frozen Contract"]

  HLR --> A1 --> GL
  A1 --> ADR
  GL --> REQ
  ADR --> REQ
  REQ --> SPEC --> A2 --> LOCK
```

### Before the Chain: Discovery and Proposals

The chain below is the contract. What feeds it lives next to it in `discovery/`: `vision.md` (problem, users, goals, non-goals), `events.yaml` (a lean event storming with open hotspots), `initiatives/` (shaped proposals) and `research/` (cited findings with an expiry date). `discovery/` keeps evolving after a freeze; `baseline freeze` records its Git tree hash in `baseline.lock.json` as the origin of the baseline. HLRs point back with `source`, REQs with `domain_ref`.

Every change to the contract files (`specs/hlr.yaml`, `requirements.yaml`, `spec.md`, `adr/`, `glossary.yaml`) or `discovery/vision.md` needs an accepted proposal. `pr-gate` runs `leitwerk proposal-guard`: the PR body or a commit names `Proposal: #N`, and the issue carries `accepted`, set by someone with write access. A freeze that only updates the baseline lock is exempt. The check always fails: there is no warning period and no date switch, and it does not depend on the phase. Defects and contract-neutral work do not need one. Details, the triage questions and two worked walkthroughs (a new project, new features in a running project) are in [doc/discovery-and-proposals.md](doc/discovery-and-proposals.md).

### What Is Each File For?

| File | Owner | Abstraction Level | Purpose | Change Rule |
| :--- | :--- | :--- | :--- | :--- |
| **`specs/hlr.yaml`** | **Human** | Product outcomes (*What & Why*) | 4 to 8 high-level goals + explicit `non_goals`. Free of tech stack, CLI flags, or schemas. | Human-only; audited by `review-hlr` |
| **`specs/glossary.yaml`** | Human + `specifier` | Domain vocabulary | Canonical terms + `forbidden_aliases` checked deterministically across all specs by `leitwerk validate`. | Extended whenever new domain terms appear |
| **`specs/adr/NNNN-*.md`** | Human + `specifier` | Hard architecture choices (*How, structurally*) | Tech stack, module boundaries, wire/storage formats, and rejected alternatives (`<= 60` lines each). | **Immutable once `accepted`**; replace via `supersedes:` |
| **`specs/requirements.yaml`** | `specifier` (Human reviews) | Atomic contract (`REQ-NNNN`) | One measurable behavior per ID, linked via `parent_id` to an `HLR-NNNN` with `unit`, `component`, or `acceptance` verification level. | Frozen at the baseline freeze; 100% mapped to `hlr.yaml` and `spec.md` |
| **`specs/spec.md`** | `specifier` (Human reviews) | Concrete interfaces | Numbered user flows, exact CLI flags, exit codes, file/JSON schemas, error rules, ADR links, and test seams. | Frozen at the baseline freeze; `## Open Questions` must be `None.` |
| **`specs/baseline.lock.json`** | `leitwerk baseline freeze` | Cryptographic lock | SHA-256 hashes of every file in `specs/` so coding agents build against an unchanging target. | Re-freeze as `baseline-2` when implementation scope changes |

### When Should I Write an ADR (and When Not)?

You do **not** need one ADR per HLR. Most projects start Baseline 1 with **2 to 4 ADRs**:
- **Write an ADR when** a decision is expensive to reverse later and involves real rejected alternatives: programming language and workspace layout, persistence or file format (for example Git plain text vs. SQLite), wire/token grammar, authentication model, or a major dependency/framework.
- **Do not write an ADR for** ordinary product features, CLI flag names, JSON field names, or single-function implementation details. Those belong in `specs/requirements.yaml` and `specs/spec.md`.
- **Pair key ADRs with `leitwerk fitness`:** Whenever an ADR defines a hard boundary (for example "core library never imports UI or terminal I/O"), add a matching rule in `.leitwerk/config/fitness.toml` so CI enforces it deterministically.

### Practical Mini-Example (One Feature Through the Whole Chain)

Suppose you are building a small offline CSV validator CLI:

1. **`specs/hlr.yaml` (What & Why, tech-free):**
   ```yaml
   hlr:
     - id: HLR-0001
       title: Validate UTF-8 CSV files offline
       statement: Validate local CSV files offline against a column schema and exit non-zero on any malformed row.
   non_goals:
     - No Excel (.xlsx) import or network schema fetching in Baseline 1.
   ```
2. **`specs/glossary.yaml` (Exact terms):**
   ```yaml
   terms:
     - term: schema file
       definition: Plain-text JSON file declaring required CSV column names and types.
       forbidden_aliases: [column db, mapping sheet]
   ```
3. **`specs/adr/0001-rust-single-binary.md` (Hard architectural choice, once per stack):**
   > **Decision:** Build in Rust as a library crate (`csvcheck-core`) plus thin CLI (`csvcheck-cli`) shipping as one offline executable. **Rejected:** Python script (requires target runtime).
4. **`specs/requirements.yaml` (Atomic, testable child of `HLR-0001`):**
   ```yaml
   requirements:
     - id: REQ-0001
       parent_id: HLR-0001
       title: Report missing required CSV columns with exit code 1
       statement: Check the CSV header row against the schema file and exit 1 on stderr if any required column is missing.
       verification: component
       criterion: Missing-column fixture prints the missing column name on stderr and returns exit code 1.
   ```
5. **`specs/spec.md` (Exact contract & test seam):**
   > CLI: `csvcheck --schema <schema.json> <input.csv>` -> exit `0` valid, `1` data/schema violation (`ERROR: missing column '<name>'` on `stderr`), `2` unreadable file or invalid JSON. Component test seam: `tests/component/` verifies `REQ-0001`.

---

## 4. Repository Layout and Pluggable Isolation Runtimes

![Repository layout and Rootless Podman container isolation](assets/repo-and-isolation.png)

`leitwerk init` creates a clean, minimal structure inside your implementation repository while keeping the engine itself inside `hgn/leitwerk`:

```text
your-project/                       # Branch: main
├── AGENTS.md                       # <= 120 lines, project blocks <= 40: entry point, standard commands
├── README.md                       # Product overview
├── .agents/                        # Managed core rules/roles/skills + your project-specific skills
│   ├── rules/                      # 4 always-on base rules (<= 50 lines/file)
│   ├── roles/                      # 11 role cards (YAML mounts + skills, <= 40 lines)
│   └── skills/<name>/SKILL.md      # 24 core skills + project stack/security/testing skills
├── .github/                        # Issue forms, CODEOWNERS, thin reusable workflow wrappers
├── .leitwerk/                      # Project config (implementation.toml, fitness.toml, roles.toml,
│                                   # budgets.toml, ratchet.json), registries, Containerfiles
├── specs/                          # Read-only contract (HLR, reqs, glossary, ADRs, spec, lock)
├── implementation/                        # Application code + unit tests (writable for implementer only)
└── tests/component/                # Independent black-box component tests (read-only for implementer)

Branch holdout/main                 # Isolated orphan branch (zero shared Git history with main)
├── manifest.yaml                   # test_id -> req_ids (>= 30% HLR-only)
└── tests/                          # Locked E2E acceptance tests (mounted at the release check only)
```

### Pluggable Execution Runtimes (`podman`, `bwrap`, `unboxed`)
Leitwerk separates workspace staging and host path guards from the execution backend. Select the isolation tier that fits your machine during `leitwerk init --runtime ...` or switch later in `.leitwerk/config/budgets.toml` (`[container].runtime`):

| Runtime | Isolation Level | Setup Required | Key Behavior |
| :--- | :--- | :--- | :--- |
| **`podman`** *(default)* | **High** (Rootless OCI container + cgroups + kernel `EROFS`) | Automatic on `leitwerk init --runtime podman` + one-time `auth-agy` / `auth-claude` | Reproducible `Containerfile.toolchain`, `--read-only`, `--cap-drop=ALL`, `--network=none` on verify, RAM/CPU/PID limits |
| **`bwrap`** | **Medium-High** (Linux Bubblewrap kernel namespaces + `EROFS`) | Install `bubblewrap`; **no container image build** | Starts in ~15 ms, uses host toolchain directly, kernel `--ro-bind` on OS and `specs/`, `--unshare-net` on verify, isolated `agent_home` |
| **`unboxed`** *(unsafe)* | **Low** (no container or kernel sandbox) | **Zero setup** (uses existing host `agy` / `claude` logins and toolchain directly) | Runs in `.git`-free staged `workspace/` with `chmod a-w` soft-guard on `:ro` trees, strips `GH_TOKEN`/`SSH_AUTH_SOCK`, still enforces host `apply_verified_changes()` path guard; requires `--unsafe` |

```bash
leitwerk runtime                  # inspect active runtime and availability
leitwerk runtime podman           # default: full Rootless Podman container isolation
leitwerk runtime bwrap            # fast Linux Bubblewrap kernel sandbox (no image build)
leitwerk runtime unboxed --unsafe # zero-setup direct host execution (prints warning)
```

---

# 5. Independent AI Roles and Handoffs

## Role responsibilities and handoffs

Leitwerk runs roles as separate agents in fresh contexts. Each role receives only its declared
read and write mounts, then returns structured output validated against its skill schema. The
host orchestrator controls the sequence and exchanges results with GitHub. It is separate
from the eleven worker roles. Changing a worker profile leaves the orchestrator unchanged.

| Role | Responsibility and handoff |
| :--- | :--- |
| `specifier` | Turns user intent into requirements, decisions and a specification. Hands the contract to the spec auditor. |
| `spec-auditor` | Checks the high-level requirements and specification for gaps and consistency. Findings return to the specifier. An approved contract goes to slicing. |
| `ticket-slicer` | Breaks the approved baseline into feature-slice issues with acceptance criteria. |
| `planner` | Researches one ticket and gives the implementer a test-first plan with files, commands and risks. |
| `component-test-author` | Writes black-box component tests from acceptance criteria. Runs before the implementer on new-behavior tickets and cannot read implementation code. |
| `holdout-test-author` | Writes hidden acceptance tests on `holdout/main`, independently of implementation. |
| `implementer` | Adds ticket tests and implementation from the approved plan. The reviewer sends blocking findings back for a fresh implementation round. |
| `reviewer` | Checks the pull request against the contract. Approval opens the review gate. Blocking findings return to the implementer. |
| `defect-analyst` | Triages a reported or escaped defect and identifies its cause and corrective action. |
| `role-auditor` | Audits role boundaries, permissions, and behavior, including after mutation runs. |
| `exploratory-qa` | Optionally probes a release candidate using the public contract without seeing implementation or tests. |

After specification and audit, freeze the baseline before slicing. Component and holdout
test authors work independently from the frozen contract. The normal ticket loop is
`planner` → `implementer` → `reviewer`. For new-behavior tickets (label `type:slice` or
requirement IDs in the issue) `component-test-author` runs between planner and implementer
and commits blind tests first. A blocking finding sends the ticket back to a
fresh implementer run. Defect analysis, role audits and exploratory QA run separately.

The [roles and feedback loops](assets/roles-and-loops.png) diagram shows how work returns
to an author. The [ticket handoff diagram](assets/inner-loop-handoff.png) follows a ticket
through Podman and GitHub. For current models and review limits, use the project configuration.

### Independent models and model profiles

The author and verifier in each configured independence pair must use different models:
`specifier` / `spec-auditor`, and `implementer` / `reviewer`, `component-test-author`, and
`holdout-test-author`. Makers may match, but the harness and model pair must differ.
`leitwerk validate` checks every profile, and Leitwerk checks the effective configuration before
execution.

Commit one complete table per profile in `.leitwerk/config/model-profiles.toml`.
Each of the eleven rows is one model spec string, `maker:model@effort/harness`. The
[profile template](src/leitwerk/templates/config/model-profiles.toml) shows every assignment.
`roles.toml` defines timeouts, independence pairs and the defaults when no profile is selected.
Role cards in [`.agents/roles/`](src/leitwerk/templates/agents/roles) define mounts and skills.

```sh
leitwerk model-profile --list
leitwerk model-profile balanced-openai-gemini
leitwerk model-profile
leitwerk validate
```

In this example, `google:gemini-4-neon@medium/agy` plans,
`google:gemini-4-hydrogen@medium/agy` implements and `openai:gpt-6.2-sol@low/codex` reviews.
`openai:gpt-6.2-astra@high/codex` writes the specification. The selection stays local in
`.leitwerk/local.toml`. An explicit `LEITWERK_MODEL_PROFILE` takes precedence.
Use `leitwerk model-profile --none` to clear the local choice.

**Model spec.** One string names a model everywhere: `maker:model@effort/harness`, for example
`anthropic:claude-opus-5-6@high/claude`, `openai:gpt-6.2-astra@high/codex` or
`google:gemini-4-hydrogen@medium/agy`. The maker is the vendor (`anthropic`, `openai`,
`google`). The model is the exact versioned vendor model ID; aliases such as `opus` are rejected.
The harness is the CLI that runs it (`claude`, `codex`, `agy`) and the effort is checked per
harness (codex: `low` to `xhigh`; claude: `low` to `max`; agy: `none` to `max`). Gemini model IDs
carry no effort suffix. `leitwerk model-profile`, run output, PR comments, metrics and the
dashboard all print this string. Projects that still use `{ adapter, model, effort }` rows,
aliases or suffixed Gemini names keep working: they are converted when read, and old metric
lines are mapped at read time. `leitwerk model-profile --migrate` rewrites `model-profiles.toml`
and `roles.toml` to the new form (`leitwerk upgrade` only prints a hint, because the project
owns both files).

**Upgrading an existing project.** Keep custom assignments. Expand each old table with
the roles it previously inherited, including the effort for each role. Remove `inherits`
and `fallback`. Rename `balanced` to `balanced-claude-openai` in the file and in any
local or environment selection. The project owns this file, so an upgrade preserves it.
On quota exhaustion the operator decides when to resume or switch profiles. After a pause
during the review, `leitwerk ticket --issue N` finds the open PR of the issue (branch `ticket/gh-N`
or a `Closes #N` line) and runs only the reviewer on its head commit, when no other check fails.
Reviewers get the host-side results of the fitness gate and the project checks in the prompt.

### Ticket loop and review gate

Start work with `leitwerk ticket --issue <nr>`, `leitwerk task "..."`, or `leitwerk fly`. A GitHub
`run:agent` label can also trigger `.github/workflows/dispatch.yml` on a self-hosted runner.
Structured fitness and secret checks run before a PR push or review. On `changes_requested`, a
fresh implementer run addresses findings within the iteration and runtime budgets.
Quota errors pause with exit code `3`. Expired OAuth pauses with exit code `4`.
At the review round limit, `gate:decision` returns the choice to the human operator.
After approval and required checks, a human merges or GitHub auto-merge completes the
merge according to the project policy and [flight level](#8-flight-levels-and-autopilot-manual-queue-fleet).

---

### Review Depth: Blockers Loop, Everything Else Becomes a Follow-Up

The reviewer holds realistic input (hand-written or mainstream-tool input, spec examples) to the full contract, including precise diagnostics. Exotic input (rare Unicode whitespace, rare escape, tag or anchor combinations, pathological sizes) only has to be safe: no crash, no hang, deterministic output, no silently wrong verdict, no write outside the workspace. Only `blocker` findings give `changes_requested` and loop back to the implementer. `major` and `minor` findings of an approved review do not block the merge. `leitwerk ticket` and `leitwerk run reviewer --issue N` collect them in one `[DEFECT] Review follow-ups for #N` issue (an existing open one gets a comment). The rule lives in `.agents/rules/04-review-depth.md`.

### Merge Gate: No Merge Before the Agent Review Approved

A pull request must not be merged before the independent review approved its exact head commit. Leitwerk enforces this on GitHub with a commit status named `leitwerk/review`:

- **Pending:** when a reviewer run starts and the current branch has an open PR, the head commit gets `pending` ("Agent review running"). The PR shows a required check that is not green.
- **Success or failure:** the review result is set on the commit that was reviewed. Only `ok` with both review stages passed gives `success`. `changes_requested`, `halt`, an error, or a timeout give `failure`. If the branch moved during the review, the new head gets no status, so it stays blocked.
- **New push, new gate:** every new commit starts without a status, so the gate closes again by itself.
- **No implementation change:** the PR governance gate sets `success` ("No implementation change, agent review not required") when a PR touches nothing under `implementation/`, `tests/component/`, `tests/scenarios/`, or the implementer's writable paths. The wrapper workflow needs `statuses: write`, which `leitwerk upgrade` adds.
- **Clean merge of the base branch:** when a PR is updated from its base (GitHub "update branch" or a local `git merge`), the gate carries the approval over on `synchronize` and sets `leitwerk/review` to success. It does so only if the head is a merge commit with two parents, the first parent has a success that goes back to a real approval, the second parent is already in the base branch, and `git merge-tree --write-tree` of both parents gives exactly the head tree. Any other change in the head means a normal review.
- **Update branch keeps the review:** strict branch protection forces a merge of main into the PR branch, and the new head has no status. On `synchronize` the PR governance gate finds the newest PR commit with `leitwerk/review` = `success` and compares the PR's own reviewable change (`git patch-id --stable` of the diff from the merge base, limited to the reviewed paths) at that commit and at the new head. If both are equal, the new head gets `success` ("carried over from <sha>: own change unchanged"). If not, the status stays missing, the job log says why, and a new review is needed. A failure or a missing status is never carried over.

If there is no PR or `gh` fails, the review only prints a warning on stderr and carries on.

`leitwerk protect` makes the gate binding on the default branch. It requires a pull request (zero approvals, because the agent review is the gate), the checks from `[github] required_checks` in `.leitwerk/config/budgets.toml` (default `governance / governance` and `verify / verify`) plus `leitwerk/review`, an up-to-date branch, and it applies to admins too. Force pushes and deletions are off. Use `--dry-run` to print the payload and `--show` to print the current protection. Running it again changes nothing. `leitwerk init --setup-forge --protect-branch` does it at setup time, and `leitwerk doctor` and `leitwerk upgrade` tell you when the branch is unprotected.

Once protected, direct pushes to the default branch are blocked, so factory and config changes go through pull requests as well.

For an exceptional case a human can override the gate:

```bash
leitwerk review-status --pr 42 --approve --reason "docs-only fix, reviewer unavailable"
leitwerk review-status --pr 42 --show
```

The override sets `success` with the description "Human override: <reason>" on the current head and records the reason in the PR body.

---

## 6. Stopping Long-Term Tech Debt (`leitwerk fitness`)

High agent throughput creates a well-known risk: over months of PRs, coding agents silently erode module boundaries, bloat files into 2,000-line monoliths, introduce anti-patterns, or leak credentials.

Leitwerk enforces **project-owned, polyglot architectural fitness functions** in `.leitwerk/config/fitness.toml` (never overwritten by `leitwerk upgrade`):

```toml
# Directories scanned for line caps, pattern rules and secrets (this is the default pair;
# missing directories are skipped). Add more, for example "tests/scenarios".
scan_roots = ["implementation", "tests/component"]

[security]
block_secrets = true  # blocks AWS keys, GitHub PATs, private keys, API keys

[[boundary_rules]]
id = "ADR-0002-core-no-ui"
description = "Core domain must never import UI or CLI modules."
paths = ["implementation/src/core/**"]
forbid_patterns = ["\\b(from|import|use|require)\\b.*\\b(ui|cli)\\b"]

[[pattern_rules]]
id = "no-rust-unwrap-in-src"
description = "Handle errors explicitly in production code."
paths = ["implementation/src/**/*.rs"]
exclude_paths = ["implementation/src/**/*_test.rs"]
forbid_patterns = ["\\.unwrap\\("]

[[command_checks]]
id = "native-linter"
command = ["lint-imports"]
```

There is no file size limit. File size is a matter for the language skills of a project. The line caps of `AGENTS.md` and `.agents/` stay. A `[size_limits]` table in an existing `fitness.toml` is accepted and ignored.

Where `leitwerk fitness` runs automatically:
- **Locally on demand:** `leitwerk fitness` (or `leitwerk fitness --json`)
- **Inside every agent loop (`leitwerk ticket` and `leitwerk task`):** Runs deterministically right after `implementer` finishes and **before** pushing code or spending Claude review tokens. Violations bounce straight back to `implementer`.
- **In GitHub Actions (`reusable-pr-gate.yml` and `reusable-ci.yml`):** Blocks every PR that leaks secrets, exceeds file limits, or breaks an ADR boundary with zero AI cost.
- **With real coverage/mutation ratchets:** Feed JSON metrics from any language's coverage or mutation tool into `leitwerk ratchet check --metrics-file coverage.json` and `leitwerk ratchet update --metrics-file coverage.json`.

### Build caches

Leitwerk knows no language, so the project declares its build caches in `.leitwerk/config/implementation.toml`:

```toml
[cache]
env = { CARGO_TARGET_DIR = ".cache/cargo-target" }   # Rust
# env = { UV_CACHE_DIR = ".cache/uv" }               # Python with uv
```

Each key is an environment variable, each value a directory relative to the main checkout (for a linked worktree, the checkout it belongs to). Leitwerk creates the directory under `<main checkout>/.cache/<dir>/<runtime>` (one subdirectory for the verify container, one for `bwrap`, because the toolchains differ), binds it into the verify container and the `bwrap` sandbox at `/leitwerk-cache/<VARIABLE>` and sets the variable to that path. Without an entry nothing is cached. `init` and `leitwerk upgrade` add `.cache/` to `.gitignore`. The podman role runtime does not bind caches.

The `bwrap` runtime also needs host toolchains that live outside the system directories. The project lists them in `[runtime]`:

```toml
[runtime]
bwrap_binds = ["~/.rustup", "~/.cargo/bin"]            # read-only
bwrap_rw_binds = ["~/.cargo/registry", "~/.cargo/git"] # read-write
path_prepend = ["~/.cargo/bin"]                        # front of PATH in the sandbox
env = { RUSTUP_HOME = "~/.rustup" }
```

A path starts with `/` (the same path in the sandbox) or with `~/` (your home on the host, `/home/agent` in the sandbox). A host path that does not exist is skipped. A new `implementation.toml` carries both tables as commented examples.

**Upgrade from 0.25.x.** Before 0.26.0 Leitwerk kept a Cargo target directory under `~/.cache/leitwerk/cargo-target` and bound the host rustup toolchain on its own. `leitwerk upgrade` writes the equivalent `[cache]` and `[runtime]` tables into `implementation.toml` of a project that runs `cargo` in its commands or has a `Cargo.toml` under `implementation/`. It appends only tables that are missing and leaves every other byte alone, so review and commit the result. An explicit `[cache]` with `env = {}` keeps it empty. The upgrade also reports the old cache of the project once (`old build cache, safe to delete: <path> (<size>)`). Leitwerk never deletes it. A custom `RUSTUP_HOME` or `CARGO_HOME` is not read any more: edit the paths in `[runtime]`.

### Local verify gate in the ticket flow

After each implementer round, `leitwerk ticket` commits changes in the role's writable paths, including new files Git does not ignore. Local verify runs the CI container checks on a clean checkout of that commit. Build caches come from the project (see [Build caches](#build-caches)).

If a check fails, the implementer gets up to about 4 KB of error context and log tail. By default, up to two fix rounds can produce new commits for verification. If the checks stay red, the run halts with exit code 2 and names the failing stage. The stopped-run path can save the work to a draft PR. A passing result appears as `Local verify` in the PR body, and Leitwerk pushes the commit it checked. The gate prints a notice when no container runtime or implementation commands are available. Configure the gate in `.leitwerk/config/budgets.toml`.

```toml
[local_verify]
enabled = true
max_fix_rounds = 2
timeout_minutes = 30
```

Each container run has a 30-minute wall-clock limit by default. On timeout, Leitwerk kills the container and sends the current stage and last output to the implementer as a failed check.

---

## 7. Polyglot Toolchains, CI Implementation Checks, and Staging Excludes

Leitwerk itself is written in Python, but implementation repositories have zero Python requirement and can mix any number of languages (for example Rust backend + TypeScript frontend + C++ library).

### Two-Layer Container Architecture (Zero Upgrade Conflicts)
- **Base layer (Leitwerk-managed, auto-updated by `leitwerk upgrade`):** `.leitwerk/containers/Containerfile.agent` and `.leitwerk/containers/Containerfile.verify` install only harness dependencies.
- **Project toolchain layer (Project-owned, never overwritten):** `.leitwerk/containers/Containerfile.toolchain` starts with `ARG BASE_IMAGE=...` / `FROM ${BASE_IMAGE}`. Add all compilers and SDKs your product needs in this one file.
- Run `leitwerk build-containers` to build per-project images (`localhost/<project>-agent:latest` and `localhost/<project>-verify:latest`) cleanly without colliding with other Leitwerk projects on the same host.

### Polyglot `implementation.toml` and Automatic CI Parity
Configure one or multiple languages and single-step or multi-step commands in `.leitwerk/config/implementation.toml`:

```toml
[implementation]
name = "my-app"
languages = ["rust", "typescript"]
artifact = "implementation/target/release/my-app"

[staging]
exclude_dirs = []   # defaults already exclude node_modules, target, .venv, .gradle, .next, ...
keep_dirs = []

[commands]
setup = [["npm", "--prefix", "implementation/web", "ci"]]
format = [["cargo", "fmt", "--manifest-path", "implementation/Cargo.toml", "--all"]]
lint = [["cargo", "fmt", "--manifest-path", "implementation/Cargo.toml", "--all", "--check"], ["cargo", "clippy", "--", "-D", "warnings"], ["npm", "--prefix", "implementation/web", "run", "lint"]]
build = [["cargo", "build"], ["npm", "--prefix", "implementation/web", "run", "build"]]
unit_test = [["cargo", "test"], ["npm", "--prefix", "implementation/web", "test"]]
component_test = [["cargo", "test", "--test", "component"]]
```

- Run checks locally on host or inside the project toolchain container: `leitwerk implementation-check --in-container --build`.
- Leitwerk runs `format` on the host, in the repository root, after every implementer run and before fitness and review. No model is involved, so formatting never becomes a review topic. The formatter may only change files the implementer may write (`implementation/`); any change outside that fails the run, as does a failing or missing formatter. Put the matching `--check` command in `lint` so CI enforces the same format. `format` is not part of the CI stages, and `leitwerk doctor` checks that its tools exist on the host.
- The verify container runs with `--network=none` unless `[commands].setup` is non-empty. Put every dependency download into `setup` (for example `cargo fetch --locked`, `npm ci`, or `uv sync`); a non-empty `setup` stage gives the whole check run network access.
- The verify container runs as the calling non-root user. Toolchain caches that the image puts under a root-owned path (for example `CARGO_HOME=/usr/local/cargo`) are read-only there, so point them to a writable location such as `/tmp` in `Containerfile.toolchain`.
- GitHub Actions (`reusable-ci.yml`) runs the exact same `leitwerk implementation-check --in-container --build --runtime docker` automatically once commands are configured (and skips in < 1 second while `[commands]` is still empty).
- Heavy build and dependency trees (`node_modules`, `target`, `.venv`, `.gradle`, `.next`, `CMakeFiles`, etc.) are excluded automatically during staging, change hashing, host apply, `leitwerk fitness`, and `leitwerk validate`.

### PR Quality Report, Advisories and SBOM

Leitwerk can post one compact quality report per pull request and run two security hooks. Everything is off until the project names files or commands in `implementation.toml`. Leitwerk knows no language: the project's own test step writes the files, Leitwerk only reads them.

```toml
[implementation.report]                 # all keys optional
lcov = "out/lcov.info"                  # line coverage, written by your unit_test command
junit = ["out/junit.xml"]               # test results, optional
metrics = "out/metrics.json"            # optional KPIs: [{"name": "Release binary", "value": 48.1, "unit": "MB", "group": "optional"}]
group_by = [{ name = "core", path = "implementation/crates/core/" }]   # default: one group "all"
loc_paths = ["implementation"]          # what tokei counts; skipped with a note when tokei is missing
test_globs = ["**/tests/**", "**/*_test.*"]   # splits test from code lines, also in the change share

[implementation.security]
advisories = ["tool", "args"]           # nightly; a non-zero exit is a finding
sbom = ["tool", "args"]                 # release; must write sbom_file
sbom_file = "out/sbom.json"
```

- Configure the `unit_test` command so one test run emits the lcov and JUnit files. The report never runs tests again. `implementation-check --in-container` mounts the repository read-write at `/workspace`, so files written under the repository are visible to the host steps that follow.
- `leitwerk report build --repo-root R --out-json report.json --out-md report.md [--baseline old.json]` writes the report. Cases in JUnit files are assigned to a group by their `file` attribute, or by the class name read as a path (`core::tests` becomes `core/tests`); when none match a group, tests are shown as a total only. Deltas such as `78.4 % (+0.6)` appear when a baseline is given.
- `reusable-ci.yml` appends the report to the job summary. On pushes to `main` it uploads `report.json` as the artifact `leitwerk-report` (90 days). On pull requests it downloads the newest one as baseline and creates or updates one comment marked `<!-- leitwerk:pr-report -->`. Report steps never fail the job; a broken config only prints a warning. The workflow needs `pull-requests: write` and `actions: read`, which the managed `ci.yml` grants after `leitwerk upgrade`. Comments cannot be written on pull requests from forks.
- `reusable-nightly.yml` runs `advisories` in the project toolchain container. A non-zero exit opens or updates one issue labeled `security` (marker `<!-- leitwerk:security-advisories -->`) with the output tail. Nothing is closed automatically.
- `reusable-release.yml` runs `sbom` and attaches `sbom_file` to the GitHub release.

---

## 8. Flight Levels and Autopilot (`manual`, `queue`, `fleet`)

### How Leitwerk Works by Default
Out of the box, Leitwerk starts at Flight Level **`manual`**. Nothing runs on its own and nothing executes in parallel:
- You explicitly trigger one task at a time with `leitwerk ticket --issue <nr>` or `leitwerk task "..."`.
- `leitwerk fly` intentionally refuses to start while Flight Level is `manual`, so you can never launch an automated batch by accident.

### Available Flight Levels

| Flight Level | Execution Model | Parallelism | Default Auto-Merge | Best Used For |
| :--- | :--- | :---: | :---: | :--- |
| **`manual`** *(default)* | Explicit single ticket (`leitwerk ticket --issue <nr>`) | `1` | Off | First 5 Feature Slices of a project, risky architecture tasks, learning the workflow |
| **`queue`** | Sequential autopilot (`leitwerk fly`): works through all open, unblocked dependency-graph tickets one after another | `1` | Off | Hands-off overnight runs with zero parallel merge-conflict risk |
| **`fleet`** | Parallel autopilot (`leitwerk fly`): runs independent tickets concurrently in isolated `git worktrees` | `max_parallel` (default `2`, up to `8`) | On | Larger baselines with multiple independent modules |

### Operational Effects and Built-in Safety Guardrails
- **Isolated `git worktrees`:** Each worker runs in its own worktree. Successful runs clean it up and halted runs print the path to the saved checkout.
- **Dependency ordering:** A ticket is only eligible once every dependency listed under `### Dependencies` is closed.
- **Automatic `allowed_paths` disjointness (`check_path_disjoint = true`):** In `fleet` mode, two independent tickets still run sequentially if their write paths overlap (or if either ticket leaves paths unspecified), preventing merge conflicts.
- **Cross-process OAuth lock and serialized reviews:** Parallel workers coordinate OAuth credential persistence via `fcntl.flock` under `~/.local/share/leitwerk/locks/`. By default (`max_concurrent_reviews = 1`), Claude `reviewer` calls serialize cleanly while Gemini `planner` and `implementer` runs execute in parallel.
- **Deterministic stop rules:** Exit `3` (quota) or `4` (expired OAuth) pauses `leitwerk fly` immediately. Exit `2` (`gate:halt`) blocks dependent tickets and stops immediately if `--stop-on-halt` is set.

### How to Configure and Run Flight Levels
Stored in `.leitwerk/config/budgets.toml` under `[flight]` (never overwritten by `leitwerk upgrade`):

```bash
leitwerk flight-level                           # inspect current level (also in 'leitwerk status')
leitwerk flight-level queue                     # sequential autopilot (manual PR merge)
leitwerk flight-level fleet --max-parallel 3    # parallel disjoint worktrees (auto-merge on)
leitwerk fly --milestone baseline-1 --dry-run   # preview planned execution waves (0 LLM tokens!)
leitwerk fly --milestone baseline-1 --once      # run one wave only
leitwerk fly --milestone baseline-1 --stop-on-halt
leitwerk flight-level manual                    # return to safe single-ticket manual mode
```

`leitwerk ticket`, `leitwerk decide` and `leitwerk fly` run every ticket in its own git worktree (any runtime), based on `ticket/gh-N` when it exists and otherwise on `origin/main`. The main checkout is never switched. Commit changes to `.leitwerk/config` first: the worktree sees only committed files, plus a copy of `.leitwerk/local.toml`.

Worktrees default to `<parent of the main checkout>/<repo name>-worktrees/` (mode 0700), for example `~/src/demo-worktrees/` next to `~/src/demo`. Set `LEITWERK_WORKTREE_DIR` to choose another base directory. To resume a halted ticket from its saved checkout, pass the printed path with `--repo-root`.

Leitwerk removes the worktrees it created (`leitwerk-ticket-*` and `leitwerk-task-*`) when the pull request of their branch is merged or closed. It checks at the start of `ticket`, `fly` and `task` and in `leitwerk status` (not with `--offline`). A worktree stays when its ticket lock is held, when git refuses to remove it (for example uncommitted files), or when GitHub does not answer. Each case prints one warning. The old location `${XDG_CACHE_HOME:-$HOME/.cache}/leitwerk/worktrees` is cleaned by the same rule. Leitwerk touches nothing else there.

---

For multiple contributors, see [chapter 14](#14-sharing-a-project-and-handing-off-work).

## 9. Visibility, Project Status, and KPIs

A **Feature Slice** is one ticket that delivers a small feature end to end, through all layers, so it can be tested and merged on its own. See at a glance where the project stands, what is done, and what is blocked, with zero running servers and zero log bloat in Git. Metrics are collected automatically outside Git in `~/.local/share/leitwerk/<repo>/metrics.jsonl` and shown in the HTML report. The cache hit rate is cached input divided by all input (uncached plus cached); runs recorded before cache tracking show n/a. Cost is only tracked for harnesses that report it (Codex reports none):

| View | Command | What It Shows |
| :--- | :--- | :--- |
| **Terminal compass** | `leitwerk status` | Current phase (1 to 5), active runtime & Flight Level, progress bar, HLR/REQ/ticket tree, KPIs, and the single next command |
| **GitHub status issue** | `leitwerk status --sync-github` | One pinned GitHub issue (`[DASHBOARD] Project Status`) updated in place with a colored Mermaid traceability graph, ticket table, and KPI summary |
| **Local HTML status report** | `leitwerk dashboard --open` | One self-contained HTML file (`~/.local/share/leitwerk/dashboards/<repo>/dashboard.html`) that works offline and can be sent to others. It holds an overview of Feature Slice and requirement progress, the Feature Slice board, an HLR to REQ to work item traceability graph (Feature Slices with their PRs, follow-ups, defects and tasks, every box a link to GitHub), and the full KPI report with charts: usage per day, week and month, per role grouped by model, and per task for the last 30 days (`[usage] days`), with first-pass yield, HALT rate, tokens, cached input, cache hit rate and tracked cost |

![Local HTML status report with Feature Slice board and requirements traceability](assets/mission-control-dashboard.png)

The traceability graph shows which work implements which requirement. Each high-level requirement (HLR) breaks down into requirements (REQ), and each REQ links to the Feature Slices, follow-ups and other issues that implement or touch it. Colors show the status, the tag on each box shows the kind of work item, and follow-ups hang below their slice:

![Traceability graph from HLR to REQ to work items](assets/dashboard-traceability.png)

The **Agent flow** section draws one box per role card in `.agents/roles`. A box shows the model spec of the active model profile, the role's skills, and live numbers from the `[usage] days` window: runs, tokens in and out, median duration and halts. Box colour is the maker, so you see at a glance that author and verifier differ. Arrows follow the order of the ticket loop. Their width and label count how often one role really ran right after another, taken from the recorded steps of each ticket. The reviewer to implementer loop shows all rework rounds and the maximum for one ticket. Side branches show HALT, quota pauses and `gate:decision` with the operator's fix or defer. Roles without runs in the window are drawn dashed and muted.

The **Ticket flow** section has one collapsed entry per ticket with runs in the window. The summary gives ticket number, title, active time and the outcome (merged, halted, deferred or open). Opened, it shows one lane per role that ran and one bar per run on a shared time axis. Idle gaps over ten minutes are cut and marked, so short bars stay readable. Bars take the provider colour. Hatched bars asked for changes, dashed red outlines mark halts and failures, and implementer and reviewer bars carry their round number. Hover a bar for model, duration, tokens and verdict. Runs recorded before v0.14.0 carry no step end times, so their bars are placed by estimate and say so.

Every PR opened by `leitwerk ticket` or `leitwerk task` updates its PR body **in-place** (zero comment spam) with a status alert banner, KPI bar, pipeline timeline, changed files, and collapsible step notes:

![In-place Pull Request Run Summary showing approval alert, KPI summary bar, pipeline timeline, and changed files](assets/pr-run-summary.png)

### Project Phases: concept, develop and maintain

The design is in [doc/project-phases.md](doc/project-phases.md). This part describes what 0.26.0 does.

**Command names (since 0.25.0).** The gates have new names: `leitwerk baseline freeze` (was `gate entry`), `leitwerk baseline check` (was `gate ticket`) and `leitwerk release check` (was `gate exit`). Options, output and exit codes stay as they were. The old `leitwerk gate ...` commands are hidden from the help. Each prints one line that names the new command and exits with code 2. There are no aliases.

**Why phases exist.** A project does not do the same thing all the time. It designs the product, builds features as fast as it can, and changes a product that people rely on. In early runs the reviewer found a new corner case in every round (exotic input, Unicode oddities, odd files, unlikely combinations of errors). One slice needed 13 review rounds and progress stalled. Worse, fixes for edge cases in an unfinished architecture lock that architecture in. Such cases are better solved later, through requirements, once the design is stable. So the project has a phase, and the phase sets how deep the review goes.

**The phase is a setting of your checkout.** It is stored in `.leitwerk/local.toml` next to the work mode and the model profile, and it is not committed. There is no default: without a phase, `leitwerk ticket`, `fly` and `task` stop with `no phase set in this checkout: run leitwerk phase <name>`. Worktrees that Leitwerk starts for a ticket take the phase of the checkout that starts them, and each review records the phase it ran in (in the `leitwerk/review` status and in the ticket metrics). A new project starts in `concept`.

**`concept`** is for designing the product: ideas, vision, HLRs, REQs, ADRs and the glossary. There is no implementation: `leitwerk ticket`, `fly` and `task` stop with `phase concept: no implementation; switch with leitwerk phase develop`. Discovery, research and proposals work in every phase.

**`develop`** is for building features fast and making them work flawlessly for real use. The reviewer goes over everything with a light touch. It checks that each acceptance criterion and `REQ-*` behavior works end to end for realistic input, that the happy paths and the error paths a normal user hits are correct, and that nothing crashes or hangs. It does not hunt for corner cases. Corner cases it notices by the way are listed as `major` or `minor` findings and land in one follow-up issue labeled `deferred`. That issue list is the hardening backlog.

**`maintain`** is the full-rigor phase for a product that works. Safety guarantees for any input are blockers, re-reviews are full, and the review round limit is higher.

| | `concept` | `develop` | `maintain` |
| :--- | :--- | :--- | :--- |
| Goal | Design the product | Fast features that work for real use | Full rigor, hardening |
| Implementation | Stops | Runs | Runs |
| Blockers | | Missing acceptance criterion or `REQ-*` behavior, crash or hang on realistic input, security problem, failing build or tests | Also safety guarantees for any input |
| Corner cases | | Not hunted. `major` or `minor`, filed as `deferred` | Blockers if they break a guarantee |
| Re-review | | Delta only | Full |
| Review rounds | | `develop_review_rounds` (2) | `maintain_review_rounds` (4) |
| Test authors | | Acceptance criteria, spec examples, normal error paths | Plus boundary and exotic cases |
| API stability | | Plays no role: breaking changes are free, no shims, aliases or migration code, and the reviewer never flags a break | A break of a public interface is a blocker unless an accepted ADR or a spec change authorizes it, and it needs a migration note |

**Switching.** `leitwerk phase [concept|develop|maintain]` shows or switches the phase. The phases are ordered `concept`, `develop`, `maintain`. Moving down is always free. Moving up needs the check on the way. `leitwerk phase pilot` stops and names `develop`. `leitwerk phase` refuses to switch while work is running: an issue is `status:in-progress` or `status:in-review`, or a `ticket/*` or `task/*` pull request is open (in work mode `individual` only your own). It lists each item, there is no force flag, and without GitHub access it refuses too.

**The phase checks (since 0.24.0).** Moving up needs a check, and both checks look only at what changed since they last passed. Their record is `.leitwerk/phase-checks.yaml`: Leitwerk writes it, a pull request carries each change, and nobody edits it by hand. `leitwerk phase <target>` runs the check, files its findings as issues, opens a pull request with the record and stops:

```text
Concept check: 2 findings (#301, #302), record in PR #303.
Fix the findings (#301, #302), merge PR #303, then run `leitwerk phase develop` again.
```

Run the same command again until it switches. When nothing changed since the last pass, the check passes at once and calls no agent, so going down and up again costs nothing. The check runs in a scratch checkout of `origin/main`, so the contract must be merged first. There is no bypass flag.

| Switch | Needs |
| :--- | :--- |
| down (`maintain` to `develop` or `concept`, `develop` to `concept`) | nothing |
| `concept` to `develop` | the concept check |
| `develop` to `maintain` | the quality check |
| `concept` to `maintain` | both, concept first |

*The concept check.* For each new or changed HLR, REQ, ADR and glossary term (content hash in the record): the spec-auditor (skill `consistency-check`) checks it against the rest of the contract, and the discovery-auditor (skill `audit-discovery`) checks `discovery/` when it changed. The component-test-author derives test cases (Given, when, then, plain text) for the main flows of the changed REQs and writes no test code. The cases are stored per REQ in the record, and the ticket that builds a REQ gets them as mandatory input for its component tests. When the contract differs from the last `specs/baseline.lock.json`, a new baseline is frozen as `leitwerk baseline freeze` does: `--baseline NAME` names it, without the option the last number of the current lock name is raised (`baseline-4.5` becomes `baseline-4.6`) and printed. Contradictions and REQs without any test case become issues labeled `concept-check`. Other findings are listed in the pull request `phase: concept check`, which also carries the record and the lock. It adds no tests, so CI of that pull request stays green. The next run switches when the record on your checkout covers all elements and no `concept-check` issue is open.

*The quality check.* The scope is every built REQ (all its slices done) without a valid quality pass, and every change merged after a review in `develop` that names no REQ. The second part is a heuristic: the newest 100 merged pull requests whose `leitwerk/review` status says "phase develop", whose text and closing issue carry no REQ ID, and that an earlier check did not cover (`changes` in the record). The check triages first: per REQ it counts the tests that name the REQ ID (plain text search, no language assumed), its open `deferred` issues and its `shortcut:` markers, then one reviewer run rates the test maturity of up to 20 REQs at once (skill `rate-test-maturity`, `quality_batch_size` in `budgets.toml`). A REQ rated `sufficient` gets its pass without a full code review, its tests are the evidence. A REQ rated `gaps` or `none` gets the full check: the reviewer reviews at full depth with the skill `review-quality` and the component-test-author adds boundary and error tests, both with the missing cases of the rating as input. The `deferred` follow-ups of the REQ must be closed or labeled `accepted` in every case (a REQ that waits for one gets no pass yet). Ratings are kept per REQ in the record, so a re-run rates only what is open. Each blocker and major finding becomes a fix ticket labeled `quality`, minor findings are listed. A REQ gets its pass as soon as its review produced no ticket, and progress is saved even when a run stops on a quota pause. A REQ that waits for an open `quality` ticket is not reviewed again. Unbuilt REQs do not block: they get their pass when they are merged in `maintain`. The record goes into the pull request `phase: quality check`.

*Keeping and losing the pass.* A `quality` ticket is reviewed at `maintain` depth even in `develop` and keeps the pass of its REQs. A ticket reviewed in `develop` takes the pass from the REQs it names, a ticket reviewed in `maintain` gives it. The ticket branch carries this bookkeeping in its own pull request (`.leitwerk/phase-checks.yaml` is part of the ticket commit). A text change of a REQ voids its pass through its content hash.

`leitwerk phase` without an argument shows what each switch needs and what runs, without calling an agent:

```text
Project phase: develop (this checkout, review rounds: 2)
To concept:  free
To maintain: quality check open for 156 REQs, 3 changes without REQ
Running:     none
```

Once REQs are rated, the quality line adds the split: `quality check open for 156 REQs (rated: 120 sufficient, 30 gaps, 6 none; 36 need a full check), 3 changes without REQ`. Without GitHub it says `unknown (GitHub not reachable)`. `leitwerk status` marks each built REQ `[done ✓]` or `[done ○]`, and the dashboard has the tile "Quality pass: N/M REQs" and the same marks on the traceability tab. `leitwerk gate pilot-exit` and the pilot exit tracking issue are gone: the old command prints one line that names `leitwerk phase maintain` and exits with code 2.

**Round limit and `gate:decision`.** The review round limit is the smaller of the phase rounds and `max_iterations_per_ticket`. When it is reached with blockers left, `leitwerk ticket` does not halt. It labels the issue and the PR `gate:decision`, comments the blockers, leaves the PR open and exits with code `5`. The operator then runs `leitwerk decide --issue N defer` (merge with a follow-up, only if no blocker concerns a missing acceptance criterion: the blockers go into a `deferred` issue and a confirmation review runs that does not report them again) or `leitwerk decide --issue N fix` (one targeted fix of the listed blockers followed by one more review; `gate:decision` is set again if blockers remain). In phase `maintain`, deferring blockers is refused. When the trusted gate marker lists no blockers, either action releases the gate and runs a confirmation review for manual merge. The blockers travel in a hidden marker in the `gate:decision` comment, and only comments from the owner, members and collaborators count. Exit codes of `decide`: `0` done, `1` the reviewer still requests changes, `5` `gate:decision` set again, `3` and `4` quota and auth pauses. `leitwerk fly` prints one reason line per non-zero slice.

**Typical lifecycle.**

```text
leitwerk init              # new project starts in concept
leitwerk phase develop     # the concept check: fix findings, merge its PR, run again
leitwerk ticket --issue N  # slices, light reviews, deferred follow-ups, gate:decision if needed
leitwerk phase maintain    # the quality check: findings become quality tickets, fix, merge, run again
```

The phase shows in the header line of `ticket`, `task`, `run`, `fly` and `gate`, in `leitwerk status` ("Project phase: develop (this checkout)"), and as a tile in the dashboard with the other two phases in small type below. The progress bar of `leitwerk status` is called "Progress n/5". `leitwerk upgrade` moves `[phase] current` from `budgets.toml` into `.leitwerk/local.toml` of the checkout that runs it (`pilot` becomes `develop`), renames `pilot_review_rounds` to `develop_review_rounds` and removes `proposal_gate` and `proposal_gate_since`. It also creates `.leitwerk/phase-checks.yaml` (every current element counts as concept checked; a project that was in `maintain` gets a quality pass for every built REQ, which needs GitHub, one that was in `pilot` or `develop` gets none) and removes the renamed skill `review-pilot-exit` when it is unmodified. Other checkouts have no phase until someone runs `leitwerk phase <name>` there.

---

## 10. Guided Stack and Domain Skill Onboarding

Leitwerk ships with **24 core skills** (`.agents/skills/`), including **`token-efficiency`** and **`bootstrap-skills`**. Once your first architecture ADR chooses the implementation language and stack, run:

```bash
leitwerk bootstrap-skills
```

This runs a guided 5-branch interview (one question at a time) to add only the minimal project-specific skills you actually need (language idioms, OWASP/ASVS security review, domain invariants, verification tactics, and token budget). `leitwerk validate` enforces **OWASP AST10** safety checks across all skills plus zero orphan skills and strict line caps.

---

## Operate Leitwerk through an agent

In practice you do not type Leitwerk commands yourself. Open the managed repo in an interactive coding agent (Claude Code, Codex CLI, ...) and talk to it. The agent is the operator: it runs `leitwerk ticket` and `leitwerk run <role>`, reads review results, fixes the flow, and asks you for decisions. You decide and you merge.

- `leitwerk init` and `leitwerk upgrade` create the symlink `CLAUDE.md -> AGENTS.md`, because Claude Code reads `CLAUDE.md` and not `AGENTS.md`. An existing regular `CLAUDE.md` is never overwritten: merge it into `AGENTS.md`, delete it, and run `leitwerk upgrade`.
- The `Operator` section in `AGENTS.md` tells the agent to run `leitwerk status` first (where the project stands now).
- `leitwerk guide` prints the operator handbook: the loop, which command to use when, how to handle review findings and a HALT, the merge gate, and git hygiene for agents.

---

## 11. Day-to-Day Quick Reference

### Quick Bugfix or Maintenance Task (Fast-Track)
```bash
leitwerk task "Fix crash on empty input and add regression test"
leitwerk task --issue 14
```

### Add a New Feature or Change a Requirement (Full Spec Flow)
0. Start with a proposal and let triage classify it:
   ```bash
   leitwerk proposal new "Compare two baselines and show what changed"
   leitwerk proposal accept <nr>   # after confirming or correcting the change package
   ```
   For an empty project the first proposal routes to `leitwerk discover`; large proposals go through `leitwerk shape` first. Accepting writes the approved HLR wording into `specs/hlr.yaml` as your commit.
1. Review `specs/hlr.yaml` (by hand or via `agy -i "Help me draft specs/hlr.yaml using /grilling."`).
2. Run `leitwerk grill` to update glossary, ADRs, derived requirements, and `specs/spec.md`. Name `Proposal: #<nr>` in the spec PR.
3. Cross-check and freeze the baseline:
   ```bash
   leitwerk run spec-auditor --skill consistency-check --prompt "Cross-check specs/ before baseline freeze."
   leitwerk baseline freeze --baseline baseline-1
   ```
4. For Baseline 1 (or stack changes), run `leitwerk bootstrap-skills` and codify ADR boundaries in `.leitwerk/config/fitness.toml`.
5. Turn the frozen spec into GitHub issues and blind tests:
   ```bash
   leitwerk run ticket-slicer --skill slice-tickets --prompt "Split frozen specs/ into small vertical feature tickets." > /tmp/slices.json
   leitwerk create-issues --from /tmp/slices.json --milestone baseline-1
   leitwerk run component-test-author --skill write-component-tests --prompt "Write black-box component tests for component-level REQ-IDs."
   leitwerk run holdout-test-author --skill write-holdout-tests --prompt "Write locked E2E acceptance tests (>= 30% HLR-only) and update manifest.yaml."
   ```
6. Build manually (`leitwerk ticket --issue <nr>`) or via autopilot (`leitwerk fly --milestone baseline-1`).

### Handle a Stopped Run (`HALT` vs `PAUSED`)
- **Exit code `2` (`gate:halt`):** Spec conflict, scope cap, fitness violation, 3 identical findings, or timeout. Halted issues and `[CLARIFY]` requests are assigned to the responsible decision owner (implementation commitment vs. software architecture). Document the decision in the issue (and update `specs/` or `specs/adr/` first if the product contract changed), remove `gate:halt`, restore `status:open`, and re-run.
- **Exit code `3` (`PAUSED`, quota/rate limit):** Wait for provider reset and re-run (no strikes burned).
- **Exit code `4` (`PAUSED`, expired OAuth):** Re-run `leitwerk auth-agy` or `leitwerk auth-claude` and retry.
- **Exit code `5` (`gate:decision`, review round limit):** Blockers remain and the PR is open. Run `leitwerk decide --issue N defer` or `fix` (see Project Phase).

### Verify a Release Candidate (`leitwerk release check`)
`leitwerk release check` builds the release candidate, executes every acceptance test declared in `holdout/main:manifest.yaml` against that candidate, blocks release if the manifest is empty or any test fails or is skipped, and writes `evidence.json` with candidate commit SHA, artifact SHA-256, expected test IDs, and per-test outcomes:

```yaml
# holdout/main:manifest.yaml
tests:
  - test_id: E2E-001
    req_ids: [HLR-0001]
    hlr_only: true
    description: CLI converts valid input and exits 0
    command: [pytest, -q, tests/test_e2e.py::test_cli_valid]
```

```bash
leitwerk release check --milestone baseline-1 --holdout-root /path/to/holdout --out-dir /tmp/evidence
```

---

## 12. Current Platform Support and Limitations

Legend: ✅ implemented today · ❌ not yet implemented (planned roadmap).

### Control Plane and Git Forge
| Status | Target | Details |
| :---: | --- | --- |
| ✅ | **GitHub** | `gh` CLI, Issues, Labels, PRs, Auto-Merge, Reusable Workflows, pinned project status issue |
| ❌ | **GitLab** | Not yet implemented (`--forge gitlab` reserved) |
| ❌ | **Gitea / Forgejo** | Not yet implemented (`--forge gitea` reserved) |
| ❌ | **Jira** | Not yet implemented (`--forge jira` reserved) |

### Container and Execution Runtime
| Status | Target | Details |
| :---: | --- | --- |
| ✅ | **Rootless Podman (`podman`)** | Default: full container isolation (`--userns=keep-id`, kernel `EROFS`, cgroups), `selftest`, `build-containers`, `implementation-check` |
| ✅ | **Bubblewrap (`bwrap`)** | Lightweight Linux kernel sandbox (`--ro-bind`, `--unshare-pid`, `--unshare-net`), zero image build, uses host toolchain directly |
| ✅ | **Unboxed Mode (`unboxed`)** | Zero-setup direct execution using existing host CLI logins and toolchains (`--unsafe`, staged `cwd` + `chmod` soft-guard + stripped secrets + host path guard) |
| ✅ | **Docker (Build and CI)** | `leitwerk build-containers` and `leitwerk implementation-check --in-container` (including GitHub Actions CI) |
| ❌ | **Docker (Agent Loop)** | Local `planner`, `implementer`, and `reviewer` loop currently uses Podman, `bwrap`, or `unboxed` |
| ❌ | **Lima / Colima** | Not yet implemented |

### Host Operating System
| Status | Target | Details |
| :---: | --- | --- |
| ✅ | **Linux** | Full support for `podman`, `bwrap`, and `unboxed` |
| ❌ | **macOS** | Sandboxed `podman`/`bwrap` ELF bind-mounts are Linux-only today (`unboxed` can run host CLIs without sandbox) |
| ❌ | **Windows** | Not yet implemented |

### LLM Providers and Agent CLIs
| Status | Target | Details |
| :---: | --- | --- |
| ✅ | **Google Gemini 4 (`agy` CLI)** | Isolated persistent OAuth keyring |
| ✅ | **Anthropic Claude Code (`claude` CLI)** | Isolated persistent OAuth credentials and strict JSON schema enforcement |
| ✅ | **OpenAI Codex (`codex` CLI)** | `codex exec` with strict output schema, per-role model and reasoning effort, JSONL error extraction |
| ❌ | **OpenAI-compatible HTTP API** | Not yet implemented (only the `codex` CLI adapter exists) |
| ❌ | **Ollama / Local Models** | Not yet implemented |
| ❌ | **OpenRouter** | Not yet implemented |

### Polyglot Toolchains, Quality, Security, and Scaling
| Status | Capability | Details |
| :---: | --- | --- |
| ✅ | **Polyglot project toolchains** | Layered `Containerfile.toolchain`, multi-command `implementation.toml`, CI `implementation-check`, build-cache staging excludes |
| ✅ | **Fast-track one-shot maintenance mode** | `leitwerk task` for small bugfixes/chores with scope caps, fitness checks, second-model review, and human merge |
| ✅ | **Independent bugfix fail-to-pass verification** | `leitwerk task --bugfix` / `type:defect` runs new regression tests on both unfixed base commit and fixed workspace, separating behavioral failures from build/setup errors |
| ✅ | **Executed release check holdouts** | `leitwerk release check` builds the release candidate, runs all `holdout/main:manifest.yaml` tests against it, blocks empty manifests/skipped tests, and writes auditable `evidence.json` |
| ✅ | **Deterministic architectural fitness functions** | `leitwerk fitness` + project-owned `fitness.toml` (file size limits, polyglot ADR boundary rules, anti-patterns, native tool hooks, `--metrics-file` ratchet) |
| ✅ | **Built-in secret scanner on `implementation/` and `tests/`** | Deterministic pre-push and PR CI scan for AWS keys, GitHub tokens, private keys, and API keys |
| ✅ | **Parallel DAG Feature Slice execution** | Configurable Flight Levels (`manual`, `queue`, `fleet`) with `leitwerk fly`, isolated `git worktrees`, `allowed_paths` disjointness, OAuth locks, and serialized reviews |
| ✅ | **Proposal gate and discovery** | `leitwerk proposal`, `discover` and `shape`, the `discovery/` directory, `source` and `domain_ref` links into the contract, and the `pr-gate` proposal check (`leitwerk proposal-guard`); see [doc/discovery-and-proposals.md](doc/discovery-and-proposals.md) |
| ❌ | **Strict network egress allowlist (`llm-only` proxy)** | Only `network: none` is kernel-enforced today; agent containers have unrestricted outbound network |
| ❌ | **Service sidecars / Digital Twins** | No built-in multi-container database, browser, or mock-API sidecar runner yet |
| ❌ | **Fine-grained per-REQ baseline lock** | Currently one global SHA-256 lock across `specs/` |

---

## 13. How Leitwerk Compares to Other Frameworks

Tools in the AI coding ecosystem solve different layers of the problem. Leitwerk does **not** replace coding CLIs like Claude Code or Gemini (`agy`); it **orchestrates and constrains them** inside a repeatable engineering pipeline.

### Landscape by Category

| Category | Well-Known Tools | Primary Focus | Key Difference from Leitwerk |
| :--- | :--- | :--- | :--- |
| **Spec-Driven Toolkits (SDD)** | **GitHub Spec Kit**, **OpenSpec**, **Kiro**, **BMAD Method** | Structuring prompts, specs, plans, and task lists inside your repo or IDE | Strong spec workflows (especially OpenSpec for brownfield deltas and Kiro as a unified IDE), but they do **not** provide container/kernel isolation, cross-vendor PR review enforcement, hidden `holdout/main` E2E execution, or automated `git worktree` fleet execution. |
| **Interactive & Autonomous Coding Agents** | **Claude Code**, **Aider**, **OpenHands**, **SWE-agent**, **Devin** | The agent loop that edits code, runs tools, and opens PRs | Much broader model support (**OpenHands** / **Aider** support 100+ LLMs via LiteLLM/Ollama) or managed cloud VMs (**Devin**). Usually operate as a single-model loop without enforced cross-vendor review, frozen SHA-256 spec contracts, or hidden holdout branches. |
| **Multi-Agent Orchestrators & Software Factories** | **Ralph**, **Gas Town** (+ Beads), **StrongDM Attractor**, **MetaGPT**, **Stripe Minions** *(internal)* | Unattended multi-step loops, parallel worktrees, or graph-driven delivery pipelines | **Ralph** focuses on minimalist single-agent fresh-context loops; **Gas Town** scales to 20 to 30 parallel workers with higher operational complexity; **Attractor** models factories as DOT state-machine graphs; **MetaGPT** simulates org-chart SOPs. |

### What Makes Leitwerk Distinct

Leitwerk combines five deterministic engineering mechanisms in one small, upgradeable CLI (`uv tool`):

1. **Enforced cross-vendor independence:** One model builds; a different model audits specs, writes blind tests, and reviews every PR (checked deterministically by `leitwerk validate`).
2. **Hidden holdouts bound to real release approval:** Acceptance tests live on an isolated orphan branch (`holdout/main`) invisible to coding agents, and `leitwerk release check` executes them against the built release candidate before emitting `evidence.json`.
3. **Pluggable isolation with host-held secrets:** Host always owns `.git` and tokens. Pick `podman` (rootless OCI container + polyglot `Containerfile.toolchain` with CI parity), `bwrap` (15 ms Linux kernel sandbox without image builds), or `unboxed` (zero-setup host execution).
4. **Dual-speed delivery plus anti-rot enforcement:** Full spec-driven baseline flow (`manual`, `queue`, or path-disjoint parallel `fleet` worktrees) alongside bounded one-shot maintenance (`leitwerk task`, with independent base-vs-fix fail-to-pass verification for bugfixes) and deterministic architectural checks (`leitwerk fitness` + secret scanner).
5. **Central engine, thin consumer repos:** `leitwerk init` and `leitwerk upgrade` keep factory improvements out of your implementation codebase while running governance checks via GitHub Reusable Workflows.

### When to Choose Another Tool Instead

- **Existing messy codebase with minimal setup friction:** Choose **OpenSpec** (for lightweight spec deltas), **Claude Code**, or **Aider**.
- **All-in-one spec-driven IDE experience:** Choose **Kiro**.
- **100+ LLM providers, local Ollama models, or a hosted web workspace:** Choose **OpenHands** or **Aider**.
- **Zero-infrastructure managed cloud agent:** Choose **Devin**.
- **20 to 30+ parallel agent swarms:** Look at **Gas Town**.
- **Simple solo overnight loop over a `todo.md` / `prd.json`:** Choose **Ralph**.

### Ponytail

[Ponytail](https://github.com/DietrichGebert/ponytail) is a set of prompt skills for about 20
coding agents (Claude Code, Codex, opencode and others). Its core skill tells one agent to make
the smallest change that fully solves a task. Its `task-to-pr` skill takes a task to a reviewed
pull request: worktree, code, tests, PR, then up to 10 rounds with a fresh review agent that
posts inline comments, which the main agent fixes, answers and resolves.

**Shared ideas**

- A fresh reviewer with no chat history reads the change.
- Findings sit as inline comments on the PR, and fixed threads get resolved.
- Each task runs in its own git worktree, so several tasks can run at once.
- A human still presses merge.
- Leitwerk took four ideas from Ponytail (0.15.0): a decisions list that reviewers must
  respect, a concrete case for every finding, the smallest-change ladder for implementers,
  and the `shortcut:` marker with its ledger (`leitwerk debt`).

**Differences**

| | Ponytail | Leitwerk |
| :--- | :--- | :--- |
| What it is | Prompt skills, run by the agent you already use | A CLI engine that drives roles, gates and runtimes |
| Input | A ticket or a task from the chat | A frozen contract: HLR, requirements, ADRs, baseline lock |
| Who judges a finding | The agent that wrote the code, with a proof from the code | A different model; the author may not verify its own work |
| Tests | Written by the coding agent | Test-first, plus blind component and hidden holdout tests by other models |
| Review rounds | Full review, up to 10 rounds, all fixes in the same PR | Delta reviews with a round limit; open blockers go to the operator (`gate:decision`), corner cases to deduplicated follow-up issues |
| Isolation | The host agent's own sandbox | Pluggable runtimes (`podman`, `bwrap`, `unboxed`), path guards, host-held secrets |
| State | The PR and the chat | GitHub issues, PRs, labels and files; never the chat |

**Goals**

Ponytail aims at one person who wants a finished, lean PR with little setup. Leitwerk aims at a
project that needs traceable proof that the code meets a contract, with independent checks
that do not depend on the model that wrote the code. Use Ponytail for quick work in an existing
repo. Use Leitwerk when the spec, the audit trail and independent verification matter.

## 14. Sharing a project and handing off work

Start with one operator when possible. A single operator can run a queue or use
`fleet` to spread independent tickets across several agent worktrees. When two
people need to steer different features, each can use a separate clone and their
own GitHub account. Agree on a single assignee per ticket before starting.

```mermaid
flowchart TD
    P["Shared project · frozen requirements and GitHub issues"]
    P --> A["Alice · individual · queue"]
    P --> B["Ben · individual · fleet"]
    A --> X["#21 · Alice · workspace picker"]
    B --> Y["#22 · Ben · export"]
    B --> Z["#23 · Ben · keyboard navigation"]
    X --> R["Independent review and CI per PR"]
    Y --> R
    Z --> R
    R --> M["Shared main and operator journal"]
    M -. "after #21 merges" .-> D["#24 · Ben · reopen workspace"]
```

### Choose the tickets you work on

Work mode determines **whose tickets** to run. Flight level determines **how
many run at once**. Work mode lives in the ignored `.leitwerk/local.toml` of
each checkout. Switching it does not change anyone else's settings on GitHub.

| Work mode | Eligible tickets |
| --- | --- |
| `individual` (default) | Tickets assigned to your authenticated GitHub login. For unassigned tickets, the issue author is the fallback owner. |
| `all` | Tickets from any owner. Dependencies, gates, reviews and branch protection still apply. |

`leitwerk create-issues` assigns new slices to the creator. To hand a ticket to a
colleague, replace the assignee on GitHub. Multiple assignees make a ticket
eligible for each of them. Use `gh api user --jq .login` to check your account.
Your Linux username can differ from your GitHub login.

```sh
leitwerk work-mode
leitwerk flight-level
leitwerk fly --dry-run
```

The project status covers the whole team. Use the dry run for your own execution
plan. In the example, Ben can start #22 and #23 while Alice works on #21. His
ticket #24 waits for #21. Record this dependency with the upstream slice slug
under **Dependencies**. Keep dependent tickets in the same milestone when
filtering a flight by milestone.

If Alice is away, agree who will take over. Check for an existing branch, open
PR and active worker first. For one ticket, reassign it. To cover the whole queue
temporarily, preview all owners and run one wave before restoring the default.

```sh
leitwerk work-mode all
leitwerk fly --dry-run
leitwerk fly --once --stop-on-halt
leitwerk work-mode individual
```

The setting persists until you change it. Restore it even after a failed run.
Ownership is a scheduling convention. Separate operators can still start the
same ticket or make overlapping changes. Check assignees, active PRs and write
paths together. If changes overlap, agree on the merge order, update the second
branch and repeat the affected tests and review.

### Leave the next operator a useful starting point

`leitwerk init` creates `.leitwerk/orchestrator.jsonl`. Existing projects receive it
through `leitwerk upgrade`. At session start, read `AGENTS.md`, run `leitwerk status`
and `leitwerk guide`, then use `leitwerk journal` to read the last three entries.
Check the current branch, issues, PRs and local settings before continuing.

Append a checkpoint when a phase ends, a decision changes the plan, work is
blocked or another operator takes over. Include issue numbers, evidence and a
specific next action. One example after the first merge is

```sh
leitwerk journal \
  --goal "Let users reopen a workspace from the picker" \
  --work "Merged #21 via PR #31. Verified the picker with both sample projects." \
  --result "CI passed. The picker returns the selected manifest." \
  --next "Ben can start #24 after fetching main. Check cancellation first." \
  --blockers "Native keyboard testing is still pending."
```

The command records the operator, UTC time, Git revision, branch and active modes.
Commit the journal through the normal branch and PR workflow so colleagues can
read it after fetching. Keep secrets, raw run output and personal data out.
Correct an earlier entry by appending another. Each entry occupies one line.
The `merge=union` rule in `.gitattributes` keeps independent additions when
branches merge. Git may combine them in a different order from their timestamps.
Use `leitwerk journal --last 10` when parallel work needs more context.
