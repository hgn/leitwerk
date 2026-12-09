# Leitwerk

**Leitwerk** is a reusable, language-agnostic **software factory harness** that turns human-approved specifications into independently verified vertical slices, sequentially (`manual` / `queue`) or in parallel (`fleet`).

### What Problem Does Leitwerk Solve?
Autonomous coding agents fail in predictable ways as a codebase grows: they grade their own homework, edit tests or specs to make failing checks pass, accumulate context rot across long chats, and drift away from architectural decisions.

Leitwerk replaces ad-hoc agent prompting with **deterministic engineering boundaries**:
- **Contract before code:** Specifications (`specs/`) are frozen with a SHA-256 baseline lock and stay strictly read-only for coding agents.
- **Author != Verifier != Merger:** One model family plans and implements; a different model family audits specs, writes blind tests, and reviews every PR.
- **Hidden acceptance tests:** End-to-end holdout tests live on an isolated orphan branch (`holdout/main`) that coding agents never see.
- **Pluggable isolation and autonomy:** Pick the execution runtime (`podman`, `bwrap`, or `unboxed`) and Flight Level (`manual`, `queue`, or `fleet`) that match your risk tolerance and machine.
- **Single-command visibility (Mission Control):** Terminal compass, pinned GitHub Mermaid graph, local HTML dashboard, and central KPIs without running any server or committing logs to Git.
- **Zero engine duplication:** Install `leitwerk` once via `uv`. Product repos hold only their own specs, code, toolchain layer, and thin GitHub Reusable Workflow wrappers, and pull factory updates via `leitwerk upgrade`.

## Getting Started: Two Entry Paths

Leitwerk is **primarily designed and optimized for new projects (Path A)**. Adopting an existing repository (Path B) is possible, but requires upfront structural and specification work before the automated loop can run cleanly.

### Path A (Primary, Recommended): Starting a New Project (Greenfield)

```bash
# 1. Install the Leitwerk CLI once (or run directly via uvx)
uv tool install git+https://github.com/hgn/leitwerk@v0.5.0

# 2. Initialize a new repository and bootstrap the factory shell (pure Python, no shell scripts)
mkdir my-project && cd my-project
git init -b main

# Interactive wizard (asks for runtime, forge, forge owner, and forge label setup):
leitwerk init

# Or explicit non-interactive setup (choose your isolation level upfront):
#   Podman (full container isolation; builds layered containers automatically):
leitwerk init --runtime podman --forge github --forge-owner @your-handle --setup-forge
#   Bubblewrap (fast Linux kernel sandbox, no container image build):
leitwerk init --runtime bwrap --forge github --forge-owner @your-handle --setup-forge
#   Unboxed (zero-setup host execution, uses existing CLI logins directly, no sandbox):
leitwerk init --runtime unboxed --unsafe --forge github --forge-owner @your-handle --setup-forge

# 3. Verify your selected runtime and isolation locks
leitwerk doctor
leitwerk selftest

# 4. Complete one-time isolated OAuth logins (skip if using '--runtime unboxed --unsafe')
leitwerk auth-agy
leitwerk auth-claude

# 5. Check your status and follow the single next command to author Baseline 1
leitwerk status
leitwerk dashboard --open
```

> [!TIP]
> `--runtime podman` automatically builds the layered project containers (`--no-build-containers` skips the build). `--forge` accepts `github` or `none` today and reserves `gitlab`, `gitea`, and `jira` for future forge adapters. You can change the isolation backend later at any time with `leitwerk runtime`.

### Path B (Secondary): Onboarding an Existing Repository (Brownfield)

> [!NOTE]
> Existing repositories are **not** Leitwerk's primary optimization target. Because Leitwerk enforces strict path boundaries, frozen specifications, and isolated build/test seams, you must prepare an existing codebase before running automated slices.

Complete these manual preparation steps after installing `leitwerk` and running `leitwerk init` inside a branch of your existing repository:

