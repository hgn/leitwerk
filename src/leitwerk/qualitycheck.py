"""The quality check: what `leitwerk phase maintain` needs from a project that leaves `develop`.

Scope:

- every built REQ (all its slices are done) without a valid quality pass, and
- every change merged after a review in phase `develop` that names no REQ. Heuristic, kept
  simple: the newest 100 merged pull requests whose `leitwerk/review` status says
  "phase develop", whose text and closing issue carry no REQ ID, and that an earlier quality
  check did not cover (`changes` in the record).

Per REQ: the reviewer reviews at full depth (skill review-quality), the component-test-author
adds boundary and error tests, and the `deferred` follow-ups of the REQ must be closed or
labeled `accepted`. Blocker and major findings become `quality` tickets, minor findings are
listed. A REQ gets its pass when its review produced no ticket. Progress is saved after every
run, so an interrupted or paused check keeps what it finished.
"""

from __future__ import annotations

import json
import re
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from leitwerk import phasechecks as pc
from leitwerk.checkflow import (
    QUALITY_LABEL,
    CheckError,
    CheckPauseError,
    CheckResult,
    RoleRunner,
    check_worktree,
    file_issues,
    git,
    open_check_pr,
    pr_number,
    publish,
)
from leitwerk.config import load_roles_config
from leitwerk.debt import collect_shortcuts, format_ledger
from leitwerk.fitness import run_fitness_checks
from leitwerk.github import _run_gh, format_finding
from leitwerk.implementation import run_implementation_checks
from leitwerk.models import RequirementsFile
from leitwerk.status import _followup_parent, collect_project_snapshot
from leitwerk.testfirst import COMPONENT_DIR, REQ_ID_RE, closing_issue

ACCEPTED_LABEL = "accepted"
DEFERRED_LABEL = "deferred"
MERGED_LIMIT = "100"
_DEVELOP_REVIEW = re.compile(r"\bphase develop\b")
TITLE_LIMIT = 90
BOUNDARY_TEXT = (
    "Scope: boundary cases (empty, minimal and maximal input), invalid input with its exact "
    "error and exit code, and byte-identical output on a repeat run. Tag every test with the "
    "exact REQ ID."
)


@dataclass(frozen=True)
class Change:
    number: str
    title: str
    files: tuple[str, ...] = ()


@dataclass
class QualityScope:
    """What a quality check has to cover, read without any agent."""

    reqs: list[str] = field(default_factory=list)  # built REQs without a valid pass
    tickets: dict[str, list[str]] = field(default_factory=dict)  # REQ -> slice numbers
    changes: list[Change] = field(default_factory=list)  # merged develop changes without REQ

    @property
    def clean(self) -> bool:
        return not (self.reqs or self.changes)


def _titles(root: Path) -> dict[str, str]:
    data = yaml.safe_load((root / "specs/requirements.yaml").read_text(encoding="utf-8")) or {}
    return {r.id: r.title for r in RequirementsFile.model_validate(data).requirements}


def _gh_json(root: Path, args: list[str]) -> Any:
    res = _run_gh(args, cwd=root)
    if not res.ok:
        raise CheckError(f"`gh {' '.join(args[:2])}` failed: {res.stderr.strip()}")
    return json.loads(res.stdout or "[]")


def _review_description(root: Path, sha: str) -> str:
    rows = _gh_json(root, ["api", f"repos/{{owner}}/{{repo}}/commits/{sha}/statuses"])
    for row in rows:
        if row.get("context") == "leitwerk/review":
            return str(row.get("description", ""))
    return ""


def unnamed_changes(root: Path, recorded: set[str]) -> list[Change]:
    """Merged pull requests reviewed in `develop` that name no REQ (the heuristic above)."""
    rows = _gh_json(
        root,
        [
            *("pr", "list", "--state", "merged", "--limit", MERGED_LIMIT),
            *("--json", "number,title,body,headRefName,headRefOid"),
        ],
    )
    found: list[Change] = []
    for row in sorted(rows, key=lambda r: int(r["number"])):
        number = str(row["number"])
        if f"PR-{number}" in recorded or str(row.get("headRefName", "")).startswith("phase/"):
            continue
        if not _DEVELOP_REVIEW.search(_review_description(root, str(row["headRefOid"]))):
            continue
        text = f"{row.get('title', '')}\n{row.get('body', '')}"
        issue = closing_issue(str(row.get("body", "")))
        if issue:
            text += "\n" + str(_gh_json(root, ["issue", "view", issue, "--json", "body"])["body"])
        if REQ_ID_RE.search(text):
            continue
        found.append(Change(number, str(row.get("title", ""))))
    return found


