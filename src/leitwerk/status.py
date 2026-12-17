from __future__ import annotations

import json
import re
import subprocess
import tomllib
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

from leitwerk import modelspec, validate
from leitwerk.config import (
    factory_state_dir,
    load_budgets_config,
    load_implementation_profile,
    load_role_cards,
    load_roles_config,
    project_name,
)
from leitwerk.debt import Shortcut, collect_shortcuts
from leitwerk.discoverystats import DiscoveryStats, format_lines, local_stats, with_proposals
from leitwerk.gates import has_open_questions
from leitwerk.github import DataError, GithubData, fetch_github, list_threads
from leitwerk.journal import read_all_entries
from leitwerk.metrics import (
    TicketRunMetric,
    aggregate_cache_hit_rate,
    format_cache_hit,
    format_cost,
    format_kpi_dashboard,
    format_tokens,
)
from leitwerk.metricsrc import MetricsLoad, load_repo_metrics
from leitwerk.modelprofile import active_profile_name
from leitwerk.models import (
    BaselineLock,
    HlrFile,
    HoldoutManifest,
    RequirementsFile,
    strip_ticket_prefix,
)
from leitwerk.phase import phase_label
from leitwerk.phasechecks import (
    PhaseChecks,
    PhaseChecksError,
    element_hashes,
    load_phase_checks,
    quality_valid,
)
from leitwerk.workmode import get_work_mode

_REQ_ID_RE = re.compile(r"\bREQ-\d{4}\b")
_TICKET_BRANCH_RE = re.compile(r"^ticket/gh-(\d+)$")


@dataclass(frozen=True)
class PrRef:
    number: str
    state: str  # "merged", "open" or "closed" (closed without merge)
    url: str


@dataclass(frozen=True)
class TicketStatus:
    """A GitHub work item: a Feature Slice, or another issue that relates to requirements."""

    number: str
    title: str
    state: str
    status: str
    url: str
    req_ids: tuple[str, ...] = ()
    pr_number: str | None = None  # the open ticket/gh-N pull request, drives the board state
    pr_url: str | None = None
    kind: str = "slice"  # slice, defect, task or other
    parent: str = ""  # number of the slice this follow-up belongs to
    prs: tuple[PrRef, ...] = ()  # every pull request that names the item
    labels: tuple[str, ...] = ()
    milestone: str = ""  # title, empty when the issue has none
    closed: bool = False  # closed on GitHub, whatever the labels say
    blocked_label: bool = False  # carries status:blocked or gate:halt
    unknown_status_labels: tuple[str, ...] = ()


@dataclass(frozen=True)
class MilestoneInfo:
    number: int
    title: str
    state: str  # open or closed on GitHub
    url: str
    due_on: str = ""
    open_issues: int = 0  # as GitHub counts them, to compare with the recomputed numbers
    closed_issues: int = 0


@dataclass(frozen=True)
class PrInfo:
    number: str
    title: str
    state: str  # merged, open or closed
    url: str
    milestone: str = ""
    issues: tuple[str, ...] = ()  # numbers of the issues it names
    merge_sha: str = ""


@dataclass(frozen=True)
class JournalEntry:
    timestamp: str
    goal: str
    result: str = ""
    next_step: str = ""
    branch: str = ""
    revision: str = ""
    flight_level: str = ""


@dataclass(frozen=True)
class Completeness:
    """What was read from where; the dashboard prints this on every tab."""

    github: bool = False
    issues_expected: int = 0
    issues_open: int = 0
    issues_closed: int = 0
    prs_expected: int = 0
    prs_merged: int = 0
    prs_open: int = 0
    prs_closed: int = 0
    milestones: int = 0
    slices: int = 0
    other: int = 0
    internal: int = 0
    pages: int = 0
    metric_files: tuple[str, ...] = ()
    metric_records: int = 0
    metric_duplicates: int = 0
    metric_undated: int = 0
    metric_skipped_files: int = 0
    metric_newest: str = ""
    metrics_base: str = ""
    journal_entries: int = 0
    unknown_status_labels: int = 0

    @property
    def issues(self) -> int:
        return self.issues_open + self.issues_closed

    @property
    def prs(self) -> int:
        return self.prs_merged + self.prs_open + self.prs_closed


@dataclass(frozen=True)
class ReqStatus:
    req_id: str
    parent_id: str
    title: str
    verification: str
    status: str
    tickets: tuple[str, ...] = ()
    # Quality pass of a built REQ: "pass" or "open"; empty while the REQ is not done.
    quality: str = ""


@dataclass(frozen=True)
class HlrStatus:
    hlr_id: str
    title: str
    status: str
    req_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class RoleInfo:
    """A role card with the adapter and model the active model profile gives it."""

    name: str
    adapter: str = ""  # empty when roles.toml does not configure the role
    model: str = ""
    skills: tuple[str, ...] = ()
    effort: str = ""

    @property
    def spec(self) -> str:
        """Canonical model spec, or empty when no model is assigned."""
        return modelspec.legacy_label(self.adapter, self.model, self.effort) if self.adapter else ""