1. **Align directory boundaries (`product/` and `tests/component/`):**
   - Leitwerk's mount matrix and host path guards assume application code and unit tests live under `product/` and black-box component tests live under `tests/component/`.
   - Move existing source trees into `product/` (or plan a clean migration PR) so implementer agents only ever receive write access to `product/`.
2. **Backfill the binding contract (`specs/`):**
   - Capture the existing system's core goals and non-goals in `specs/hlr.yaml`.
   - Document already-settled tech stack and interface choices as `accepted` ADRs in `specs/adr/` so agents respect existing architecture instead of rewriting it.
   - Define domain terms in `specs/glossary.yaml`, derive requirements for upcoming work, and freeze Baseline 1 with `leitwerk gate entry --baseline baseline-1`.
3. **Wire your existing runtime and build environment:**
   - **If you want full container isolation (`podman`, default):** Port the language compilers and SDKs from your existing `Dockerfile`, devcontainer, or CI setup into the project-owned `.leitwerk/containers/Containerfile.toolchain`, then run `leitwerk build-containers`.
   - **If you want to start immediately with your host toolchain:** Switch to `leitwerk runtime bwrap` (Linux kernel sandbox, no container image build) or `leitwerk runtime unboxed --unsafe` (uses your host toolchain and existing CLI logins directly, no sandbox).
   - Map your existing lint, build, and test commands into `.leitwerk/config/product.toml` and verify them end-to-end with `leitwerk product-check --in-container --build` (or `leitwerk product-check` on host).
4. **Reconcile existing GitHub Actions workflows:**
   - `leitwerk init` adds thin reusable workflow wrappers (`pr-gate.yml`, `ci.yml`, `nightly.yml`, `release.yml`, `dispatch.yml`). Review your pre-existing `.github/workflows/` files to avoid duplicate CI jobs or conflicting branch-protection check names.
   - Confirm the isolated orphan branch `holdout/main` was created and push it (`git push origin holdout/main`).
5. **Start conservatively at Flight Level `manual`:**
   - Keep Flight Level at `manual` and run your first slices with `leitwerk ticket --issue <nr> --no-auto-merge` until the contract, toolchain, and review loop are proven against your existing code.

### Upgrading Leitwerk in Any Project
To pull future improvements from a new Leitwerk release without touching your `specs/`, `product/`, `Containerfile.toolchain`, `product.toml`, `ratchet.json`, or project-specific skills:

```bash
uv tool upgrade leitwerk
leitwerk upgrade
```

## 1. Repository Layout and Container Isolation

![Repository layout and Rootless Podman container isolation](assets/repo-and-isolation.png)

`leitwerk init` creates a clean, minimal structure inside your product repository while keeping the engine itself inside `hgn/leitwerk`:

```text
your-project/                       # Branch: main
├── AGENTS.md                       # <= 80 lines: entry point, precedence, standard commands
├── README.md                       # Product overview
├── .agents/                        # Managed core rules/roles/skills + your project-specific skills
│   ├── rules/                      # 4 always-on base rules (<= 50 lines/file)
│   ├── roles/                      # 11 role cards (YAML mounts + skills, <= 40 lines)
│   └── skills/<name>/SKILL.md      # 23 core skills + project stack/security/testing skills
├── .github/                        # Issue forms, CODEOWNERS, thin reusable workflow wrappers
├── .leitwerk/                      # Project config (product.toml, roles.toml, budgets.toml, ratchet.json),
│                                   # registries, Containerfiles, version.toml, managed-files.json
├── specs/                          # Single read-only contract (HLR, reqs, glossary, ADRs, spec, lock)
├── product/                        # Application code + unit tests (writable for implementer only)
└── tests/component/                # Independent black-box component tests (read-only for implementer)

Branch holdout/main                 # Isolated orphan branch (zero shared Git history with main)
├── manifest.yaml                   # test_id -> req_ids (>= 30% HLR-only)
└── tests/                          # Locked E2E acceptance tests (mounted at Exit Gate only)
```

