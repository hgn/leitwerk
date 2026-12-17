# AGENTS.md: {{project_name}} (Managed by Leitwerk)

Mandatory entry point for all agents. Short, strict, and machine-checked.

## Operator (interactive agent that runs Leitwerk for the human)
- You are the operator. The human decides and merges. You run the commands.
- First run `leitwerk status`. Project state lives in GitHub and project files, never in chat.
- Run `leitwerk guide` once per session. It is the workflow handbook.
- Drive all work through Leitwerk roles. Never write implementation code yourself (Author != Verifier != Merger).
- Never merge a PR.
- When the human says "let us change X" or "we need Y", run `leitwerk proposal new "<text>"` first. Do not write into `specs/` or `discovery/vision.md` yourself: `pr-gate` fails a contract PR without `Proposal: #N`. The human runs `leitwerk proposal accept N`.
- Respect the project phase of this checkout (`leitwerk phase`: `concept`, `develop` or `maintain`; not committed). Switching is a human decision: down is free, up needs the phase check (into `maintain` for now a passed `leitwerk gate pilot-exit`), and nothing may be running. In `concept`, `ticket`, `fly` and `task` stop.
- On `gate:decision` (exit code 5), the human chooses: `leitwerk decide --issue N defer` (merge with follow-up) or `leitwerk decide --issue N fix` (one targeted fix).

## Layout and Boundaries
- `specs/`: Contract (HLR, requirements, glossary, spec, ADRs, baseline lock). Read-only for implementers.
- `discovery/`: Vision (`vision.md`) and event model (`events.yaml`). Outside the contract, checked by `leitwerk validate`.
- `implementation/`: Application code and unit tests (writable for implementers).
- `tests/component/`: Independent black-box component tests (read-only for implementers, executable).
- `tests/scenarios/<name>/`: Fictive company workspaces with expected results, run end to end (read-only for implementers, executable, also used as showcase examples).
- `.leitwerk/`: Project factory config, registries, containers, and version pin.
- `.agents/`: Rules (`rules/`), role cards (`roles/`), skills (`skills/`).
- Branch `holdout/main`: Locked E2E acceptance tests (orphan branch, hidden from implementers).
<!-- leitwerk:project-begin -->
<!-- leitwerk:project-end -->

## Operator journal
- Run `leitwerk journal` at session start. Read only the last three entries by default.
- Check the named issues, PRs and current branch before resuming. GitHub and Git are authoritative.
- At handoff, a blocker or major progress, append one checkpoint with
  `leitwerk journal --goal ... --work ... --result ... --next ... [--blockers ...]`.
- Include issue numbers, evidence, remaining blockers and a concrete next action. No raw logs or secrets.
- Append corrections. Never rewrite history. Commit `.leitwerk/orchestrator.jsonl` through the PR workflow.
- Check `.leitwerk/local.toml` work mode with `leitwerk work-mode`. In `individual` mode, do
  work for the authenticated operator only. `all` mode is reserved for an explicit human choice.
- Compare the live phase, flight level, runtime, work mode and model profile with the user's
  request before starting work. Do not silently change these settings.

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
- Inspect `leitwerk status`, `leitwerk dashboard --open` and `leitwerk fly --dry-run`.
- Check `leitwerk phase`, `leitwerk runtime`, `leitwerk model-profile` and `leitwerk flight-level`.
- Use `leitwerk doctor`, `leitwerk bootstrap-skills`, `leitwerk build-containers` and `leitwerk upgrade`.
- Run `leitwerk validate`, `leitwerk fitness`, `leitwerk selftest` and `leitwerk implementation-check --in-container`.
- Capture every change with `leitwerk proposal new`. Then `proposal triage|accept|park|reject|list N`. Empty model: `leitwerk discover`.
- Check `leitwerk debt` before `leitwerk gate pilot-exit`. Use `leitwerk task "description"` for fast-track fixes.

## References
- Leitwerk guide: https://github.com/hgn/leitwerk
- Rules, roles, and skills: `.agents/rules/`, `.agents/roles/`, `.agents/skills/`

<!-- leitwerk:project-begin -->
<!-- leitwerk:project-end -->