@dataclass(frozen=True)
class ProjectSnapshot:
    repo_name: str
    generated_at: str
    language: str
    baseline_name: str | None
    spec_open_questions: bool
    component_test_files: int
    holdout_test_count: int
    phase_index: int
    phase_name: str
    next_action: str
    next_command: str
    hlrs: tuple[HlrStatus, ...] = ()
    reqs: tuple[ReqStatus, ...] = ()
    tickets: tuple[TicketStatus, ...] = ()
    work_items: tuple[TicketStatus, ...] = ()  # every non-slice issue except audit/dashboard
    repo_url: str = ""  # https://github.com/<owner>/<repo>, empty when no GitHub remote
    usage_days: int = 30
    metrics: tuple[TicketRunMetric, ...] = field(default_factory=tuple)
    github_connected: bool = False
    runtime_backend: str = "podman"
    flight_level: str = "manual"
    project_phase: str = "not set"
    model_profile: str = ""
    quality_passed: int = 0
    quality_built: int = 0
    flight_max_parallel: int = 1
    project_summary: str = ""
    roles: tuple[RoleInfo, ...] = ()
    shortcuts: tuple[Shortcut, ...] = ()
    internal_items: tuple[TicketStatus, ...] = ()  # audit and dashboard issues
    milestones: tuple[MilestoneInfo, ...] = ()
    pull_requests: tuple[PrInfo, ...] = ()
    journal: tuple[JournalEntry, ...] = ()
    completeness: Completeness = field(default_factory=Completeness)
    repo_root: str = ""  # absolute path, the base of every file link
    auto_merge: bool = False
    work_mode: str = "individual"
    baseline_file: str = ""
    discovery: DiscoveryStats = field(default_factory=DiscoveryStats)


PHASES: tuple[str, ...] = (
    "HLR Authoring",
    "Spec & Baseline Freeze",
    "Feature Slices & Blind Tests",
    "Build Feature Slices",
    "Release Check & Release",
)


STATUS_LABELS = {
    "status:open": "open",
    "status:in-progress": "in-progress",
    "status:in-review": "in-review",
    "status:review": "in-review",  # alias seen in practice
    "status:done": "done",
    "status:blocked": "halted",
}
BLOCKING_LABELS = frozenset({"gate:halt", "status:blocked"})


def unknown_status_labels(labels: set[str]) -> tuple[str, ...]:
    """`status:*` labels the alias table does not know, so a typo is flagged, not ignored."""
    return tuple(
        sorted(lbl for lbl in labels if lbl.startswith("status:") and lbl not in STATUS_LABELS)
    )


def _derive_ticket_status(state: str, labels: set[str], has_open_pr: bool) -> str:
    if state.upper() == "CLOSED" or "status:done" in labels:
        return "done"
    if labels & BLOCKING_LABELS:
        return "halted"
    if "status:in-review" in labels or "status:review" in labels or has_open_pr:
        return "in-review"
    if "status:in-progress" in labels:
        return "in-progress"
    return "open"


def _aggregate_status(statuses: list[str]) -> str:
    if not statuses:
        return "open"
    if all(s == "done" for s in statuses):
        return "done"
    if any(s == "halted" for s in statuses):
        return "halted"
    if any(s in {"in-review", "in-progress", "done"} for s in statuses):
        return "in-review" if any(s == "in-review" for s in statuses) else "in-progress"
    return "open"