### Core Isolation Guarantees
- **Host holds Git and secrets:** Agent containers never receive `.git`, `GH_TOKEN`, or `~/.ssh`.
- **Hardened Rootless Podman:** Every role runs with `--read-only --cap-drop=ALL --security-opt=no-new-privileges --userns=keep-id` on a `.git`-free snapshot with strict `:ro` and `:rw` mounts.
- **Persistent isolated OAuth:** `leitwerk auth-agy` and `leitwerk auth-claude` store credentials under `~/.local/share/leitwerk/` outside any Git repo and persist rotated refresh tokens cleanly after each run.
- **Honest network boundary:** Verification containers run with `--network=none`. Agent containers run with `network: unrestricted` so CLIs reach LLM endpoints.

### Pluggable Execution Runtimes (`podman`, `bwrap`, `unboxed`)
Leitwerk separates workspace staging and host path guards from the execution backend. Select the isolation tier that fits your machine in `.leitwerk/config/budgets.toml` (`[container].runtime`) or via CLI:

| Runtime | Isolation Level | Setup Required | Key Behavior |
| :--- | :--- | :--- | :--- |
| **`podman`** *(default)* | **High** (Rootless OCI container + cgroups + kernel `EROFS`) | `leitwerk build-containers` + `auth-agy` / `auth-claude` | Reproducible `Containerfile.toolchain`, `--read-only`, `--cap-drop=ALL`, `--network=none` on verify, RAM/CPU/PID limits |
| **`bwrap`** | **Medium-High** (Linux Bubblewrap kernel namespaces + `EROFS`) | Install `bubblewrap`; **no container image build** | Starts in ~15 ms, uses host toolchain directly, kernel `--ro-bind` on OS and `specs/`, `--unshare-net` on verify, isolated `agent_home` |
| **`unboxed`** *(unsafe)* | **Low** (no container or kernel sandbox) | **Zero setup** (uses existing host `agy` / `claude` logins and toolchain directly) | Runs in `.git`-free staged `workspace/` with `chmod a-w` soft-guard on `:ro` trees, strips `GH_TOKEN`/`SSH_AUTH_SOCK`, still enforces host `apply_verified_changes()` path guard; requires `--unsafe` |

```bash
leitwerk runtime                  # inspect active runtime and availability
leitwerk runtime podman           # default: full Rootless Podman container isolation
leitwerk runtime bwrap            # fast Linux Bubblewrap kernel sandbox (no image build)
leitwerk runtime unboxed --unsafe # zero-setup direct host execution (prints warning)
```

## 2. Roles, Cross-Vendor Independence, and Handoffs

![Factory roles, model independence, gates, and feedback loops](assets/roles-and-loops.png)

Hard rule: **Author != Verifier != Merger**, and **builder model family != verifier and test-author model family** (enforced by `leitwerk validate` from `.leitwerk/config/roles.toml`). Model Family A (`agy` / Gemini) handles specs, planning, and implementation; Model Family B (`claude` / Sonnet) handles independent audits, blind tests, and PR reviews.

![Inner ticket loop handoff across trigger, host orchestrator, ephemeral Podman containers, and GitHub outcomes](assets/inner-loop-handoff.png)

Agents never share a chat session and never poll GitHub:
1. **Trigger:** Run `leitwerk ticket --issue <nr>` locally, or attach the `run:agent` label on GitHub (triggers `.github/workflows/dispatch.yml` on your self-hosted Podman runner).
2. **Host-mediated loop (`planner` -> `implementer` -> `reviewer`):** Each role runs in a fresh ephemeral container layered with your project's `Containerfile.toolchain`, returning JSON validated directly against its skill `schema.json`.
3. **Structured guards:** On `changes_requested`, findings loop back to a fresh `implementer` container up to `max_iterations_per_ticket` or `max_runtime_seconds_per_run`, halting early on 3 structurally identical findings (`(rule_or_req, location)`). Quota errors pause with exit code `3`; expired OAuth pauses with exit code `4`.

## 3. Visibility, Mission Control, and Central KPIs

Every operator sees in 3 seconds where the project stands, what is done, what is blocked, and which single command comes next, with zero running servers and zero log bloat in Git:

