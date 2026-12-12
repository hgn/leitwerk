# AGENTS.md: {{project_name}} (Managed by Leitwerk)

Mandatory entry point for all agents. Short, strict, and machine-checked.

## Operator (interactive agent that runs Leitwerk for the human)
- You are the operator. The human decides and merges. You run the commands.
- First run `leitwerk status`. State lives in GitHub issues, PRs and files, never in chat or a state file.
- Run `leitwerk guide` once per session. It is the workflow handbook.
- Drive all work through Leitwerk roles. Never write implementation code yourself (Author != Verifier != Merger).
- Never merge a PR.
- Respect the project phase (`leitwerk phase`: `pilot` or `maintain`). Switching it is a human decision and needs a passed `leitwerk gate pilot-exit`.
- On `gate:decision` (exit code 5), the human chooses: `leitwerk decide --issue N defer` (merge with follow-up) or `leitwerk decide --issue N fix` (one targeted fix).

## Layout and Boundaries
- `specs/`: Contract (HLR, requirements, glossary, spec, ADRs, baseline lock). Read-only for implementers.
- `implementation/`: Application code and unit tests (writable for implementers).
- `tests/component/`: Independent black-box component tests (read-only for implementers, executable).
- `tests/scenarios/<name>/`: Fictive company workspaces with expected results, run end to end (read-only for implementers, executable, also used as showcase examples).
- `.leitwerk/`: Project factory config, registries, containers, and version pin.
- `.agents/`: Rules (`rules/`), role cards (`roles/`), skills (`skills/`).
- Branch `holdout/main`: Locked E2E acceptance tests (orphan branch, hidden from implementers).
<!-- leitwerk:project-begin -->
<!-- leitwerk:project-end -->

## Conflict Precedence
`specs/hlr.yaml` > `specs/requirements.yaml` > `specs/adr/` > `specs/spec.md` > GitHub Issue > Plan.

On any contradiction: **stop immediately** (`HALT`) and open a `clarification` issue. Never resolve conflicts alone.

## Hard Rules
1. **Author != Verifier != Merger.** Never review your own code. The implementer model must differ from the reviewer and test author models.
2. **Fresh context per step.** State lives in files and GitHub, never in chat history.
3. **Ticket-level test-first.** Write failing ticket tests from acceptance criteria before writing code.
4. **Glossary discipline.** Use only terms defined in `specs/glossary.yaml`.
5. **Immutability.** Never edit accepted ADRs or frozen baselines. Supersede an ADR or freeze a new baseline.
6. **Zero rot.** No run logs or snapshots in Git. Obey all `.agents/` line caps, hyphenated filenames in factory paths, and plain English (~80% ASD-STE100).
7. **Targeted double fix.** Every escaped defect requires an implementation regression test and escape analysis; change shared rules only when analysis proves a shared process or harness gap.

## Standard Commands
- Check project status: `leitwerk status`
- Open the HTML status report (progress, board, traceability, KPIs): `leitwerk dashboard --open`
- Bootstrap stack skills: `leitwerk bootstrap-skills`
- Select execution runtime (`podman` / `bwrap` / `unboxed`): `leitwerk runtime`
- Pilot exit gate (full review of main, required before `maintain`): `leitwerk gate pilot-exit`
- Show or switch the project phase (`pilot` / `maintain`): `leitwerk phase`
- Show or switch your model profile (per workstation, not committed): `leitwerk model-profile`
- Set or inspect flight level (`manual` / `queue` / `fleet`): `leitwerk flight-level`
- Run DAG queue or parallel fleet: `leitwerk fly --dry-run`
- Build layered project containers: `leitwerk build-containers`
- Run polyglot implementation checks: `leitwerk implementation-check --in-container`
- Run fast-track bugfix/maintenance task: `leitwerk task "Short task description"`
- Run architectural fitness and secret checks: `leitwerk fitness`
- List deliberate shortcuts (`shortcut:` code comments): `leitwerk debt`
- Validate repo: `leitwerk validate`
- Run factory selftest: `leitwerk selftest`
- Check host setup: `leitwerk doctor`
- Upgrade factory shell: `leitwerk upgrade`

## References
- Leitwerk guide: https://github.com/hgn/leitwerk
- Rules, roles, and skills: `.agents/rules/`, `.agents/roles/`, `.agents/skills/`

<!-- leitwerk:project-begin -->
<!-- leitwerk:project-end -->