def built_requirements(root: Path) -> list[str]:
    """REQs whose slices are all done. Raises RuntimeError without GitHub."""
    snap = collect_project_snapshot(root, include_github=True, strict=True)
    return sorted(req.req_id for req in snap.reqs if req.status == "done")


def quality_scope(root: Path) -> QualityScope:
    """The open part of the quality check. Raises RuntimeError without GitHub."""
    checks = pc.load_phase_checks(root)
    hashes = pc.element_hashes(root)
    snap = collect_project_snapshot(root, include_github=True, strict=True)
    scope = QualityScope()
    for req in snap.reqs:
        if req.status == "done" and not pc.quality_valid(checks, hashes, req.req_id):
            scope.reqs.append(req.req_id)
            scope.tickets[req.req_id] = [t.lstrip("#") for t in req.tickets]
    scope.reqs.sort()
    scope.changes = unnamed_changes(root, set(checks.changes))
    return scope


def _issue_rows(root: Path, label: str) -> list[dict[str, Any]]:
    return list(
        _gh_json(
            root,
            [
                *("issue", "list", "--state", "open", "--label", label, "--limit", "200"),
                *("--json", "number,title,body,labels"),
            ],
        )
    )


def open_quality_by_req(root: Path) -> dict[str, list[str]]:
    """Open `quality` issues per REQ named in their text."""
    found: dict[str, list[str]] = {}
    for row in _issue_rows(root, QUALITY_LABEL):
        for rid in sorted(set(REQ_ID_RE.findall(str(row.get("body", ""))))):
            found.setdefault(rid, []).append(f"#{row['number']}")
    return found


def open_deferred_by_req(root: Path, scope: QualityScope) -> dict[str, list[str]]:
    """Open `deferred` follow-ups of the slices of each REQ. `accepted` ones do not count."""
    by_slice: dict[str, list[str]] = {}
    for row in _issue_rows(root, DEFERRED_LABEL):
        labels = {str(label.get("name", "")) for label in row.get("labels", [])}
        parent = _followup_parent(str(row.get("title", "")), str(row.get("body", "")))
        if parent and ACCEPTED_LABEL not in labels:
            by_slice.setdefault(parent, []).append(f"#{row['number']}")
    found: dict[str, list[str]] = {}
    for rid in scope.reqs:
        refs = [
            ref for slice_no in scope.tickets.get(rid, []) for ref in by_slice.get(slice_no, [])
        ]
        if refs:
            found[rid] = sorted(set(refs))
    return found


def _short(text: str) -> str:
    flat = " ".join(text.split())
    return flat if len(flat) <= TITLE_LIMIT else flat[: TITLE_LIMIT - 3].rstrip() + "..."


def host_evidence(root: Path) -> list[str]:
    """Check and fitness results the sandboxed reviewer cannot produce itself."""
    lines: list[str] = []
    try:
        checks = run_implementation_checks(root)
    except (ValueError, FileNotFoundError, RuntimeError) as exc:
        lines.append(f"- implementation checks could not run: {exc}")
    else:
        if checks.skipped:
            lines.append("- implementation checks: none configured")
        for step in checks.steps:
            verdict = "PASS" if step.returncode == 0 else f"FAIL({step.returncode})"
            lines.append(f"- [{verdict}] {step.stage}: {' '.join(step.argv)}")
    fit = run_fitness_checks(root)
    lines.append(f"- fitness: {'OK' if fit.ok else f'{len(fit.violations)} violation(s)'}")
    lines.extend(f"  {v.format_line()}" for v in fit.violations[:50])
    lines.extend(shortcut_lines(root))
    return lines


def shortcut_lines(root: Path) -> list[str]:
    try:
        return [
            "- shortcut ledger (check every marker):",
            *(f"  {r}" for r in format_ledger(collect_shortcuts(root))),
        ]
    except RuntimeError as exc:
        return [f"- shortcut ledger could not be read: {exc}"]


def _tests_for(root: Path, req_id: str) -> list[str]:
    base = root / COMPONENT_DIR
    if not base.is_dir():
        return []
    return [
        path.relative_to(root).as_posix()
        for path in sorted(base.rglob("*"))
        if path.is_file() and req_id in path.read_text(encoding="utf-8", errors="replace")
    ]