| View | Command | What It Shows |
| --- | --- | --- |
| **Terminal compass** | `leitwerk status` | Current phase (1 to 5), slice progress bar, HLR/REQ/ticket tree, KPIs, and the single next command |
| **GitHub Mission Control** | `leitwerk status --sync-github` | One pinned GitHub issue (`[DASHBOARD] Factory Mission Control`) updated in-place with a colored Mermaid traceability graph (`HLR -> REQ -> Slice / PR`), ticket table, and KPIs |
| **Local HTML Mission Control** | `leitwerk dashboard --open` | Self-contained single-file HTML dashboard (`~/.local/share/leitwerk/dashboards/`) with 5-phase stepper, KPI cards, slice Kanban board, and traceability matrix |
| **Central KPI report** | `leitwerk kpi` | First-pass yield, HALT rate, average duration, token usage, and tracked cost from `~/.local/share/leitwerk/metrics/<repo>.jsonl` |

![Local HTML Mission Control dashboard showing next action, 5-phase stepper, KPI cards, slice Kanban board, and requirements traceability](assets/mission-control-dashboard.png)

Every PR opened by `leitwerk ticket` updates its PR body **in-place** (zero comment spam) with a status alert banner, 4-column KPI bar, pipeline timeline, changed files, and collapsible full step notes:

![In-place Pull Request Run Summary showing approval alert, KPI summary bar, pipeline timeline, and changed files](assets/pr-run-summary.png)

## 4. Guided Stack and Domain Skill Onboarding

Leitwerk ships with **23 core skills** (`.agents/skills/`), including **`token-efficiency`** (active on `planner`, `implementer`, and `reviewer`) and **`bootstrap-skills`**. Once your first architecture ADR picks the product language and stack, run:

```bash
leitwerk bootstrap-skills
```

This starts a guided 5-branch `/grill-me` interview (one question at a time) to add only the minimal project-specific skills you actually need:
1. Language and framework idioms (`<lang>-idioms` + `.leitwerk/config/product.toml` + optional container toolchain)
2. OWASP / ASVS security review tailored to your real attack surface
3. Domain and data-format invariants (at most 1 concise skill)
4. Verification tactics beyond unit tests (property-based testing, fuzzing, golden files)
5. Token budget and compact test output flags

`leitwerk validate` enforces **OWASP AST10** safety checks across all skills (blocking pipe-to-shell installers, SSH key reads, token exfiltration, and credential reads) plus zero orphan skills and hard line caps.

## 5. Polyglot Toolchains, CI Product Checks, and Staging Excludes

Leitwerk itself is written in Python, but product repositories have zero Python requirement and can mix any number of languages (for example Rust backend + TypeScript frontend + C++ library).

### Two-Layer Container Architecture (Zero Upgrade Conflicts)
- **Base layer (Leitwerk-managed, auto-updated by `leitwerk upgrade`):** `.leitwerk/containers/Containerfile.agent` and `.leitwerk/containers/Containerfile.verify` install only the harness dependencies (Debian slim, `dbus`, `gnome-keyring`, `ripgrep`, `jq`, `python3`, `entrypoint.sh`).
- **Project toolchain layer (Project-owned, never overwritten):** `.leitwerk/containers/Containerfile.toolchain` starts with `ARG BASE_IMAGE=...` / `FROM ${BASE_IMAGE}`. Add all compilers and SDKs your product needs in this one file.
- Run `leitwerk build-containers` to build both per-project images (`localhost/<project>-agent:latest` and `localhost/<project>-verify:latest`) cleanly without colliding with other Leitwerk projects on the same host.

### Polyglot `product.toml` and Automatic CI Parity
Configure one or multiple languages and single-step or multi-step commands in `.leitwerk/config/product.toml`:

```toml
[product]
name = "my-app"
languages = ["rust", "typescript"]
artifact = "product/target/release/my-app"

[staging]
exclude_dirs = []   # defaults already exclude node_modules, target, .venv, .gradle, .next, ...
keep_dirs = []

[commands]
setup = [["npm", "--prefix", "product/web", "ci"]]
lint = [["cargo", "clippy", "--", "-D", "warnings"], ["npm", "--prefix", "product/web", "run", "lint"]]
build = [["cargo", "build"], ["npm", "--prefix", "product/web", "run", "build"]]
unit_test = [["cargo", "test"], ["npm", "--prefix", "product/web", "test"]]
component_test = [["cargo", "test", "--test", "component"]]
```

- Run checks locally on host or inside the project toolchain container: `leitwerk product-check --in-container --build`.
- GitHub Actions (`reusable-ci.yml`) runs the exact same `leitwerk product-check --in-container --build --runtime docker` automatically once commands are configured (and skips cleanly in < 1 second while `[commands]` is still empty).
- Heavy build and dependency trees (`node_modules`, `target`, `.venv`, `.gradle`, `.next`, `CMakeFiles`, etc.) are excluded automatically during container staging, change hashing, host apply, and `leitwerk validate`.

## 6. Flight Levels and Autopilot (`manual`, `queue`, `fleet`)

### How Leitwerk Works by Default
Out of the box, Leitwerk starts at Flight Level **`manual`**. Nothing runs on its own and nothing executes in parallel:
- You explicitly trigger one vertical slice at a time with `leitwerk ticket --issue <nr>` (or by adding the `run:agent` label on GitHub).
- That single ticket runs its isolated `planner -> implementer -> reviewer` loop, opens or updates one Pull Request, and stops.
- `leitwerk fly` intentionally refuses to start while Flight Level is `manual`, so you can never launch an automated batch by accident.

### Available Flight Levels

| Flight Level | Execution Model | Parallelism | Default Auto-Merge | Best Used For |
| :--- | :--- | :---: | :---: | :--- |
| **`manual`** *(default)* | Explicit single ticket (`leitwerk ticket --issue <nr>`) | `1` | Off | First 5 slices of a project, risky architecture slices, learning the workflow |
| **`queue`** | Sequential autopilot (`leitwerk fly`): works through all open, unblocked DAG slices one after another | `1` | Off | Hands-off overnight runs with zero parallel merge-conflict risk |
| **`fleet`** | Parallel autopilot (`leitwerk fly`): runs independent DAG slices concurrently in isolated `git worktrees` | `max_parallel` (default `2`, up to `8`) | On | Larger baselines with multiple independent modules |

### Operational Effects and Built-in Safety Guardrails
Switching to `queue` or `fleet` changes how slices are scheduled and protected:
- **Isolated `git worktrees`:** Each worker launched by `leitwerk fly` runs inside its own detached temporary `git worktree` and cleans it up on exit. Your main working directory is never modified or left dirty.
- **DAG dependency ordering:** A slice is only eligible once every slice listed under `### Dependencies` is closed.
- **Automatic `allowed_paths` disjointness (`check_path_disjoint = true`):** In `fleet` mode, two open slices without a dependency edge still run sequentially if their `### Allowed Write Paths` overlap (or if either slice leaves paths unspecified). Only slices with strictly disjoint write paths run at the same time, preventing merge conflicts.
- **Cross-process OAuth lock and serialized reviews:** All parallel workers coordinate OAuth reads and refresh-token persistence via `fcntl.flock` under `~/.local/share/leitwerk/locks/`. By default (`max_concurrent_reviews = 1`), Claude `reviewer` calls serialize cleanly while Gemini `planner` and `implementer` containers run in parallel, protecting your Claude quota and refresh tokens.
- **Deterministic stop rules:**
  - **Exit code `3` (quota/rate limit)** or **Exit code `4` (expired OAuth):** `leitwerk fly` pauses immediately without starting more tickets.
  - **Exit code `2` (`gate:halt`):** The failing slice is halted and its dependent slices stay blocked. Independent slices finish unless `--stop-on-halt` is passed.
  - **Auto-merge wait loop:** When `auto_merge = true`, `leitwerk fly` waits between waves (`poll_interval_seconds`) for GitHub to merge approved PRs before launching dependent waves.