def _count_holdout_tests(repo_root: Path) -> int:
    proc = subprocess.run(
        ["git", "-C", str(repo_root), "show", "holdout/main:manifest.yaml"],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0 or not proc.stdout.strip():
        return 0
    try:
        manifest = HoldoutManifest.model_validate(yaml.safe_load(proc.stdout) or {})
        return len(manifest.tests)
    except Exception:
        return 0


_PR_CLOSES_RE = re.compile(r"\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)\s+#(\d+)", re.I)
_PR_BRANCH_RE = re.compile(r"/gh-(\d+)")
_FOLLOWUP_RE = re.compile(r"<!--\s*leitwerk:followups\s+issue=(\d+)\s*-->")
_FOLLOWUP_TITLE_RE = re.compile(r"\bslice\s+#(\d+)\s+follow-?ups?\b", re.I)
_FOLLOWUP_BODY_RE = re.compile(r"\bdeferred\s+from\s+#(\d+)", re.I)
_REMOTE_RE = re.compile(
    r"^(?:git@|ssh://git@|https?://)github\.com[:/]([^/\s]+)/([^/\s]+?)(?:\.git)?/?$"
)


def github_repo_url(repo_root: Path) -> str:
    """Web URL of the origin remote ("" if it is not on github.com)."""
    proc = subprocess.run(
        ["git", "-C", str(repo_root), "remote", "get-url", "origin"],
        capture_output=True,
        text=True,
        check=False,
    )
    match = _REMOTE_RE.match(proc.stdout.strip()) if proc.returncode == 0 else None
    return f"https://github.com/{match.group(1)}/{match.group(2)}" if match else ""


def _pr_state(raw: dict[str, Any]) -> str:
    if raw.get("merged_at"):
        return "merged"
    return "open" if str(raw.get("state", "")).lower() == "open" else "closed"


def _milestone_title(raw: dict[str, Any]) -> str:
    milestone = raw.get("milestone")
    return str(milestone.get("title", "")) if isinstance(milestone, dict) else ""


@dataclass(frozen=True)
class _GithubRead:
    issues: list[dict[str, Any]]
    open_pr: dict[str, tuple[str, str]]
    prs_by_issue: dict[str, list[PrRef]]
    prs: tuple[PrInfo, ...]
    milestones: tuple[MilestoneInfo, ...]
    data: GithubData


def _read_github(repo_root: Path, repo_url: str) -> _GithubRead:
    """All issues, PRs and milestones, in the shape the snapshot builder expects."""
    data = fetch_github(repo_root)
    issues = [
        {
            "number": i["number"],
            "title": i.get("title", ""),
            "state": str(i.get("state", "")).upper(),
            "labels": [
                str(lbl.get("name", "")) for lbl in i.get("labels", []) if isinstance(lbl, dict)
            ],
            "url": i.get("html_url", ""),
            "body": i.get("body") or "",
            "milestone": _milestone_title(i),
        }
        for i in data.issues
    ]
    open_pr: dict[str, tuple[str, str]] = {}
    prs_by_issue: dict[str, list[PrRef]] = {}
    infos: list[PrInfo] = []
    for pr in sorted(data.pulls, key=lambda p: int(p["number"])):
        head = str((pr.get("head") or {}).get("ref", ""))
        url = str(pr.get("html_url", ""))
        ref = PrRef(str(pr["number"]), _pr_state(pr), url)
        named = {m.group(1) for m in _PR_CLOSES_RE.finditer(str(pr.get("body") or ""))}
        branch = _PR_BRANCH_RE.search(head)
        if branch:
            named.add(branch.group(1))
        for number in sorted(named, key=int):
            prs_by_issue.setdefault(number, []).append(ref)
        ticket = _TICKET_BRANCH_RE.match(head)
        if ticket and ref.state == "open":
            open_pr[ticket.group(1)] = (ref.number, ref.url)
        infos.append(
            PrInfo(
                ref.number,
                str(pr.get("title", "")),
                ref.state,
                url,
                _milestone_title(pr),
                tuple(sorted(named, key=int)),
                str(pr.get("merge_commit_sha") or ""),
            )
        )
    milestones = tuple(
        MilestoneInfo(
            int(m["number"]),
            str(m.get("title", "")),
            str(m.get("state", "open")),
            str(m.get("html_url", "")),
            str(m.get("due_on") or ""),
            int(m.get("open_issues", 0)),
            int(m.get("closed_issues", 0)),
        )
        for m in data.milestones
    )
    return _GithubRead(issues, open_pr, prs_by_issue, tuple(infos), milestones, data)


def _item_kind(labels: set[str], title: str) -> str:
    upper = title.upper()
    if "type:slice" in labels:
        return "slice"
    if labels & {"type:defect", "deferred"} or upper.startswith("[DEFECT]"):
        return "defect"
    if (
        "type:clarification" in labels
        or "clarification" in labels
        or upper.startswith("[CLARIFICATION]")
    ):
        return "clarification"
    if "type:test" in labels or upper.startswith(("[TEST]", "[TASK]")):
        return "task"
    return "other"


def _followup_parent(title: str, body: str) -> str:
    """Slice number a follow-up belongs to: leitwerk's marker, the title, or `Deferred from #N`."""
    for pattern, text in (
        (_FOLLOWUP_RE, body),
        (_FOLLOWUP_TITLE_RE, title),
        (_FOLLOWUP_BODY_RE, body),
    ):
        match = pattern.search(text)
        if match:
            return match.group(1)
    return ""


def _is_internal_issue(labels: set[str], title: str) -> bool:
    return "type:audit" in labels or title.upper().startswith("[DASHBOARD]")


def _compute_phase_and_next(
    *,
    hlr_count: int,
    baseline_name: str | None,
    spec_open_questions: bool,
    component_test_files: int,
    holdout_test_count: int,
    tickets: list[TicketStatus],
) -> tuple[int, str, str, str]:
    if hlr_count == 0:
        return (
            1,
            PHASES[0],
            "Draft high-level requirements in specs/hlr.yaml (4 to 6 crisp HLRs for Baseline 1).",
            'agy -i "Help me draft specs/hlr.yaml using /grilling."',
        )
    if baseline_name is None or spec_open_questions:
        return (
            2,
            PHASES[1],
            "Complete specs via specifier grilling, run consistency-check, freeze the baseline.",
            "leitwerk baseline freeze --baseline baseline-1",
        )
    if not tickets or (component_test_files == 0 and holdout_test_count == 0):
        return (
            3,
            PHASES[2],
            "Cut frozen specs into Feature Slice issues and author blind tests.",
            "leitwerk run ticket-slicer --skill slice-tickets "
            '--prompt "Slice frozen specs/ into Feature Slice tickets."',
        )

    halted = [t for t in tickets if t.status == "halted"]
    in_review = [t for t in tickets if t.status == "in-review"]
    in_progress = [t for t in tickets if t.status == "in-progress"]
    open_tickets = [t for t in tickets if t.status == "open"]

    if in_review:
        first = in_review[0]
        if first.pr_number:
            return (
                4,
                PHASES[3],
                f"Inspect and merge PR #{first.pr_number} for Issue #{first.number}.",
                f"gh pr view {first.pr_number} --web",
            )
        return (
            4,
            PHASES[3],
            f"Check review status for Issue #{first.number}.",
            f"gh issue view {first.number} --web",
        )
    if halted:
        first = halted[0]
        return (
            4,
            PHASES[3],
            f"Resolve HALT on Issue #{first.number}, remove gate:halt, and re-run.",
            f"gh issue view {first.number} --web",
        )
    if in_progress:
        first = in_progress[0]
        return (
            4,
            PHASES[3],
            f"Continue or re-run in-progress Issue #{first.number}.",
            f"leitwerk ticket --issue {first.number} --no-auto-merge",
        )
    if open_tickets:
        first = open_tickets[0]
        return (
            4,
            PHASES[3],
            f"Build next Feature Slice: Issue #{first.number} "
            f"({strip_ticket_prefix(first.title)}).",
            f"leitwerk ticket --issue {first.number} --no-auto-merge",
        )

    return (
        5,
        PHASES[4],
        f"All slices for {baseline_name} are done. Run the release check and the human Release.",
        f"gh workflow run release.yml -f milestone={baseline_name} -f release_tag=v0.1.0",
    )


def collect_roles(repo_root: Path) -> tuple[RoleInfo, ...]:
    """Role cards of the project; adapter and model come from the active model profile."""
    try:
        cards = load_role_cards(repo_root)
    except (OSError, ValueError):
        return ()
    try:
        configured = load_roles_config(repo_root).roles
    except (OSError, ValueError, tomllib.TOMLDecodeError):
        configured = {}
    return tuple(
        RoleInfo(
            name,
            configured[name].adapter if name in configured else "",
            configured[name].model if name in configured else "",
            tuple(card.skills),
            configured[name].effort if name in configured else "",
        )
        for name, card in sorted(cards.items())
    )


def _shortcuts(repo_root: Path) -> tuple[Shortcut, ...]:
    try:
        return tuple(collect_shortcuts(repo_root))
    except (RuntimeError, OSError):
        return ()  # not a git repository: the ledger is simply empty


def collect_project_snapshot(
    repo_root: Path,
    *,
    include_github: bool = True,
    metrics_dir: Path | None = None,
    strict: bool = False,
) -> ProjectSnapshot:
    """Read the whole project state; `strict` turns any unreadable source into a DataError."""
    specs_dir = repo_root / "specs"
    hlr_file = HlrFile.model_validate(
        yaml.safe_load((specs_dir / "hlr.yaml").read_text(encoding="utf-8")) or {}
    )
    req_file = RequirementsFile.model_validate(
        yaml.safe_load((specs_dir / "requirements.yaml").read_text(encoding="utf-8")) or {}
    )
    lock_path = specs_dir / "baseline.lock.json"
    baseline_name: str | None = None
    if lock_path.is_file():
        lock = BaselineLock.model_validate(json.loads(lock_path.read_text(encoding="utf-8")))
        baseline_name = lock.baseline

    spec_md = specs_dir / "spec.md"
    spec_open = has_open_questions(spec_md) if spec_md.is_file() else True

    language = "unconfigured"
    if (factory_state_dir(repo_root) / "config/implementation.toml").is_file():
        language = load_implementation_profile(repo_root).implementation.display_languages

    runtime_backend = "podman"
    flight_level = "manual"
    flight_parallel = 1
    project_phase = phase_label(repo_root)
    usage_days = 30
    auto_merge = False
    if (factory_state_dir(repo_root) / "config/budgets.toml").is_file():
        b_cfg = load_budgets_config(repo_root)
        runtime_backend = b_cfg.container.runtime
        flight_level = b_cfg.flight.level
        flight_parallel = b_cfg.flight.max_parallel
        usage_days = b_cfg.usage.days
        auto_merge = b_cfg.flight.auto_merge

    comp_dir = repo_root / "tests/component"
    comp_files = (
        len(
            [
                p
                for p in comp_dir.rglob("*")
                if p.is_file()
                and p.name != "README.md"
                and not any(part in {"__pycache__", ".pytest_cache"} for part in p.parts)
            ]
        )
        if comp_dir.is_dir()
        else 0
    )
    holdout_count = _count_holdout_tests(repo_root)

    gh_connected = False
    repo_url = ""
    tickets: list[TicketStatus] = []
    work_items: list[TicketStatus] = []
    internal_items: list[TicketStatus] = []
    milestones: tuple[MilestoneInfo, ...] = ()
    pull_requests: tuple[PrInfo, ...] = ()
    github: _GithubRead | None = None
    if include_github:
        repo_url = github_repo_url(repo_root)
        try:
            github = _read_github(repo_root, repo_url)
        except DataError:
            if strict:
                raise
        gh_connected = github is not None
    if github is not None:
        milestones, pull_requests = github.milestones, github.prs
        for item in sorted(github.issues, key=lambda x: int(x["number"])):
            num = str(item["number"])
            title = str(item["title"])
            body = str(item.get("body") or "")
            labels = set(item["labels"])
            pr_info = github.open_pr.get(num)
            follows = _followup_parent(title, body)
            internal = _is_internal_issue(labels, title)
            work = TicketStatus(
                number=num,
                title=title,
                state=str(item["state"]),
                status=_derive_ticket_status(str(item["state"]), labels, pr_info is not None),
                url=str(item.get("url", "")),
                # Covers the "Requirement IDs" section and plain mentions in the body alike.
                req_ids=tuple(sorted(set(_REQ_ID_RE.findall(body)))),
                pr_number=pr_info[0] if pr_info else None,
                pr_url=pr_info[1] if pr_info else None,
                kind="internal" if internal else _item_kind(labels, title),
                parent=follows,
                prs=tuple(github.prs_by_issue.get(num, [])),
                labels=tuple(sorted(labels)),
                milestone=str(item.get("milestone", "")),
                closed=str(item["state"]).upper() == "CLOSED",
                blocked_label=bool(labels & BLOCKING_LABELS),
                unknown_status_labels=unknown_status_labels(labels),
            )
            if internal:
                internal_items.append(work)
            else:
                (tickets if work.kind == "slice" else work_items).append(work)

    tickets_by_req: dict[str, list[TicketStatus]] = {}
    for t in tickets:
        for req_id in t.req_ids:
            tickets_by_req.setdefault(req_id, []).append(t)

    try:
        checks = load_phase_checks(repo_root)
        req_hashes = element_hashes(repo_root)
    except PhaseChecksError:
        checks, req_hashes = PhaseChecks(), {}
    req_statuses: list[ReqStatus] = []
    reqs_by_hlr: dict[str, list[ReqStatus]] = {}
    for req in req_file.requirements:
        linked = tickets_by_req.get(req.id, [])
        r_status = _aggregate_status([t.status for t in linked])
        rs = ReqStatus(
            req_id=req.id,
            parent_id=req.parent_id,
            title=req.title,
            verification=req.verification,
            status=r_status,
            tickets=tuple(f"#{t.number}" for t in linked),
            quality=(
                ("pass" if quality_valid(checks, req_hashes, req.id) else "open")
                if r_status == "done"
                else ""
            ),
        )
        req_statuses.append(rs)
        reqs_by_hlr.setdefault(req.parent_id, []).append(rs)

    hlr_statuses: list[HlrStatus] = []
    for hlr in hlr_file.hlr:
        children = reqs_by_hlr.get(hlr.id, [])
        h_status = _aggregate_status([r.status for r in children])
        hlr_statuses.append(
            HlrStatus(
                hlr_id=hlr.id,
                title=hlr.title,
                status=h_status,
                req_ids=tuple(r.req_id for r in children),
            )
        )

    phase_idx, phase_name, next_action, next_cmd = _compute_phase_and_next(
        hlr_count=len(hlr_statuses),
        baseline_name=baseline_name,
        spec_open_questions=spec_open,
        component_test_files=comp_files,
        holdout_test_count=holdout_count,
        tickets=tickets,
    )
    every_issue = [*tickets, *work_items, *internal_items]
    try:
        metric_load = load_repo_metrics(
            repo_root,
            repo_url=repo_url,
            issue_titles={t.number: t.title for t in every_issue},
            metrics_dir=metrics_dir,
        )
    except DataError:
        if strict:
            raise
        metric_load = MetricsLoad()
    metrics = metric_load.records
    try:
        journal = tuple(
            JournalEntry(
                str(e.get("timestamp", "")),
                str(e.get("goal", "")),
                str(e.get("result", "")),
                str(e.get("next", "")),
                str(e.get("branch", "")),
                str(e.get("revision", "")),
                str(e.get("flight_level", "")),
            )
            for e in read_all_entries(repo_root)
        )
    except DataError:
        if strict:
            raise
        journal = ()
    completeness = _completeness(
        github, every_issue, len(tickets), len(internal_items), metric_load, len(journal)
    )

    discovery = _discovery(repo_root, github, strict=strict)

    return ProjectSnapshot(
        repo_name=project_name(repo_root),
        project_summary=_project_summary(repo_root),
        generated_at=datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        language=language,
        baseline_name=baseline_name,
        spec_open_questions=spec_open,
        component_test_files=comp_files,
        holdout_test_count=holdout_count,
        phase_index=phase_idx,
        phase_name=phase_name,
        next_action=next_action,
        next_command=next_cmd,
        hlrs=tuple(hlr_statuses),
        reqs=tuple(req_statuses),
        tickets=tuple(tickets),
        work_items=tuple(work_items),
        repo_url=repo_url,
        usage_days=usage_days,
        metrics=metrics,
        github_connected=gh_connected,
        runtime_backend=runtime_backend,
        flight_level=flight_level,
        project_phase=project_phase,
        model_profile=active_profile_name(factory_state_dir(repo_root)),
        quality_passed=sum(1 for r in req_statuses if r.quality == "pass"),
        quality_built=sum(1 for r in req_statuses if r.status == "done"),
        flight_max_parallel=flight_parallel,
        roles=collect_roles(repo_root),
        shortcuts=_shortcuts(repo_root),
        internal_items=tuple(internal_items),
        milestones=milestones,
        pull_requests=pull_requests,
        journal=journal,
        completeness=completeness,
        repo_root=str(repo_root.resolve()),
        auto_merge=auto_merge,
        work_mode=_work_mode(repo_root),
        baseline_file="specs/baseline.lock.json" if lock_path.is_file() else "",
        discovery=discovery,
    )


def _discovery(repo_root: Path, github: _GithubRead | None, *, strict: bool) -> DiscoveryStats:
    """Local discovery numbers, plus the proposal numbers when GitHub was read."""
    stats = local_stats(repo_root, validate.today())
    if not stats.present or github is None:
        return stats
    issues = {
        int(item["number"]): (frozenset(item["labels"]), str(item["state"]).upper())
        for item in github.issues
        if "proposal" in item["labels"]
    }
    threads = None
    if issues:
        # The comments carry the change packages; one list call reads them all.
        try:
            threads = {t.number: t for t in list_threads(repo_root, "proposal")}
        except (RuntimeError, ValueError) as exc:
            if strict:
                raise DataError("proposals", str(exc)) from None
    return with_proposals(repo_root, stats, issues, threads)


def _work_mode(repo_root: Path) -> str:
    try:
        return get_work_mode(repo_root)
    except ValueError:
        return "invalid"


def _completeness(
    github: _GithubRead | None,
    issues: list[TicketStatus],
    slices: int,
    internal: int,
    metric_load: MetricsLoad,
    journal_entries: int,
) -> Completeness:
    prs = github.prs if github else ()
    return Completeness(
        github=github is not None,
        issues_expected=github.data.expected_issues if github else 0,
        issues_open=sum(1 for i in issues if not i.closed),
        issues_closed=sum(1 for i in issues if i.closed),
        prs_expected=github.data.expected_pulls if github else 0,
        prs_merged=sum(1 for p in prs if p.state == "merged"),
        prs_open=sum(1 for p in prs if p.state == "open"),
        prs_closed=sum(1 for p in prs if p.state == "closed"),
        milestones=len(github.milestones) if github else 0,
        slices=slices,
        other=len(issues) - slices - internal,
        internal=internal,
        pages=(
            github.data.issue_pages + github.data.pull_pages + github.data.milestone_pages
            if github
            else 0
        ),
        metric_files=tuple(str(p) for p in metric_load.files),
        metric_records=len(metric_load.records),
        metric_duplicates=metric_load.duplicates,
        metric_undated=metric_load.undated,
        metric_skipped_files=len(metric_load.skipped_files),
        metric_newest=metric_load.newest,
        metrics_base=str(metric_load.base or ""),
        journal_entries=journal_entries,
        unknown_status_labels=sum(1 for i in issues if i.unknown_status_labels),
    )


def _progress_bar(done: int, total: int, width: int = 12) -> str:
    if total <= 0:
        return "[" + "-" * width + "] 0% (0/0)"
    filled = round((done / total) * width)
    pct = round((done / total) * 100)
    return "[" + "#" * filled + "-" * (width - filled) + f"] {pct}% ({done}/{total})"


def format_status_text(snap: ProjectSnapshot) -> str:
    """Render concise plain-text terminal compass (no emoji)."""
    done_slices = sum(1 for t in snap.tickets if t.status == "done")
    total_slices = len(snap.tickets)
    done_reqs = sum(1 for r in snap.reqs if r.status == "done")

    lines = [
        f"FACTORY STATUS: {snap.repo_name} ({snap.language})",
        f"Progress {snap.phase_index}/5: {snap.phase_name}",
        f"Baseline: {snap.baseline_name or 'unfrozen'} | "
        f"Feature Slices: {_progress_bar(done_slices, total_slices)} | "
        f"REQs: {done_reqs}/{len(snap.reqs)} done"
        + (
            f" (quality pass {snap.quality_passed}/{snap.quality_built})"
            if snap.quality_built
            else ""
        ),
        f"Blind tests: {snap.component_test_files} component file(s), "
        f"{snap.holdout_test_count} holdout test(s) | "
        f"Runtime: {snap.runtime_backend} | "
        f"Flight level: {snap.flight_level} (parallel={snap.flight_max_parallel}) | "
        f"Project phase: {snap.project_phase} (this checkout)"
        + (f" | Model profile: {snap.model_profile}" if snap.model_profile else ""),
    ]

    if snap.hlrs:
        lines.append("")
        lines.append("Requirements:")
        for h in snap.hlrs:
            lines.append(f"  [{h.status.upper():<11}] {h.hlr_id} {h.title}")
            for r in snap.reqs:
                if r.parent_id == h.hlr_id:
                    t_hint = f" ({', '.join(r.tickets)})" if r.tickets else ""
                    mark = {"pass": " ✓", "open": " ○"}.get(r.quality, "")
                    lines.append(f"      - [{r.status + mark:<11}] {r.req_id}: {r.title}{t_hint}")

    if snap.tickets:
        lines.append("")
        lines.append("Feature Slice Tickets:")
        for t in snap.tickets:
            pr_hint = f" -> PR #{t.pr_number}" if t.pr_number else ""
            lines.append(
                f"  [{t.status.upper():<11}] #{t.number} {strip_ticket_prefix(t.title)}{pr_hint}"
            )

    if snap.metrics:
        total_runs = len(snap.metrics)
        fpy = round((sum(1 for m in snap.metrics if m.first_pass) / total_runs) * 100)
        tot_in = sum(m.input_tokens for m in snap.metrics)
        tot_out = sum(m.output_tokens for m in snap.metrics)
        tot_cached = sum(m.cached_input_tokens for m in snap.metrics)
        hit = format_cache_hit(aggregate_cache_hit_rate(snap.metrics))
        tot_cost = sum(m.cost_usd for m in snap.metrics)
        lines.append("")
        lines.append(
            f"KPIs: {total_runs} run(s) | First-Pass Yield: {fpy}% | "
            f"Tokens: {format_tokens(tot_in)} in / {format_tokens(tot_out)} out | "
            f"Cached: {format_tokens(tot_cached)} (hit {hit}) | "
            f"Cost: {format_cost(tot_cost)}"
        )

    discovery_lines = format_lines(snap.discovery)
    if discovery_lines:
        lines.extend(["", *discovery_lines])

    lines.extend(
        [
            "",
            f"NEXT ACTION: {snap.next_action}",
            f"RUN:         {snap.next_command}",
        ]
    )
    return "\n".join(lines)


def _mermaid_safe(text: str, limit: int = 32) -> str:
    cleaned = " ".join(text.replace('"', "'").replace("[", "(").replace("]", ")").split())
    return cleaned if len(cleaned) <= limit else cleaned[: limit - 3].rstrip() + "..."


def _mermaid_class(status: str) -> str:
    return {
        "done": "done",
        "in-review": "review",
        "in-progress": "progress",
        "halted": "halted",
    }.get(status, "open")


def build_traceability_mermaid(snap: ProjectSnapshot) -> str:
    if not snap.hlrs and not snap.tickets:
        return (
            "```mermaid\n"
            "flowchart LR\n"
            '  EMPTY["No HLRs or Feature Slices yet. Draft specs/hlr.yaml to begin."]\n'
            "```\n"
        )

    lines = [
        "```mermaid",
        "flowchart LR",
        "  classDef done fill:#DCFCE7,stroke:#059669,color:#065F46,stroke-width:2px;",
        "  classDef review fill:#FEF3C7,stroke:#D97706,color:#92400E,stroke-width:2px;",
        "  classDef progress fill:#DBEAFE,stroke:#1D4ED8,color:#1E40AF,stroke-width:2px;",
        "  classDef halted fill:#FEE2E2,stroke:#DC2626,color:#991B1B,stroke-width:2px;",
        "  classDef open fill:#F3F4F6,stroke:#6B7280,color:#374151,stroke-width:1.5px;",
    ]
    for h in snap.hlrs:
        hid = h.hlr_id.replace("-", "_")
        h_lbl = f"{h.hlr_id}: {_mermaid_safe(h.title)}"
        lines.append(f'  {hid}["{h_lbl}"]:::{_mermaid_class(h.status)}')
    for r in snap.reqs:
        rid = r.req_id.replace("-", "_")
        pid = r.parent_id.replace("-", "_")
        r_lbl = f"{r.req_id}: {_mermaid_safe(r.title)}"
        lines.append(f'  {rid}["{r_lbl}"]:::{_mermaid_class(r.status)}')
        lines.append(f"  {pid} --> {rid}")
    for t in snap.tickets:
        tid = f"GH_{t.number}"
        pr_suffix = f" / PR #{t.pr_number}" if t.pr_number else ""
        short_title = _mermaid_safe(strip_ticket_prefix(t.title))
        label = f"Issue #{t.number}{pr_suffix}: {short_title}"
        lines.append(f'  {tid}["{label}"]:::{_mermaid_class(t.status)}')
        for req_id in t.req_ids:
            lines.append(f"  {req_id.replace('-', '_')} --> {tid}")
    lines.append("```")
    return "\n".join(lines) + "\n"


def _project_summary(repo_root: Path) -> str:
    """First plain prose line of specs/spec.md or README.md, for readers new to the project."""
    for name in ("specs/spec.md", "README.md"):
        try:
            lines = (repo_root / name).read_text(encoding="utf-8").splitlines()
        except OSError:
            continue
        for line in lines:
            text = line.strip()
            if len(text) > 30 and text[0].isalnum():
                return text[:240]
    return ""


def format_status_markdown(snap: ProjectSnapshot) -> str:
    """Render the pinned GitHub status issue (progress, Mermaid graph, tickets, KPIs)."""
    done_slices = sum(1 for t in snap.tickets if t.status == "done")
    total_slices = len(snap.tickets)
    done_reqs = sum(1 for r in snap.reqs if r.status == "done")

    stepper = " -> ".join(
        f"**[{idx}. {name}]**"
        if idx == snap.phase_index
        else (f"~~{idx}. {name}~~" if idx < snap.phase_index else f"{idx}. {name}")
        for idx, name in enumerate(PHASES, start=1)
    )

    ticket_rows = (
        "\n".join(
            f"| [#{t.number}]({t.url}) | {strip_ticket_prefix(t.title)} | `{t.status}` "
            f"| {', '.join(f'`{r}`' for r in t.req_ids) or '-'} "
            f"| {f'[PR #{t.pr_number}]({t.pr_url})' if t.pr_url else '-'} |"
            for t in snap.tickets
        )
        or "| - | No Feature Slice issues yet | - | - | - |"
    )

    kpi_section = format_kpi_dashboard(snap.repo_name, list(snap.metrics))
    kpi_body = kpi_section.split("\n\n", 2)[-1] if "\n\n" in kpi_section else kpi_section

    return (
        f"# Project Status: {snap.repo_name}\n\n"
        "This issue is an automatically updated status board. Do not edit it by hand: the next "
        "Leitwerk run overwrites it. "
        f"{snap.repo_name} is built with Leitwerk, which cuts specifications into small tickets "
        "and has AI agents plan, implement and review them."
        f"{' About the project: ' + snap.project_summary if snap.project_summary else ''}\n\n"
        f"> [!IMPORTANT]\n"
        f"> **Next Action:** {snap.next_action}\n"
        f"> ```bash\n"
        f"> {snap.next_command}\n"
        f"> ```\n\n"
        f"**Progress {snap.phase_index}/5:** {stepper}\n\n"
        f"**Project phase:** `{snap.project_phase}`\n\n"
        "| Baseline | Feature Slice Progress | Requirements Done | Blind Tests | Updated |\n"
        "| --- | --- | ---: | --- | --- |\n"
        f"| `{snap.baseline_name or 'unfrozen'}` | `{_progress_bar(done_slices, total_slices)}` "
        f"| {done_reqs} / {len(snap.reqs)} "
        f"| {snap.component_test_files} component, {snap.holdout_test_count} holdout "
        f"| `{snap.generated_at}` |\n\n"
        "## Traceability Map (HLR -> REQ -> Feature Slice / PR)\n\n"
        "Legend: Green = Done, Amber = In Review, Blue = In Progress, "
        "Red = Halted, Gray = Open.\n\n"
        f"{build_traceability_mermaid(snap)}\n"
        "## Feature Slices and Pull Requests\n\n"
        "| Issue | Feature Slice | Status | Requirements | Pull Request |\n"
        "| --- | --- | --- | --- | --- |\n"
        f"{ticket_rows}\n\n"
        "## Factory KPIs\n\n"
        f"{kpi_body}"
        + (
            "\n\n## Discovery\n\n" + "\n".join(f"- {line}" for line in format_lines(snap.discovery))
            if snap.discovery.present
            else ""
        )
    )
