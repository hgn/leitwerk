"""The concept check: what `leitwerk phase develop` needs from a project that leaves `concept`.

The check only looks at what changed since it last passed (`phase-checks.yaml`):

1. the spec-auditor checks the changed elements against the rest of the contract, and the
   discovery-auditor checks `discovery/` when it changed,
2. the component-test-author writes tests for the main flows of the changed REQs and returns
   test ideas it did not write,
3. a new baseline is frozen when the contract differs from the last lock.

Contradictions and REQs without any test approach block. Everything else is listed. The results
go into a pull request that carries the record, the new tests and the lock.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from leitwerk import phasechecks as pc
from leitwerk.checkflow import (
    CONCEPT_LABEL,
    CheckError,
    CheckResult,
    RoleRunner,
    check_worktree,
    file_issues,
    git,
    open_check_pr,
    open_issues,
    pr_number,
    publish,
)
from leitwerk.config import load_roles_config
from leitwerk.discoverygate import discovery_tree
from leitwerk.gates import run_entry_gate
from leitwerk.github import format_finding
from leitwerk.models import BaselineLock, RequirementsFile
from leitwerk.testfirst import blind_requirement_ids

_TRAILING_NUMBER = re.compile(r"^(.*?)(\d+)([^\d]*)$")
TITLE_LIMIT = 90
FLOW_TEXT = (
    "Scope: the main flows of each REQ (acceptance criterion, spec examples and the error paths "
    "a normal user hits). Write no boundary matrix and no exotic input probes. Tests fail until "
    "the REQ is built, and that is fine. Tag every test with its exact REQ ID. For each REQ that "
    "has no written test, return test ideas in `test_ideas`."
)


@dataclass
class ConceptState:
    changed: list[str] = field(default_factory=list)
    discovery_changed: bool = False
    freeze_needed: bool = False

    @property
    def clean(self) -> bool:
        return not (self.changed or self.discovery_changed or self.freeze_needed)

    @property
    def requirements(self) -> list[str]:
        return [key for key in self.changed if key.startswith("REQ-")]


def concept_state(root: Path) -> ConceptState:
    """What changed since the last concept check. Raises PhaseChecksError on a broken contract."""
    checks = pc.load_phase_checks(root)
    hashes = pc.element_hashes(root)
    return ConceptState(
        changed=pc.stale_elements(checks, hashes),
        discovery_changed=pc.discovery_changed(root, checks),
        freeze_needed=pc.freeze_needed(root, hashes),
    )


def next_baseline_name(name: str) -> str | None:
    """Raise the last number of a name: baseline-4.5 becomes baseline-4.6. None without a number."""
    found = _TRAILING_NUMBER.match(name)
    if found is None:
        return None
    head, number, tail = found.groups()
    return f"{head}{int(number) + 1:0{len(number)}d}{tail}"


def choose_baseline(root: Path, explicit: str | None) -> tuple[str, bool]:
    """The baseline name to freeze and whether it was derived from the current lock."""
    if explicit:
        return explicit, False
    lock = root / "specs/baseline.lock.json"
    if not lock.is_file():
        raise CheckError("there is no baseline yet: choose a name with `--baseline NAME`")
    try:
        current = BaselineLock.model_validate_json(lock.read_text(encoding="utf-8")).baseline
    except ValueError as exc:
        raise CheckError(f"cannot read {lock}: {exc}") from None
    derived = next_baseline_name(current)
    if derived is None:
        raise CheckError(
            f"cannot derive a name from '{current}': choose one with `--baseline NAME`"
        )
    return derived, True


def _short(text: str) -> str:
    flat = " ".join(text.split())
    return flat if len(flat) <= TITLE_LIMIT else flat[: TITLE_LIMIT - 3].rstrip() + "..."


def _blockers(payload: dict[str, Any]) -> list[dict[str, Any]]:
    return [f for f in payload.get("findings", []) if f.get("severity") == "blocker"]


def _others(payload: dict[str, Any]) -> list[dict[str, Any]]:
    return [f for f in payload.get("findings", []) if f.get("severity") != "blocker"]


def _run(runner: RoleRunner, wt: Path, role: str, skill: str, prompt: str) -> dict[str, Any]:
    payload = runner(wt, role, skill, prompt)
    if payload.get("status") == "halt":
        raise CheckError(f"the {role} halted: {payload.get('summary', '')}")
    return payload


def _need_roles(root: Path, roles: list[str]) -> None:
    configured = load_roles_config(root).roles
    missing = [role for role in roles if role not in configured]
    if missing:
        raise CheckError(f"roles.toml has no {', '.join(missing)} role. Run `leitwerk upgrade`.")


def _req_block(wt: Path, req_ids: list[str]) -> str:
    data = yaml.safe_load((wt / "specs/requirements.yaml").read_text(encoding="utf-8")) or {}
    known = {r.id: r for r in RequirementsFile.model_validate(data).requirements}
    return "\n".join(
        f"- {rid}: {known[rid].title}. {known[rid].statement} Criterion: {known[rid].criterion}"
        for rid in req_ids
        if rid in known
    )


def _ideas(payload: dict[str, Any], wanted: list[str]) -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    for item in payload.get("test_ideas", []) or []:
        rid = str(item.get("req_id", ""))
        ideas = [str(i).strip() for i in item.get("ideas", []) if str(i).strip()]
        if rid in wanted and ideas:
            found.setdefault(rid, []).extend(ideas)
    return found


def _finding_items(
    source: str, blockers: list[dict[str, Any]], title_tag: str
) -> list[tuple[str, str]]:
    items = []
    for finding in blockers:
        text = str(finding.get("actual") or finding.get("expected") or "")
        title = f"[DEFECT] Concept check: {title_tag}{_short(text)}"
        body = (
            f"This is a blocking finding of the concept check ({source}). The concept check "
            "must pass before the project phase can move from `concept` to `develop`. Fix the "
            "contract (a contract change needs an accepted proposal), then run "
            "`leitwerk phase develop` again.\n\n" + format_finding(finding)
        )
        items.append((title, body))
    return items


def _pr_body(
    *,
    baseline: str | None,
    checked: list[str],
    refs: list[str],
    listed: list[str],
    tests: list[str],
    ideas: dict[str, list[str]],
) -> str:
    lines = [
        "Concept check record. `.leitwerk/phase-checks.yaml` is written by Leitwerk.",
        "",
        f"Checked elements: {len(checked)} ({', '.join(checked[:12])}"
        f"{', ...' if len(checked) > 12 else ''}).",
        f"Blocking findings: {', '.join(refs) if refs else 'none'}.",
    ]
    if baseline:
        lines.append(f"Baseline frozen: {baseline}.")
    if tests:
        lines.append(
            f"New component tests: {len(tests)} file(s). They fail until the REQ is built."
        )
    if ideas:
        lines.append(f"Test ideas recorded for {len(ideas)} REQ(s).")
    if listed:
        lines.extend(["", "Non-blocking findings:", *listed])
    return "\n".join(lines)


def _record(
    checks: pc.PhaseChecks,
    hashes: dict[str, str],
    stale: list[str],
    tree: str | None,
    ideas: dict[str, list[str]],
) -> pc.PhaseChecks:
    day = pc.today()
    concept: dict[str, pc.ConceptEntry] = {}
    for key, digest in hashes.items():
        if key in stale:
            concept[key] = pc.ConceptEntry(hash=digest, checked=day, ideas=ideas.get(key, []))
        else:
            concept[key] = checks.concept[key]
    if tree is not None:
        concept[pc.DISCOVERY_KEY] = pc.ConceptEntry(hash=tree, checked=day)
    return pc.PhaseChecks(concept=concept, quality=checks.quality, changes=checks.changes)


def ensure_concept_check(
    root: Path, *, target: str, baseline: str | None, runner: RoleRunner
) -> CheckResult:
    """Pass at once when nothing changed since the last check, else run it and open the PR."""
    try:
        state = concept_state(root)
    except pc.PhaseChecksError as exc:
        raise CheckError(f"cannot read the contract: {exc}") from None
    findings = open_issues(root, CONCEPT_LABEL)
    if state.clean:
        if findings:
            refs = ", ".join(f"#{n}" for n, _t in findings)
            return CheckResult(
                False,
                [
                    f"Concept check: {len(findings)} open finding(s) ({refs}).",
                    f"Fix the findings, then run `leitwerk phase {target}` again.",
                ],
                1,
            )
        return CheckResult(True, ["Concept check: passed (nothing changed since the last check)."])
    pending = open_check_pr(root, "concept")
    if pending is not None:
        return CheckResult(
            False,
            [
                f"Concept check: the record is in open PR #{pending[0]} ({pending[1]}).",
                f"Merge PR #{pending[0]} and pull, then run `leitwerk phase {target}` again.",
            ],
            1,
        )
    return _run_check(root, state, target=target, baseline=baseline, runner=runner)


def _run_check(
    root: Path, state: ConceptState, *, target: str, baseline: str | None, runner: RoleRunner
) -> CheckResult:
    name, derived = choose_baseline(root, baseline) if state.freeze_needed else (None, False)
    with check_worktree(root, "concept") as (wt, branch):
        if pc.element_hashes(wt) != pc.element_hashes(root):
            raise CheckError(
                "the contract of this checkout differs from origin/main: merge your spec "
                "changes (with their proposal), pull, then run the command again"
            )
        roles = ["spec-auditor", "component-test-author"]
        if state.discovery_changed:
            roles.append("discovery-auditor")
        _need_roles(wt, roles)
        if name is not None:
            gate = run_entry_gate(wt, name)
            if not gate.ok:
                raise CheckError("cannot freeze a baseline:\n  " + "\n  ".join(gate.messages))
        checks = pc.load_phase_checks(wt)
        hashes = pc.element_hashes(wt)
        stale = pc.stale_elements(checks, hashes)
        blockers: list[tuple[str, list[dict[str, Any]]]] = []
        listed: list[str] = []
        if stale:
            prompt = (
                "Concept check. These contract elements are new or changed since the last "
                f"check: {', '.join(stale)}. Follow the skill consistency-check for them against "
                "the rest of `specs/`: contradictions, REQs without an HLR, HLRs without a REQ, "
                "undefined terms. Report each contradiction as a blocker."
            )
            audit = _run(runner, wt, "spec-auditor", "consistency-check", prompt)
            blockers.append(("spec-auditor", _blockers(audit)))
            listed += [
                f"- spec-auditor: {_short(str(f.get('actual', '')))}" for f in _others(audit)
            ]
        if state.discovery_changed:
            prompt = (
                "Concept check. `discovery/` changed since the last check. Follow the skill "
                "audit-discovery: vision and event model against the contract in `specs/`."
            )
            audit = _run(runner, wt, "discovery-auditor", "audit-discovery", prompt)
            blockers.append(("discovery-auditor", _blockers(audit)))
            listed += [
                f"- discovery-auditor: {_short(str(f.get('actual', '')))}" for f in _others(audit)
            ]
        reqs = [key for key in stale if key.startswith("REQ-")]
        ideas: dict[str, list[str]] = {}
        if reqs:
            prompt = (
                f"Concept check. Write component tests into tests/component for these REQs.\n"
                f"{_req_block(wt, reqs)}\n\n{FLOW_TEXT}"
            )
            authored = _run(runner, wt, "component-test-author", "write-component-tests", prompt)
            ideas = _ideas(authored, reqs)
        items: list[tuple[str, str]] = []
        for source, found in blockers:
            items += _finding_items(source, found, "")
        covered = blind_requirement_ids(wt)
        for rid in reqs:
            if rid not in covered and rid not in ideas:
                items.append(
                    (
                        f"[DEFECT] Concept check: {rid} has no test approach",
                        f"{rid} has no component test and no test idea. A REQ needs at least a "
                        "test approach before the project phase can move from `concept` to "
                        "`develop`. Make the criterion testable (a contract change needs an "
                        "accepted proposal) or describe how to test it.",
                    )
                )
        refs = file_issues(root, CONCEPT_LABEL, items)
        pc.save_phase_checks(wt, _record(checks, hashes, stale, discovery_tree(wt), ideas))
        tests = sorted(p for p in _new_tests(wt))
        body = _pr_body(
            baseline=name, checked=stale, refs=refs, listed=listed, tests=tests, ideas=ideas
        )
        url = publish(
            root,
            wt,
            branch,
            subject="phase: concept check",
            commit_body="Record of the concept check, written by `leitwerk phase`.",
            pr_body=body,
        )
    number = pr_number(url)
    lines = []
    if derived and name:
        lines.append(f"Baseline: {name} (derived from the last lock; `--baseline NAME` chooses).")
    if refs:
        lines.append(
            f"Concept check: {len(refs)} finding(s) ({', '.join(refs)}), record in PR #{number}."
        )
        lines.append(
            f"Fix the findings ({', '.join(refs)}), merge PR #{number}, then run "
            f"`leitwerk phase {target}` again."
        )
    else:
        lines.append(f"Concept check: no blocking findings, record in PR #{number}.")
        lines.append(f"Merge PR #{number}, then run `leitwerk phase {target}` again.")
    lines.extend(listed)
    return CheckResult(False, lines, 1)


def _new_tests(wt: Path) -> list[str]:
    out = git(wt, "status", "--porcelain", "--untracked-files=all", "--", "tests/component")
    return [line[3:] for line in out.stdout.splitlines() if line.strip()]