### How to Configure and Run Flight Levels
Flight Level settings are stored in your project-owned `.leitwerk/config/budgets.toml` under `[flight]` (never overwritten by `leitwerk upgrade`):

```toml
[flight]
level = "manual"            # manual | queue | fleet
max_parallel = 1            # 1 for manual/queue, 2..8 for fleet
auto_merge = false          # default false in manual/queue, true in fleet
check_path_disjoint = true  # serialize overlapping allowed_paths
max_concurrent_reviews = 1  # serialize reviewer runs across fleet workers
poll_interval_seconds = 30  # wait interval between waves for GitHub auto-merge
```

Use the CLI to inspect, switch, dry-run, or run the autopilot:

```bash
# Inspect current flight level (also shown in 'leitwerk status')
leitwerk flight-level

# Switch to sequential autopilot (1 slice at a time, manual PR merge)
leitwerk flight-level queue

# Switch to parallel fleet autopilot (up to 3 disjoint worktrees, auto-merge on)
leitwerk flight-level fleet --max-parallel 3

# Preview planned execution waves and blocked slices (0 LLM tokens!)
leitwerk fly --milestone baseline-1 --dry-run

# Run one wave only, or run the full baseline queue/fleet
leitwerk fly --milestone baseline-1 --once
leitwerk fly --milestone baseline-1 --stop-on-halt

# Return to safe single-ticket manual mode at any time
leitwerk flight-level manual
```

## 7. Day-to-Day Operations (Common Tasks)

### Check Progress and Next Command
```bash
leitwerk status
leitwerk dashboard --open
```

### Build the Next Open Ticket
```bash
leitwerk ticket --issue 1 --no-auto-merge   # inspect and merge first 5 slices manually
leitwerk ticket --issue 2                   # enables GitHub auto-merge once approved
```

### Add a New Feature or Change a Requirement
1. Edit `specs/hlr.yaml` (by hand or via `agy -i "Help me draft specs/hlr.yaml using /grill-me."`).
2. Run `leitwerk grill` to update glossary, ADRs, derived requirements, and `specs/spec.md`.
3. Cross-check and freeze the baseline:
   ```bash
   leitwerk run spec-auditor --skill consistency-check --prompt "Cross-check specs/ before baseline freeze."
   leitwerk gate entry --baseline baseline-1
   ```
4. For Baseline 1 (or stack changes), run `leitwerk bootstrap-skills`.
5. Turn the frozen spec into GitHub issues and blind tests:
   ```bash
   leitwerk run ticket-slicer --skill slice-tickets --prompt "Split frozen specs/ into small vertical feature tickets." > /tmp/slices.json
   leitwerk create-issues --from /tmp/slices.json --milestone baseline-1
   leitwerk run component-test-author --skill write-component-tests --prompt "Write black-box component tests for component-level REQ-IDs."
   leitwerk run holdout-test-author --skill write-holdout-tests --prompt "Write locked E2E acceptance tests (>= 30% HLR-only) and update manifest.yaml."
   ```
6. Build each open ticket with `leitwerk ticket --issue <nr>`.

### Report and Fix a Bug
1. Open a GitHub Issue using `.github/ISSUE_TEMPLATE/defect.yml`.
2. Triage with `defect-analyst` (`triage-defect`), build the fix + regression test via `leitwerk ticket --issue <nr>`, and run `escape-analysis` (change shared factory rules only on a proven shared process or harness gap).

### Handle a Stopped Run (`HALT` vs `PAUSED`)
- **Exit code `2` (`gate:halt`):** Spec conflict, 3 identical structured findings, timeout, or error. Read the Halt comment and PR Run Summary, decide in the issue, remove `gate:halt`, restore `status:open`, and re-run.
- **Exit code `3` (`PAUSED`, quota/rate limit):** Wait for provider reset and re-run (no strikes burned).
- **Exit code `4` (`PAUSED`, expired OAuth):** Re-run `leitwerk auth-agy` or `leitwerk auth-claude` and retry.