def review_prompt(root: Path, req_id: str, titles: dict[str, str], slices: list[str]) -> str:
    data = yaml.safe_load((root / "specs/requirements.yaml").read_text(encoding="utf-8")) or {}
    req = next(r for r in RequirementsFile.model_validate(data).requirements if r.id == req_id)
    tests = _tests_for(root, req_id)
    return (
        f"Quality check of {req_id}: {titles.get(req_id, '')}\n"
        f"Statement: {req.statement}\nCriterion: {req.criterion}\n"
        f"Built by slice(s): {', '.join('#' + s for s in slices) or 'unknown'}.\n"
        f"Component tests tagged with it: {', '.join(tests) or 'none'}.\n\n"
        "Follow the skill review-quality at full depth (phase maintain rules, no delta review): "
        f"review the code and the tests of {req_id} only. Check boundary cases, safety for any "
        "input, interface stability and every shortcut marker that touches it. "
        "Report every finding with file, line and the REQ ID."
    )


def _changes_prompt(changes: list[Change]) -> str:
    listed = "\n".join(f"- PR #{c.number}: {c.title}" for c in changes)
    return (
        "Quality check of changes that were merged after a review in phase develop and name no "
        f"REQ:\n{listed}\n\nFollow the skill review-quality at full depth (phase maintain "
        "rules): find the code these changes touched (read the git history if you can, else "
        "search by title) and review it. Report every finding with file and line."
    )


def _tickets(findings: list[dict[str, Any]], tag: str, req_id: str = "") -> list[tuple[str, str]]:
    items = []
    for finding in findings:
        text = str(finding.get("actual") or finding.get("expected") or "")
        title = f"[DEFECT] Quality check {tag}: {_short(text)}"
        scope = f"Requirement IDs\n{req_id}\n\n" if req_id else ""
        body = (
            "This is a finding of the quality check. It keeps the project from the phase "
            "`maintain`. A ticket with the label `quality` is reviewed at full depth and keeps "
            f"the quality pass of its REQs.\n\n{scope}{format_finding(finding)}"
        )
        items.append((title, body))
    return items


