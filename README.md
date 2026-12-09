# Leitwerk

Reusable, language-agnostic **agentic software factory shell** (Python / `uv`, Rootless Podman, orphan `holdout/main` E2E tests, cross-vendor second-model review, and Mission Control).

**Leitwerk** wraps any software repository (Python, Go, Rust, TypeScript, C++) with deterministic guardrails (*Leitplanken*), live progress visibility (*Leitstand*), and an automated vertical-slice build loop (*Werk*) without duplicating engine code into product repositories.

## Quick Start (Any New or Existing Project)

```bash
# 1. Install the Leitwerk CLI once (or run directly via uvx)
uv tool install git+https://github.com/hgn/leitwerk@v0.2.0

# 2. Bootstrap the complete factory shell inside your project repo (pure Python, no shell scripts)
cd /path/to/your-project
leitwerk init --codeowner @your-github-handle --with-github --build-containers

# 3. Verify host setup, one-time isolated OAuth logins, and live Podman locks
leitwerk doctor
leitwerk selftest
leitwerk auth-agy
leitwerk auth-claude

# 4. See where the project stands and get the exact next command
leitwerk status
leitwerk dashboard --open
```

To pull future improvements from a new Leitwerk release without touching your `specs/`, `product/`, `product.toml`, `ratchet.json`, or project-specific skills:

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

## 6. Day-to-Day Operations (Common Tasks)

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

## 7. Current Platform Support and Limitations

Legend: ✅ implemented today · ❌ not yet implemented (planned roadmap).

### Control Plane and Git Forge
| Status | Target | Details |
| :---: | --- | --- |
| ✅ | **GitHub** | `gh` CLI, Issues, Labels, PRs, Auto-Merge, Reusable Workflows, pinned Mission Control issue |
| ❌ | **GitLab** | Not yet implemented |
| ❌ | **Gitea / Forgejo** | Not yet implemented |
| ❌ | **Jira** | Not yet implemented |

### Container Runtime
| Status | Target | Details |
| :---: | --- | --- |
| ✅ | **Rootless Podman** | Isolated agent loops (`--userns=keep-id`), `leitwerk selftest`, `build-containers`, `product-check` |
| ✅ | **Docker (Build and CI)** | `leitwerk build-containers` and `leitwerk product-check --in-container` (including GitHub Actions CI) |
| ❌ | **Docker (Agent Loop)** | Local `planner`, `implementer`, and `reviewer` loop currently requires Rootless Podman |
| ❌ | **Lima / Colima** | Not yet implemented |
| ❌ | **Host-only Mode (No Container)** | Not yet implemented for agent loops |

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
| ❌ | **Parallel DAG slice execution** | Running independent slices simultaneously via `git worktrees` |
| ❌ | **Fine-grained per-REQ baseline lock** | Currently one global SHA-256 lock across `specs/` |