### Upgrade Leitwerk in an Existing Project
```bash
uv tool upgrade leitwerk
leitwerk upgrade
```
Updated core skills, rules, base containerfiles, and reusable workflow version pins land cleanly while project-owned files (`Containerfile.toolchain`, `product.toml`, `specs/`, `product/`, custom skills) and locally modified files are preserved (`SKIPPED` unless `--force`).

## 8. Current Platform Support and Limitations

Legend: ✅ implemented today · ❌ not yet implemented (planned roadmap).

### Control Plane and Git Forge
| Status | Target | Details |
| :---: | --- | --- |
| ✅ | **GitHub** | `gh` CLI, Issues, Labels, PRs, Auto-Merge, Reusable Workflows, pinned Mission Control issue |
| ❌ | **GitLab** | Not yet implemented |
| ❌ | **Gitea / Forgejo** | Not yet implemented |
| ❌ | **Jira** | Not yet implemented |

### Container and Execution Runtime
| Status | Target | Details |
| :---: | --- | --- |
| ✅ | **Rootless Podman (`podman`)** | Default: full container isolation (`--userns=keep-id`, kernel `EROFS`, cgroups), `selftest`, `build-containers`, `product-check` |
| ✅ | **Bubblewrap (`bwrap`)** | Lightweight Linux kernel sandbox (`--ro-bind`, `--unshare-pid`, `--unshare-net`), zero image build, uses host toolchain directly |
| ✅ | **Unboxed Mode (`unboxed`)** | Zero-setup direct execution using existing host CLI logins and toolchains (`--unsafe`, staged `cwd` + `chmod` soft-guard + stripped secrets + host path guard) |
| ✅ | **Docker (Build and CI)** | `leitwerk build-containers` and `leitwerk product-check --in-container` (including GitHub Actions CI) |
| ❌ | **Docker (Agent Loop)** | Local `planner`, `implementer`, and `reviewer` container loop currently uses Podman or `bwrap` |
| ❌ | **Lima / Colima** | Not yet implemented |

### Host Operating System
| Status | Target | Details |
| :---: | --- | --- |
| ✅ | **Linux** | Host CLI binaries (`agy`, `claude`) bind-mounted `:ro` into Debian containers |
| ❌ | **macOS** | Not yet implemented (Linux ELF bind-mounts into Debian containers are Linux-only today) |
| ❌ | **Windows** | Not yet implemented |

### LLM Providers and Agent CLIs
| Status | Target | Details |
| :---: | --- | --- |
| ✅ | **Google Gemini 4 (`agy` CLI)** | Isolated persistent OAuth keyring |
| ✅ | **Anthropic Claude Code (`claude` CLI)** | Isolated persistent OAuth credentials and strict JSON schema enforcement |
| ❌ | **OpenAI / OpenAI-compatible HTTP API** | Not yet implemented (only a legacy `codex` CLI stub exists) |
| ❌ | **Ollama / Local Models** | Not yet implemented |
| ❌ | **OpenRouter** | Not yet implemented |

### Polyglot Toolchains, Security, and Scaling
| Status | Capability | Details |
| :---: | --- | --- |
| ✅ | **Polyglot project toolchains** | Layered `Containerfile.toolchain`, multi-command `product.toml`, CI `product-check`, build-cache staging excludes |
| ❌ | **Strict network egress allowlist (`llm-only` proxy)** | Only `network: none` is kernel-enforced today; agent containers have unrestricted outbound network |
| ❌ | **Built-in secret scanner on agent diffs** | `gitleaks` / `trufflehog` gate before push |
| ✅ | **Parallel DAG slice execution** | Configurable Flight Levels (`manual`, `queue`, `fleet`) with `leitwerk fly`, isolated `git worktrees`, `allowed_paths` disjointness, OAuth locks, and serialized reviews |
| ❌ | **Fine-grained per-REQ baseline lock** | Currently one global SHA-256 lock across `specs/` |