def _split(payload: dict[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    findings = payload.get("findings", []) or []
    hard = [f for f in findings if f.get("severity") in {"blocker", "major"}]
    return hard, [f for f in findings if f.get("severity") == "minor"]


def _say(text: str) -> None:
    print(text, file=sys.stderr)


def ensure_quality_check(
    root: Path,
    *,
    target: str,
    runner: RoleRunner,
    say: Callable[[str], None] = _say,
) -> CheckResult:
    """Pass at once when every built REQ has its pass, else run the check and open the PR."""
    try:
        scope = quality_scope(root)
    except pc.PhaseChecksError as exc:
        raise CheckError(f"cannot read the contract: {exc}") from None
    if scope.clean:
        return CheckResult(True, ["Quality check: passed (every built REQ has its quality pass)."])
    pending = open_check_pr(root, "quality")
    if pending is not None:
        return CheckResult(
            False,
            [
                f"Quality check: the record is in open PR #{pending[0]} ({pending[1]}).",
                f"Merge PR #{pending[0]} and pull, then run `leitwerk phase {target}` again.",
            ],
            1,
        )
    open_quality = open_quality_by_req(root)
    deferred = open_deferred_by_req(root, scope)
    blocked = {
        rid: [*open_quality.get(rid, []), *deferred.get(rid, [])]
        for rid in scope.reqs
        if rid in open_quality or rid in deferred
    }
    reviewable = [rid for rid in scope.reqs if rid not in blocked]
    if not reviewable and not scope.changes:
        lines = [f"Quality check: {len(scope.reqs)} REQ(s) wait for open items."]
        lines += [f"  {rid}: {', '.join(refs)}" for rid, refs in sorted(blocked.items())]
        lines.append(
            f"Close the quality tickets and `deferred` issues (or label a `deferred` issue "
            f"`accepted`), then run `leitwerk phase {target}` again."
        )
        return CheckResult(False, lines, 1)
    return _run_check(root, scope, reviewable, blocked, target, runner, say)


def _run_check(
    root: Path,
    scope: QualityScope,
    reviewable: list[str],
    blocked: dict[str, list[str]],
    target: str,
    runner: RoleRunner,
    say: Callable[[str], None],
) -> CheckResult:
    with check_worktree(root, "quality") as (wt, branch):
        if pc.element_hashes(wt) != pc.element_hashes(root):
            raise CheckError(
                "the contract of this checkout differs from origin/main: merge your spec "
                "changes (with their proposal), pull, then run the command again"
            )
        configured = load_roles_config(wt).roles
        missing = [r for r in ("reviewer", "component-test-author") if r not in configured]
        if missing:
            raise CheckError(
                f"roles.toml has no {', '.join(missing)} role. Run `leitwerk upgrade`."
            )
        titles = _titles(wt)
        evidence = "\n".join(["Host evidence:", *host_evidence(wt)])
        checks = pc.load_phase_checks(wt)
        hashes = pc.element_hashes(wt)
        passed: list[str] = []
        failed: list[str] = []
        listed: list[str] = []
        items: list[tuple[str, str]] = []
        stop = ""
        pause: CheckPauseError | None = None
        try:
            for index, rid in enumerate(reviewable, 1):
                say(f"[{index}/{len(reviewable)}] {rid}: quality review")
                prompt = review_prompt(wt, rid, titles, scope.tickets.get(rid, []))
                review = runner(wt, "reviewer", "review-quality", f"{prompt}\n\n{evidence}")
                if review.get("status") == "halt":
                    raise CheckError(f"the reviewer halted on {rid}: {review.get('summary', '')}")
                hard, minor = _split(review)
                say(f"[{index}/{len(reviewable)}] {rid}: boundary and error tests")
                tests = runner(
                    wt,
                    "component-test-author",
                    "write-component-tests",
                    f"Quality check. Add component tests for {rid}: {titles.get(rid, '')}\n"
                    f"{BOUNDARY_TEXT}",
                )
                if tests.get("status") == "halt":
                    raise CheckError(f"the test author halted on {rid}: {tests.get('summary', '')}")
                items += _tickets(hard, rid, rid)
                listed += [f"- {rid}: {_short(str(f.get('actual', '')))}" for f in minor]
                (failed if hard else passed).append(rid)
            if scope.changes:
                say(f"{len(scope.changes)} change(s) without REQ: quality review")
                review = runner(
                    wt,
                    "reviewer",
                    "review-quality",
                    f"{_changes_prompt(scope.changes)}\n\n{evidence}",
                )
                if review.get("status") == "halt":
                    raise CheckError(f"the reviewer halted: {review.get('summary', '')}")
                hard, minor = _split(review)
                items += _tickets(hard, "(change without REQ)")
                listed += [f"- change: {_short(str(f.get('actual', '')))}" for f in minor]
                for change in scope.changes:
                    checks.changes[f"PR-{change.number}"] = pc.ChangeEntry(checked=pc.today())
        except CheckPauseError as exc:
            pause, stop = exc, str(exc)
        except CheckError as exc:
            if not (passed or failed):
                raise
            stop = str(exc)
        refs = file_issues(root, QUALITY_LABEL, items)
        for rid in passed:
            pc.grant_pass(checks, hashes, rid)
        pc.save_phase_checks(wt, checks)
        url = ""
        if git(wt, "status", "--porcelain").stdout.strip():
            url = publish(
                root,
                wt,
                branch,
                subject="phase: quality check",
                commit_body="Record of the quality check, written by `leitwerk phase`.",
                pr_body=_pr_body(passed, failed, blocked, refs, listed, scope, stop),
            )
    where = f"record in PR #{pr_number(url)}" if url else "nothing to record"
    lines = [
        f"Quality check: {len(passed)} REQ(s) passed, {len(failed)} with findings, "
        f"{len(blocked)} waiting for open items; {where}."
    ]
    if refs:
        lines.append(f"Fix tickets: {', '.join(refs)} (label `{QUALITY_LABEL}`).")
    lines.extend(f"  {rid}: {', '.join(r)}" for rid, r in sorted(blocked.items()))
    lines.extend(listed)
    if stop:
        lines.append(f"The check stopped early: {stop}")
    merge = f", merge PR #{pr_number(url)}" if url else ""
    lines.append(f"Fix the findings{merge}, then run `leitwerk phase {target}` again.")
    return CheckResult(False, lines, pause.code if pause else 1)


def _pr_body(
    passed: list[str],
    failed: list[str],
    blocked: dict[str, list[str]],
    refs: list[str],
    listed: list[str],
    scope: QualityScope,
    stop: str,
) -> str:
    changes = ", ".join("#" + c.number for c in scope.changes) or "none"
    lines = [
        "Quality check record. `.leitwerk/phase-checks.yaml` is written by Leitwerk.",
        "",
        f"Quality pass for {len(passed)} REQ(s): {', '.join(passed) or 'none'}.",
        f"REQs with findings: {', '.join(failed) or 'none'}.",
        f"REQs that wait for open `quality` tickets or `deferred` issues: "
        f"{', '.join(sorted(blocked)) or 'none'}.",
        f"Changes without REQ covered: {changes}.",
        f"Fix tickets: {', '.join(refs) or 'none'}.",
    ]
    if listed:
        lines.extend(["", "Minor findings (not blocking):", *listed])
    if stop:
        lines.extend(["", f"The check stopped early: {stop}"])
    return "\n".join(lines)
