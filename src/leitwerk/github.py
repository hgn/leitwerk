from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from leitwerk import modelspec
from leitwerk.config import factory_state_dir, load_role_cards
from leitwerk.gitcommit import git_commit, off_hours_enabled
from leitwerk.metrics import format_cost, format_duration, format_tokens, utc_stamp
from leitwerk.models import FEATURE_SLICE_PREFIX, strip_ticket_prefix
from leitwerk.phase import format_blocker
from leitwerk.validate import is_path_allowed_for_role

# Anonymous commenters must not be able to forge a decision or a marker.
TRUSTED_ASSOCIATIONS = frozenset({"OWNER", "MEMBER", "COLLABORATOR"})

STATUS_ISSUE_TITLE = "[DASHBOARD] Project Status"
_LEGACY_DASHBOARD_TITLES: frozenset[str] = frozenset(
    {STATUS_ISSUE_TITLE, "[DASHBOARD] Factory Mission Control", "[DASHBOARD] Factory KPIs"}
)

FACTORY_LABELS: tuple[tuple[str, str, str], ...] = (
    ("status:open", "0e8a16", "Ticket ready for implementation"),
    ("status:in-progress", "fbca04", "Ticket currently in progress"),
    ("status:in-review", "1d76db", "PR in independent second-model review"),
    ("status:done", "5319e7", "Ticket verified and merged"),
    ("status:blocked", "d93f0b", "Ticket blocked by clarification or dependency"),
    ("type:slice", "0052cc", "Feature Slice (vertical slice)"),
    ("type:defect", "b60205", "Defect found after integration or release"),
    ("type:clarification", "e99695", "Contradiction or question for human operator"),
    ("type:audit", "bfdadc", "Finding from periodic multi-role audit"),
    ("gate:halt", "b60205", "Loop halted; human decision required"),
    ("gate:human-decision", "d4c5f9", "Waiting on a human gate decision"),
    ("gate:decision", "d4c5f9", "Review round limit reached; operator decides how to proceed"),
    ("deferred", "ededed", "Non-blocking review finding, part of the hardening backlog"),
    ("concept-check", "0e8a16", "Blocking finding of the concept check"),
    ("quality", "0e8a16", "Fix ticket from the quality check, reviewed at maintain depth"),
    ("accepted", "c5def5", "Human accepted it: a deferred finding's risk or a proposal"),
    ("run:agent", "c2e0c6", "Trigger isolated agent container run"),
    ("role:implementer", "c5def5", "PR opened by implementer role"),
    ("severity:escape", "d93f0b", "Escaped defect; escape analysis required"),
    ("ratchet:human-override", "f9d0c4", "Approved human ratchet baseline override"),
    ("security", "d93f0b", "Security advisory finding from the nightly scan"),
    ("proposal", "1d76db", "Proposal: the one entry for every change"),
    ("baseline-next", "0e8a16", "Accepted proposal that waits for the next baseline freeze"),
    ("parked", "ededed", "Proposal parked on an open question"),
    ("rejected", "cccccc", "Proposal rejected with a reason"),
    ("retro", "fef2c0", "Proposal that records a change which was already made"),
)


@dataclass(frozen=True)
class GhResult:
    ok: bool
    stdout: str
    stderr: str


def _run_gh(args: list[str], cwd: Path, *, input_text: str | None = None) -> GhResult:
    proc = subprocess.run(
        ["gh", *args],
        cwd=str(cwd),
        input=input_text,
        capture_output=True,
        text=True,
        check=False,
    )
    return GhResult(ok=proc.returncode == 0, stdout=proc.stdout, stderr=proc.stderr)


def get_authenticated_login(repo_root: Path) -> str:
    """Return the active GitHub CLI user's login, failing closed when unavailable."""
    res = _run_gh(["api", "user"], cwd=repo_root)
    if not res.ok:
        detail = res.stderr.strip() or "GitHub CLI authentication is unavailable."
        raise RuntimeError(f"Cannot determine the authenticated GitHub user: {detail}")
    try:
        login = str(json.loads(res.stdout).get("login", "")).strip()
    except (json.JSONDecodeError, AttributeError) as exc:
        raise RuntimeError(
            "Cannot determine the authenticated GitHub user: invalid response."
        ) from exc
    if not login:
        raise RuntimeError("Cannot determine the authenticated GitHub user: login is missing.")
    return login


def fetch_issue_ownership(repo_root: Path, issue_number: str) -> dict[str, Any]:
    """Return assignee logins and author login for one issue."""
    res = _run_gh(
        ["issue", "view", str(issue_number), "--json", "number,body,assignees,author,milestone"],
        cwd=repo_root,
    )
    if not res.ok:
        detail = res.stderr.strip() or "GitHub CLI could not read the issue."
        raise RuntimeError(f"Cannot read ownership for issue #{issue_number}: {detail}")
    try:
        data = json.loads(res.stdout)
        if not isinstance(data, dict) or str(data.get("number")) != str(issue_number):
            raise ValueError("Unexpected issue")
    except ValueError as exc:
        raise RuntimeError(
            f"Cannot read ownership for issue #{issue_number}: invalid response."
        ) from exc
    return data


def init_github_labels(repo_root: Path) -> list[str]:
    errors: list[str] = []
    for name, color, desc in FACTORY_LABELS:
        res = _run_gh(
            ["label", "create", name, "--color", color, "--description", desc, "--force"],
            cwd=repo_root,
        )
        if not res.ok:
            errors.append(f"Label '{name}': {res.stderr.strip()}")
    return errors


def ensure_label(repo_root: Path, name: str) -> None:
    """Create a factory label when it is missing (idempotent). Raises RuntimeError on failure."""
    for label, color, desc in FACTORY_LABELS:
        if label == name:
            res = _run_gh(
                ["label", "create", name, "--color", color, "--description", desc, "--force"],
                cwd=repo_root,
            )
            if not res.ok:
                raise RuntimeError(f"cannot create label '{name}': {res.stderr.strip()}")
            return
    raise ValueError(f"unknown factory label '{name}'.")


@dataclass(frozen=True)
class IssueThread:
    """An issue with its comment bodies, oldest first."""

    number: int
    title: str
    body: str
    labels: tuple[str, ...]
    state: str
    comments: tuple[str, ...]


def _thread(data: dict[str, Any]) -> IssueThread:
    return IssueThread(
        number=int(data["number"]),
        title=str(data["title"]),
        body=str(data.get("body") or ""),
        labels=tuple(str(item["name"]) for item in data.get("labels", [])),
        state=str(data.get("state", "OPEN")).upper(),
        comments=tuple(str(item.get("body", "")) for item in data.get("comments", [])),
    )


_THREAD_FIELDS = "number,title,body,labels,state,comments"


def fetch_thread(repo_root: Path, number: int) -> IssueThread:
    res = _run_gh(["issue", "view", str(number), "--json", _THREAD_FIELDS], cwd=repo_root)
    if not res.ok:
        raise RuntimeError(f"cannot read issue #{number}: {res.stderr.strip()}")
    return _thread(json.loads(res.stdout))


def list_threads(repo_root: Path, label: str) -> list[IssueThread]:
    """Every issue with the label, open and closed, ordered by number."""
    res = _run_gh(
        [
            "issue",
            "list",
            "--label",
            label,
            "--state",
            "all",
            "--limit",
            "500",
            "--json",
            _THREAD_FIELDS,
        ],
        cwd=repo_root,
    )
    if not res.ok:
        raise RuntimeError(f"cannot list issues with label '{label}': {res.stderr.strip()}")
    return sorted((_thread(item) for item in json.loads(res.stdout)), key=lambda t: t.number)


def create_issue(repo_root: Path, title: str, body: str, labels: list[str]) -> int:
    """Create an issue and return its number."""
    args = ["issue", "create", "--title", title, "--body", body]
    for label in labels:
        args.extend(["--label", label])
    res = _run_gh(args, cwd=repo_root)
    if not res.ok:
        raise RuntimeError(f"cannot create issue: {res.stderr.strip()}")
    match = re.search(r"/issues/(\d+)\s*$", res.stdout.strip())
    if match is None:
        raise RuntimeError(f"cannot read the issue number from: {res.stdout.strip()!r}")
    return int(match.group(1))


def label_setter(repo_root: Path, number: int, label: str) -> str | None:
    """Login that applied the label most recently, None when it is not on the issue now."""
    res = _run_gh(
        [
            "api",
            f"repos/{{owner}}/{{repo}}/issues/{number}/events",
            "--paginate",
            "--jq",
            '.[] | select(.event == "labeled" or .event == "unlabeled")'
            " | {event, label: .label.name, actor: .actor.login}",
        ],
        cwd=repo_root,
    )
    if not res.ok:
        raise RuntimeError(f"cannot read the label events of issue #{number}: {res.stderr.strip()}")
    setter: str | None = None
    for line in res.stdout.splitlines():
        if not line.strip():
            continue
        event = json.loads(line)
        if event.get("label") != label:
            continue
        setter = str(event.get("actor") or "") if event.get("event") == "labeled" else None
    return setter or None


def can_write(repo_root: Path, login: str) -> bool:
    """True for the owner, members and collaborators with write access or more."""
    res = _run_gh(
        [
            "api",
            f"repos/{{owner}}/{{repo}}/collaborators/{login}/permission",
            "--jq",
            ".permission",
        ],
        cwd=repo_root,
    )
    return res.ok and res.stdout.strip() in {"admin", "maintain", "write"}


def fetch_pr_body(repo_root: Path, pr: str) -> str:
    res = _run_gh(["pr", "view", pr, "--json", "body", "--jq", ".body"], cwd=repo_root)
    if not res.ok:
        raise RuntimeError(f"cannot read the body of PR {pr}: {res.stderr.strip()}")
    return res.stdout


def repo_url(repo_root: Path) -> str | None:
    """Web URL of the repository, or None when gh cannot tell."""
    res = _run_gh(["repo", "view", "--json", "url", "--jq", ".url"], cwd=repo_root)
    url = res.stdout.strip() if res.ok else ""
    return url or None


def comment_issue(repo_root: Path, number: int, body: str) -> None:
    res = _run_gh(["issue", "comment", str(number), "--body", body], cwd=repo_root)
    if not res.ok:
        raise RuntimeError(f"cannot comment on issue #{number}: {res.stderr.strip()}")


def edit_issue_labels(
    repo_root: Path, number: int, *, add: tuple[str, ...] = (), remove: tuple[str, ...] = ()
) -> None:
    if not add and not remove:
        return
    args = ["issue", "edit", str(number)]
    for label in add:
        args.extend(["--add-label", label])
    for label in remove:
        args.extend(["--remove-label", label])
    res = _run_gh(args, cwd=repo_root)
    if not res.ok:
        raise RuntimeError(f"cannot edit labels of issue #{number}: {res.stderr.strip()}")


def close_issue(repo_root: Path, number: int) -> None:
    res = _run_gh(["issue", "close", str(number)], cwd=repo_root)
    if not res.ok:
        raise RuntimeError(f"cannot close issue #{number}: {res.stderr.strip()}")


def list_deferred_issues(repo_root: Path) -> list[tuple[str, str]]:
    """Open issues labeled `deferred` as (number, title) pairs."""
    res = _run_gh(
        [
            "issue",
            "list",
            "--state",
            "open",
            "--label",
            "deferred",
            "--json",
            "number,title",
            "--limit",
            "100",
        ],
        cwd=repo_root,
    )
    if not res.ok:
        raise RuntimeError(f"gh issue list failed: {res.stderr.strip()}")
    rows = json.loads(res.stdout or "[]")
    return [(str(r["number"]), str(r["title"])) for r in rows if isinstance(r, dict)]


GATE_MARKER_RE = re.compile(r"<!-- leitwerk:gate-decision issue=(\d+) blockers=(\[.*?\]) -->")


def gate_marker(issue_number: str, blockers: list[dict[str, object]]) -> str:
    """Machine-readable line for `leitwerk decide`. `<` and `>` are escaped (no early `-->`)."""
    slim = [
        {
            "id": str(b.get("id", "?")),
            "location": str(b.get("location", "")),
            "actual": str(b.get("actual") or b.get("expected") or ""),
        }
        for b in blockers
    ]
    text = json.dumps(slim, ensure_ascii=True).replace("<", "\\u003c").replace(">", "\\u003e")
    return f"<!-- leitwerk:gate-decision issue={issue_number} blockers={text} -->"


def mark_gate_decision(
    repo_root: Path,
    issue_number: str,
    pr_url: str,
    blockers: list[dict[str, object]],
    *,
    round_limit: int,
    phase: str,
) -> None:
    """Park a ticket whose review rounds ran out: label issue and PR, comment, keep PR open.

    `blockers` are review findings (dicts with id, location, actual).
    """
    try:
        ensure_label(repo_root, "gate:decision")
    except RuntimeError as exc:
        print(f"WARNING: {exc}", file=sys.stderr)
    _run_gh(["issue", "edit", str(issue_number), "--add-label", "gate:decision"], cwd=repo_root)
    if pr_url:
        _run_gh(["pr", "edit", pr_url, "--add-label", "gate:decision"], cwd=repo_root)
    listed = "\n".join(f"- {format_blocker(b)}" for b in blockers) or "- (none listed)"
    comment = (
        f"The review of #{issue_number} stopped after {round_limit} rounds and blockers remain. "
        f"The operator must now run `leitwerk decide --issue {issue_number} defer` or "
        f"`leitwerk decide --issue {issue_number} fix`.\n\n"
        f"{gate_marker(issue_number, blockers)}\n"
        f"Review round limit reached ({round_limit} rounds, phase `{phase}`) for "
        f"#{issue_number}. These blockers remain:\n\n{listed}\n\n"
        "Operator options:\n"
        f"1. `leitwerk decide --issue {issue_number} defer`: merge with follow-up. Use this only "
        "if no remaining blocker concerns a missing acceptance criterion. The blockers go into a "
        "`deferred` issue and the reviewer runs once more.\n"
        f"2. `leitwerk decide --issue {issue_number} fix`: one targeted fix of the listed "
        "blockers, then one more review."
    )
    if pr_url:
        post_comment = _run_gh(["pr", "comment", pr_url, "--body", comment], cwd=repo_root)
        if post_comment.ok:
            return
    _run_gh(["issue", "comment", str(issue_number), "--body", comment], cwd=repo_root)


def export_feature_snapshot(repo_root: Path, milestone: str, out_file: Path) -> int:
    res = _run_gh(
        [
            "issue",
            "list",
            "--state",
            "all",
            "--milestone",
            milestone,
            "--limit",
            "500",
            "--json",
            "number,title,state,labels,url,updatedAt",
        ],
        cwd=repo_root,
    )
    if not res.ok:
        msg = f"gh issue list failed: {res.stderr.strip()}"
        raise RuntimeError(msg)

    raw_items: list[dict[str, Any]] = json.loads(res.stdout or "[]")
    snapshot = [
        {
            "id": f"GH-{item['number']}",
            "title": item["title"],
            "state": item["state"],
            "labels": [lbl["name"] for lbl in item.get("labels", [])],
            "passes": item["state"] == "CLOSED",
            "url": item["url"],
        }
        for item in raw_items
    ]
    out_file.parent.mkdir(parents=True, exist_ok=True)
    out_file.write_text(json.dumps(snapshot, indent=2) + "\n", encoding="utf-8")
    return len(snapshot)


def validate_slices_dag(slices: list[dict[str, Any]]) -> list[str]:
    """Return error list if slices contain unknown dependencies or cycles."""
    slugs = {str(s["slug"]) for s in slices}
    errors: list[str] = []
    graph: dict[str, list[str]] = {}
    for item in slices:
        slug = str(item["slug"])
        deps = [str(d) for d in item.get("depends_on", [])]
        for dep in deps:
            if dep not in slugs:
                errors.append(f"Slice '{slug}' depends on unknown slice '{dep}'.")
        graph[slug] = [d for d in deps if d in slugs]

    visiting: set[str] = set()
    visited: set[str] = set()

    def dfs(node: str) -> bool:
        if node in visiting:
            return True
        if node in visited:
            return False
        visiting.add(node)
        for dep in graph.get(node, []):
            if dfs(dep):
                return True
        visiting.remove(node)
        visited.add(node)
        return False

    for slug in sorted(graph):
        if dfs(slug):
            errors.append(f"Cycle detected in slice dependencies involving '{slug}'.")
            break
    return errors


def format_slice_issue_body(slice_item: dict[str, Any]) -> str:
    """Human sections first, then the machine sections the autopilot parses under Factory data."""
    req_ids = ", ".join(str(r) for r in slice_item.get("req_ids", []))
    slug = str(slice_item.get("slug", "")).strip()
    deps = ", ".join(str(d) for d in slice_item.get("depends_on", [])) or "none"
    paths = ", ".join(str(p) for p in slice_item.get("allowed_paths", []))
    criteria = "\n".join(f"- [ ] {c}" for c in slice_item.get("acceptance_criteria", []))
    seam = str(slice_item.get("test_seam", ""))
    slug_block = f"### Slice Slug\n{slug}\n\n" if slug else ""
    changes = "\n".join(f"- {c}" for c in slice_item.get("changes", []))
    done_when = "\n".join(f"- {c}" for c in slice_item.get("acceptance_criteria", []))
    human = (
        f"## Goal\n{str(slice_item.get('goal', '')).strip()}\n\n"
        f"## Background\n{str(slice_item.get('background', '')).strip()}\n\n"
        f"## What changes\n{changes}\n\n"
        f"## Done when\n{done_when}\n\n"
    )
    return (
        f"{human}"
        "## Factory data\n\n"
        f"{slug_block}"
        f"### Requirement IDs\n{req_ids}\n\n"
        f"### Dependencies\n{deps}\n\n"
        f"### Allowed Write Paths\n{paths}\n\n"
        f"### Acceptance Criteria\n{criteria}\n\n"
        f"### Test Seam\n{seam}\n"
    )


def create_slice_issues(
    repo_root: Path,
    slices_file: Path,
    milestone: str,
    *,
    dry_run: bool = False,
) -> list[str]:
    raw = json.loads(slices_file.read_text(encoding="utf-8"))
    if isinstance(raw, dict) and isinstance(raw.get("result"), dict):
        raw = raw["result"]
    slices_raw = raw.get("slices", raw) if isinstance(raw, dict) else raw
    if not isinstance(slices_raw, list) or not slices_raw:
        msg = f"{slices_file}: expected a non-empty 'slices' list."
        raise ValueError(msg)

    dag_errors = validate_slices_dag(slices_raw)
    if dag_errors:
        raise ValueError("\n".join(dag_errors))

    created: list[str] = []
    for item in slices_raw:
        title = f"{FEATURE_SLICE_PREFIX} {item['title']}"
        body = format_slice_issue_body(item)
        if dry_run:
            created.append(f"DRY-RUN: would create '{title}' ({item['slug']}) in {milestone}")
            continue
        res = _run_gh(
            [
                "issue",
                "create",
                "--title",
                title,
                "--label",
                "type:slice,status:open",
                "--milestone",
                milestone,
                "--assignee",
                "@me",
                "--body",
                body,
            ],
            cwd=repo_root,
        )
        if not res.ok:
            msg = f"Failed to create issue '{title}': {res.stderr.strip()}"
            raise RuntimeError(msg)
        created.append(res.stdout.strip())
    return created


@dataclass(frozen=True)
class TicketIssue:
    number: str
    title: str
    body: str
    labels: tuple[str, ...]


@dataclass(frozen=True)
class JournalStep:
    role: str
    adapter: str
    model: str
    status: str
    elapsed_seconds: float
    detail: str
    effort: str = ""
    sha: str = ""  # commit the step pushed, when known
    url: str = ""  # most specific GitHub URL of the step, for example a review
    usage: str = "-"
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    cached_input_tokens: int = 0
    cache_creation_tokens: int = 0
    # Steps are recorded right after they end, so the creation time is the end time.
    ended_at: str = field(default_factory=utc_stamp)

    @property
    def spec(self) -> str:
        return modelspec.legacy_label(self.adapter, self.model, self.effort)


def fetch_issue(repo_root: Path, issue_number: str) -> TicketIssue:
    res = _run_gh(
        ["issue", "view", str(issue_number), "--json", "number,title,body,labels"],
        cwd=repo_root,
    )
    if not res.ok:
        msg = f"gh issue view #{issue_number} failed: {res.stderr.strip()}"
        raise RuntimeError(msg)
    data: dict[str, Any] = json.loads(res.stdout)
    labels = tuple(str(item["name"]) for item in data.get("labels", []))
    return TicketIssue(
        number=str(data["number"]),
        title=str(data["title"]),
        body=str(data.get("body", "")),
        labels=labels,
    )


def set_issue_status(repo_root: Path, issue_number: str, target_status: str) -> None:
    status_labels = (
        "status:open",
        "status:in-progress",
        "status:in-review",
        "status:done",
        "status:blocked",
    )
    to_remove = [lbl for lbl in status_labels if lbl != target_status]
    args = ["issue", "edit", str(issue_number), "--add-label", target_status]
    for lbl in to_remove:
        args.extend(["--remove-label", lbl])
    _run_gh(args, cwd=repo_root)


def resolve_decision_assignee(repo_root: Path, decision_type: str = "product") -> str:
    """Resolve the GitHub login responsible for product or architecture clarifications."""
    version_path = factory_state_dir(repo_root) / "version.toml"
    if not version_path.is_file():
        return ""
    meta = tomllib.loads(version_path.read_text(encoding="utf-8"))
    key = "architect" if decision_type == "architecture" else "product_owner"
    raw = str(meta.get(key) or meta.get("codeowner") or "").strip().lstrip("@")
    return "" if raw in {"", "owner"} else raw


def open_clarification_issue(
    repo_root: Path,
    *,
    title: str,
    question: str,
    affected_refs: list[str],
    recommendation: str,
    decision_type: str = "product",
    assignee: str | None = None,
) -> str:
    """Create a structured clarification issue assigned to the responsible decision owner."""
    resolved_assignee = (assignee or resolve_decision_assignee(repo_root, decision_type)).lstrip(
        "@"
    )
    category_label = (
        "Software architecture / design (write or supersede ADR in specs/adr/)"
        if decision_type == "architecture"
        else "Product commitment (update specs/hlr.yaml or specs/requirements.yaml)"
    )
    refs_str = ", ".join(affected_refs) if affected_refs else "unspecified"
    body = (
        f"### Decision Category\n{category_label}\n\n"
        f"### Affected Requirements and Files\n{refs_str}\n\n"
        f"### Concrete Question\n{question}\n\n"
        f"### Agent Recommendation\n{recommendation}\n\n"
        "### Decision Protocol\n"
        "- Document the binding decision in a comment below.\n"
        "- If this decision changes the product contract or architecture, run "
        "`leitwerk proposal new --from <this issue>`. The accepted proposal, not a direct edit, "
        "changes `specs/` or `specs/adr/` before the blocked ticket resumes.\n"
    )
    args = [
        "issue",
        "create",
        "--title",
        f"[CLARIFY] {title}",
        "--label",
        "type:clarification,gate:human-decision,status:blocked",
        "--body",
        body,
    ]
    if resolved_assignee:
        args.extend(["--assignee", resolved_assignee])
    res = _run_gh(args, cwd=repo_root)
    if not res.ok:
        msg = f"Failed to open clarification issue: {res.stderr.strip()}"
        raise RuntimeError(msg)
    return res.stdout.strip()


def mark_issue_halt(
    repo_root: Path,
    issue_number: str,
    sender: str,
    reason: str,
    *,
    journal_md: str | None = None,
    decision_type: str = "product",
    assignee: str | None = None,
    notes: str = "",
) -> None:
    resolved_assignee = (assignee or resolve_decision_assignee(repo_root, decision_type)).lstrip(
        "@"
    )
    edit_args = [
        "issue",
        "edit",
        str(issue_number),
        "--add-label",
        "gate:halt,status:blocked",
        "--remove-label",
        "status:in-progress,status:in-review",
    ]
    if resolved_assignee:
        edit_args.extend(["--add-assignee", resolved_assignee])
    _run_gh(edit_args, cwd=repo_root)
    notes_line = f"- **Saved work:** {notes}\n" if notes else ""
    owner_line = f"- **Decision owner:** @{resolved_assignee}\n" if resolved_assignee else ""
    comment = (
        f"The automatic run for #{issue_number} stopped at the `{sender}` step and needs a human "
        "decision. Read the reason below, fix the cause, then remove `gate:halt` and run again.\n\n"
        f"{sender} to Human Operator: Halt #{issue_number}\n\n"
        f"- **Status:** `halt`\n"
        f"{owner_line}"
        f"- **Reason:** {reason}\n"
        f"{notes_line}"
        "- **Action:** Record the decision in this issue (and update `specs/` or `specs/adr/` "
        "first if the decision changes the product contract or architecture), then remove "
        "`gate:halt`, restore `status:open`, and re-run.\n"
    )
    if journal_md:
        comment += f"\n{journal_md}"
    _run_gh(["issue", "comment", str(issue_number), "--body", comment], cwd=repo_root)


_ROLE_LABELS: dict[str, str] = {
    "planner": "Plan",
    "implementer": "Implement",
    "reviewer": "Review",
}

_STATUS_LABELS: dict[str, str] = {
    "ok": "Passed",
    "changes_requested": "Changes requested",
    "halt": "Halted",
    "error": "Error",
}


def _truncate_words(text: str, limit: int = 88) -> str:
    clean = " ".join(text.split()).replace("|", "/")
    if len(clean) <= limit:
        return clean
    cut = clean[:limit].rsplit(" ", 1)[0].rstrip(".,;:")
    return (cut or clean[:limit]) + "..."


def _format_step_usage(step: JournalStep) -> str:
    if step.input_tokens or step.output_tokens or step.cost_usd:
        parts: list[str] = []
        if step.input_tokens or step.output_tokens:
            tok_in = format_tokens(step.input_tokens)
            tok_out = format_tokens(step.output_tokens)
            parts.append(f"{tok_in} / {tok_out}")
        if step.cost_usd > 0.0:
            parts.append(format_cost(step.cost_usd))
        return " · ".join(parts)
    return step.usage or "-"


def format_execution_journal(
    issue_number: str,
    branch: str,
    attempts: int,
    changed_files: list[str],
    steps: list[JournalStep],
    *,
    reviewer_verdict: str | None = None,
    auto_merge_status: str | None = None,
    local_verify: str = "",
) -> str:
    total_elapsed = sum(s.elapsed_seconds for s in steps)
    total_in = sum(s.input_tokens for s in steps)
    total_out = sum(s.output_tokens for s in steps)
    total_cost = sum(s.cost_usd for s in steps)

    if reviewer_verdict == "approved":
        alert_kind = "TIP"
        if auto_merge_status == "enabled":
            headline = "Approved by independent reviewer. GitHub auto-merge is enabled."
            outcome_label = "Approved (auto-merge enabled)"
        elif auto_merge_status and auto_merge_status.startswith("failed"):
            alert_kind = "WARNING"
            headline = f"Approved by reviewer, but GitHub auto-merge failed: {auto_merge_status}."
            outcome_label = "Approved (auto-merge failed)"
        else:
            headline = "Approved by independent reviewer. Ready for human inspection and merge."
            outcome_label = "Approved (awaiting human merge)"
    elif auto_merge_status == "halted" or reviewer_verdict == "changes_requested":
        alert_kind = "WARNING"
        headline = "Loop paused for human review. Inspect the latest review findings below."
        outcome_label = "Halted (action required)"
    else:
        alert_kind = "NOTE"
        headline = "Implementation pushed. Independent second-model review is in progress."
        outcome_label = "In review"

    attempt_label = (
        f"{attempts} (First-pass)"
        if (reviewer_verdict == "approved" and attempts == 1)
        else str(attempts)
    )
    if total_in or total_out or total_cost:
        usage_summary = f"{format_tokens(total_in)} in / {format_tokens(total_out)} out"
        if total_cost > 0.0:
            usage_summary += f" ({format_cost(total_cost)})"
    else:
        usage_summary = "-"

    files_block = (
        "\n".join(f"- `{f}`" for f in changed_files) if changed_files else "- No file changes yet."
    )

    timeline_rows = "\n".join(
        f"| {idx}. {_ROLE_LABELS.get(s.role, s.role)} "
        f"| `{s.spec}` "
        f"| {_STATUS_LABELS.get(s.status, s.status)} "
        f"| {format_duration(s.elapsed_seconds)} "
        f"| {_format_step_usage(s)} "
        f"| {_truncate_words(s.detail)} |"
        for idx, s in enumerate(steps, start=1)
    )

    detail_items = "\n".join(
        f"- **Step {idx} ({_ROLE_LABELS.get(s.role, s.role)} / `{s.spec}`, "
        f"{_STATUS_LABELS.get(s.status, s.status)}, {format_duration(s.elapsed_seconds)}):** "
        f"{' '.join(s.detail.split())}"
        for idx, s in enumerate(steps, start=1)
    )

    verdict_line = f"`{reviewer_verdict}`" if reviewer_verdict else "`pending`"
    merge_line = f"`{auto_merge_status}`" if auto_merge_status else "`pending`"
    verify_line = f"- **Local verify:** {local_verify}\n" if local_verify else ""

    return (
        f"## Factory Run Summary (Issue #{issue_number})\n\n"
        f"> [!{alert_kind}]\n"
        f"> {headline}\n\n"
        "| Outcome | Attempts | Total Duration | Tokens / Cost |\n"
        "| --- | --- | ---: | ---: |\n"
        f"| **{outcome_label}** | {attempt_label} | {format_duration(total_elapsed)} "
        f"| {usage_summary} |\n\n"
        "### Pipeline Timeline\n\n"
        "| Step | Model | Status | Duration | Usage | Summary |\n"
        "| --- | --- | --- | ---: | ---: | --- |\n"
        f"{timeline_rows}\n\n"
        "### Scope and Changed Files\n\n"
        f"- **Branch:** `{branch}`\n"
        f"- **Reviewer verdict:** {verdict_line} · **GitHub auto-merge:** {merge_line}\n"
        f"{verify_line}"
        f"{files_block}\n\n"
        "<details>\n"
        "<summary>Full step notes</summary>\n\n"
        f"{detail_items}\n\n"
        "</details>\n"
    )


def _branch_ref_exists(repo_root: Path, ref: str) -> bool:
    proc = subprocess.run(
        ["git", "-C", str(repo_root), "show-ref", "--verify", "--quiet", ref],
        check=False,
    )
    return proc.returncode == 0


def commit_ticket_branch(
    repo_root: Path,
    *,
    issue_number: str,
    issue_title: str,
    changed_files: list[str] | None = None,
    wip_note: str = "",
    area: str = "implementation",
    extra_paths: tuple[str, ...] = (),
) -> str:
    """Switch to ticket/gh-<nr> and commit with -s; returns the branch name.

    By default, discover changes in the implementer's writable paths, including untracked
    files. A caller may supply explicit paths. `extra_paths` are files Leitwerk itself writes
    (the phase check record) and that join the commit when they changed. A stopped run adds its
    note to the message.
    """
    branch = f"ticket/gh-{issue_number}"
    git = ["git", "--literal-pathspecs", "-C", str(repo_root)]
    current = subprocess.run(
        [*git, "branch", "--show-current"], check=True, capture_output=True, text=True
    ).stdout.strip()
    if current != branch:
        checkout = (
            [branch] if _branch_ref_exists(repo_root, f"refs/heads/{branch}") else ["-B", branch]
        )
        subprocess.run([*git, "checkout", *checkout], check=True, capture_output=True, text=True)
    status = subprocess.run(
        [*git, "status", "--porcelain=v1", "-z", "--untracked-files=all", "--no-renames"],
        check=True,
        capture_output=True,
    )
    candidates = [os.fsdecode(entry[3:]) for entry in status.stdout.split(b"\0") if entry]
    if changed_files is None:
        allowed = load_role_cards(repo_root)["implementer"].mount_rw
        paths = [
            path
            for path in candidates
            if is_path_allowed_for_role(path, allowed) or path in extra_paths
        ]
    else:
        paths = sorted(set(candidates).intersection(changed_files))
    if paths:
        # Stage deletions as well as additions. Commit only these paths so an unrelated
        # staged edit cannot enter the ticket commit.
        subprocess.run(
            [*git, "add", "-A", "--", *paths], check=True, capture_output=True, text=True
        )
        staged = subprocess.run(
            [*git, "diff", "--cached", "--name-only", "--no-renames", "-z", "--", *paths],
            check=True,
            capture_output=True,
        )
        paths = [os.fsdecode(path) for path in staged.stdout.split(b"\0") if path]
    if paths:
        clean_title = strip_ticket_prefix(issue_title)
        subject = f"{area}: {clean_title.lower()}"[:72].rstrip(".")
        git_commit(
            repo_root,
            ["-s", "-m", subject, "-m", f"Closes #{issue_number}"]
            + (["-m", f"Work in progress: {wip_note}"] if wip_note else [])
            + ["--only", "--", *(f":(literal){path}" for path in paths)],
            off_hours=off_hours_enabled(repo_root),
        )
    return branch


def commit_and_open_ticket_pr(
    repo_root: Path,
    *,
    issue_number: str,
    issue_title: str,
    journal_md: str,
    changed_files: list[str] | None = None,
    wip_note: str = "",
    commit_sha: str | None = None,
) -> str:
    """Push the supplied commit or save pending changes, then open or update the ticket PR.

    With `wip_note` the PR is a draft that says it is not ready for review.
    """
    if commit_sha is None:
        branch = commit_ticket_branch(
            repo_root,
            issue_number=issue_number,
            issue_title=issue_title,
            changed_files=changed_files,
            wip_note=wip_note,
        )
        push_args = ["-u", "origin", branch]
    else:
        branch = f"ticket/gh-{issue_number}"
        push_args = ["origin", f"{commit_sha}:refs/heads/{branch}"]
    subprocess.run(
        ["git", "-C", str(repo_root), "push", *push_args],
        check=True,
        capture_output=True,
        text=True,
    )

    pr_body = f"Closes #{issue_number}\n\n{journal_md}"
    if wip_note:
        pr_body = f"**Not ready for review. Work in progress: {wip_note}**\n\n{pr_body}"
    existing = _run_gh(
        ["pr", "list", "--head", branch, "--state", "open", "--json", "url"],
        cwd=repo_root,
    )
    if existing.ok and existing.stdout.strip():
        prs: list[dict[str, Any]] = json.loads(existing.stdout)
        if prs:
            pr_url = str(prs[0]["url"])
            update_pr_body(repo_root, pr_url, pr_body)
            # A later normal run takes the PR out of draft; a draft that is already ready errors.
            _run_gh(["pr", "ready", pr_url, *(["--undo"] if wip_note else [])], cwd=repo_root)
            return pr_url

    created = _run_gh(
        [
            "pr",
            "create",
            *(["--draft"] if wip_note else []),
            "--head",
            branch,
            "--base",
            "main",
            "--title",
            issue_title,
            "--label",
            "role:implementer",
            "--body",
            pr_body,
        ],
        cwd=repo_root,
    )
    if not created.ok:
        msg = f"gh pr create failed: {created.stderr.strip()}"
        raise RuntimeError(msg)
    return created.stdout.strip()


def nonblocking_findings(payload: dict[str, object]) -> list[dict[str, object]]:
    """Findings of a review payload that do not block the merge (anything but a blocker)."""
    raw = payload.get("findings")
    if not isinstance(raw, list):
        return []
    return [f for f in raw if isinstance(f, dict) and f.get("severity") != "blocker"]


_IMPACT_BY_SEVERITY = {
    "blocker": "The change is not safe to use as it is. A user can hit this in normal use.",
    "major": "Users can hit this in realistic use. It is not a crash, but it is wrong or risky.",
    "minor": "Low risk. Few users notice it. It is a quality issue.",
}


def _first_sentence(text: str, limit: int = 90) -> str:
    flat = " ".join(text.split())
    cut = flat.split(". ")[0].rstrip(".")
    return cut if len(cut) <= limit else cut[: limit - 3].rstrip() + "..."


def format_finding(finding: dict[str, object]) -> str:
    """One finding in plain words (Problem, Impact, Suggested fix), then the raw fields."""
    actual = str(finding.get("actual", "")).strip()
    problem = str(finding.get("explanation") or actual).strip()
    expected = str(finding.get("expected", "")).strip()
    case = str(finding.get("case", "")).strip()
    skipped = str(finding.get("if_skipped", "")).strip()
    fix = _first_sentence(expected, 200) if expected else "Decide in the quality check."
    impact = _IMPACT_BY_SEVERITY.get(str(finding.get("severity")), _IMPACT_BY_SEVERITY["minor"])
    raw = [
        ("Severity", finding.get("severity", "")),
        ("Location", finding.get("location", "")),
        ("Rule or requirement", finding.get("rule_or_req", "")),
        ("Expected", expected),
        ("Actual", actual),
    ]
    return "\n".join(
        [
            f"### {finding.get('id', '?')}: {_first_sentence(problem)}",
            f"Problem: {problem}",
            *([f"Case: {case}"] if case else []),
            f"Impact: {impact}",
            f"Suggested fix: {fix}",
            *([f"If skipped: {skipped}"] if skipped else []),
            "",
            *(f"- {label}: {value}" for label, value in raw if value),
            "",
        ]
    )


def format_followup_body(
    issue_number: str,
    findings: list[dict[str, object]],
    pr_ref: str = "",
    *,
    slice_title: str = "",
    deferred_by_operator: bool = False,
) -> str:
    """Issue body with a short intro, then every finding in plain words."""
    pr_number = pr_ref.strip().rstrip("/").rsplit("/", 1)[-1].lstrip("#")
    pr_part = f" of PR #{pr_number}" if pr_number.isdigit() else (f" of {pr_ref}" if pr_ref else "")
    title_part = f' "{slice_title}"' if slice_title else ""
    if deferred_by_operator:
        intro = (
            f"These are blockers from the review{pr_part} for slice #{issue_number}{title_part}. "
            "The review round limit was reached, and the operator decided to merge and fix them "
            "later. They are fixed in the maintain phase. Open `deferred` issues of a REQ must be "
            "closed before its quality check passes."
        )
    else:
        intro = (
            f"These are non-blocking findings from the review{pr_part} for slice "
            f"#{issue_number}{title_part}. The reviewer approved the change. In phase `develop` "
            "only blockers stop a merge, so these findings were deferred. They are fixed in the "
            "maintain phase. Open `deferred` issues of a REQ must be closed before its quality "
            "check passes."
        )
    return "\n".join([intro, "", *(format_finding(f) for f in findings)])


def followups_marker(issue_number: str) -> str:
    """Hidden line that ties a follow-up issue to its slice, so the title can stay human."""
    return f"<!-- leitwerk:followups issue={issue_number} -->"


def followups_title(issue_number: str, findings: list[dict[str, object]]) -> str:
    parts = [
        _first_sentence(str(f.get("explanation") or f.get("actual") or f.get("id", "")), 45)
        for f in findings[:2]
    ]
    more = f" (+{len(findings) - 2} more)" if len(findings) > 2 else ""
    return f"[DEFECT] Slice #{issue_number} follow-ups: {', '.join(parts)}{more}"


def _slice_title(repo_root: Path, issue_number: str) -> str:
    res = _run_gh(
        ["issue", "view", str(issue_number), "--json", "title", "--jq", ".title"], repo_root
    )
    return strip_ticket_prefix(res.stdout.strip()) if res.ok else ""


def _open_issue_for(rows: list[Any], finding: dict[str, object]) -> str | None:
    """Number of an open deferred issue that lists the same location or the same rule."""
    wanted = [
        f"- {label}: {finding[key]}"
        for label, key in (("Location", "location"), ("Rule or requirement", "rule_or_req"))
        if str(finding.get(key, "")).strip()
    ]
    for row in rows:
        lines = str(row.get("body", "")).splitlines() if isinstance(row, dict) else []
        if any(want in lines for want in wanted):
            return str(row["number"])
    return None


def file_review_followups(
    repo_root: Path,
    issue_number: str,
    findings: list[dict[str, object]],
    *,
    pr_ref: str = "",
    head: str = "",
    deferred_by_operator: bool = False,
) -> str:
    """Collect findings in one open follow-up issue per ticket; return its URL or number.

    An open issue with the exact title gets a comment instead of a duplicate. Returns "" when
    there is nothing to file.
    """
    if not findings:
        return ""
    marker = followups_marker(issue_number)
    title = followups_title(issue_number, findings)
    body = f"{marker}\n" + format_followup_body(
        issue_number,
        findings,
        pr_ref,
        slice_title=_slice_title(repo_root, issue_number),
        deferred_by_operator=deferred_by_operator,
    )
    found = _run_gh(
        [
            "issue",
            "list",
            "--state",
            "open",
            "--label",
            "deferred",
            "--json",
            "number,body",
            "--limit",
            "200",
        ],
        cwd=repo_root,
    )
    rows: list[Any] = []
    if found.ok:
        try:
            rows = json.loads(found.stdout or "[]")
        except json.JSONDecodeError:
            rows = []

    def comment_on(number: str, text: str) -> None:
        note = f"Review of head {head[:12]}\n\n{text}" if head else text
        res = _run_gh(["issue", "comment", number, "--body", note], cwd=repo_root)
        if not res.ok:
            raise RuntimeError(f"Failed to comment on #{number}: {res.stderr.strip()}")

    for row in rows:
        if isinstance(row, dict) and marker in str(row.get("body", "")):
            comment_on(str(row["number"]), body)
            return f"#{row['number']}"
    # Another ticket may already track the same place or rule: comment there, no duplicate.
    refs: list[str] = []
    fresh: list[dict[str, object]] = []
    for finding in findings:
        number = _open_issue_for(rows, finding)
        if number is None:
            fresh.append(finding)
            continue
        comment_on(number, format_followup_body(issue_number, [finding], pr_ref))
        if f"#{number}" not in refs:
            refs.append(f"#{number}")
    if not fresh:
        return ", ".join(refs)
    if refs:
        title = followups_title(issue_number, fresh)
        body = f"{marker}\n" + format_followup_body(
            issue_number,
            fresh,
            pr_ref,
            slice_title=_slice_title(repo_root, issue_number),
            deferred_by_operator=deferred_by_operator,
        )
    ensure_label(repo_root, "deferred")
    res = _run_gh(
        [
            "issue",
            "create",
            "--title",
            title,
            "--label",
            "type:defect",
            "--label",
            "deferred",
            "--body",
            body,
        ],
        cwd=repo_root,
    )
    if not res.ok:
        raise RuntimeError(f"Failed to open follow-up issue: {res.stderr.strip()}")
    return ", ".join([*refs, res.stdout.strip()])


def _extract_number_from_ref(ref: str) -> str:
    cleaned = ref.strip().rstrip("/")
    return cleaned.rsplit("/", 1)[-1]


def update_pr_body(repo_root: Path, pr_url: str, body: str) -> GhResult:
    # Use REST API directly so distro gh builds avoid deprecated projectCards GraphQL queries.
    number = _extract_number_from_ref(pr_url)
    return _run_gh(
        [
            "api",
            "--method",
            "PATCH",
            f"repos/{{owner}}/{{repo}}/issues/{number}",
            "-f",
            f"body={body}",
        ],
        cwd=repo_root,
    )


def post_pr_comment(repo_root: Path, pr_url: str, body: str) -> GhResult:
    return _run_gh(["pr", "comment", pr_url, "--body", body], cwd=repo_root)


def sync_status_issue(repo_root: Path, dashboard_md: str) -> str:
    """Create or update the single pinned project status issue in place."""
    listed = _run_gh(
        [
            "issue",
            "list",
            "--state",
            "open",
            "--label",
            "type:audit",
            "--limit",
            "50",
            "--json",
            "number,title,url",
        ],
        cwd=repo_root,
    )
    if listed.ok and listed.stdout.strip():
        items: list[dict[str, Any]] = json.loads(listed.stdout)
        for item in items:
            if str(item.get("title", "")) in _LEGACY_DASHBOARD_TITLES:
                number = str(item["number"])
                url = str(item["url"])
                edit_res = _run_gh(
                    [
                        "api",
                        "--method",
                        "PATCH",
                        f"repos/{{owner}}/{{repo}}/issues/{number}",
                        "-f",
                        f"title={STATUS_ISSUE_TITLE}",
                        "-f",
                        f"body={dashboard_md}",
                    ],
                    cwd=repo_root,
                )
                if not edit_res.ok:
                    msg = f"Failed to update project status issue #{number}: {edit_res.stderr}"
                    raise RuntimeError(msg)
                return url

    created = _run_gh(
        [
            "issue",
            "create",
            "--title",
            STATUS_ISSUE_TITLE,
            "--label",
            "type:audit",
            "--body",
            dashboard_md,
        ],
        cwd=repo_root,
    )
    if not created.ok:
        msg = f"Failed to create project status issue: {created.stderr.strip()}"
        raise RuntimeError(msg)
    return created.stdout.strip()


def enable_pr_auto_merge(repo_root: Path, pr_url: str) -> tuple[bool, str]:
    res = _run_gh(
        ["pr", "merge", pr_url, "--auto", "--squash", "--delete-branch"],
        cwd=repo_root,
    )
    if res.ok:
        return True, "enabled"
    detail = (res.stderr or res.stdout).strip() or "gh pr merge --auto exited non-zero"
    return False, detail.splitlines()[0][:160]


# Complete reads for the dashboard: every page, state all, checked against totals.
PER_PAGE = 100
MAX_PAGES = 2000  # a runaway loop is an error, never a silent cut

_TOTALS_QUERY = (
    "query($owner:String!,$name:String!){repository(owner:$owner,name:$name)"
    "{issues{totalCount} pullRequests{totalCount}}}"
)


class DataError(RuntimeError):
    """A data source could not be read completely; `source` names it."""

    def __init__(self, source: str, message: str) -> None:
        super().__init__(f"{source}: {message}")
        self.source = source


def run_gh(args: list[str], cwd: Path) -> str:
    """Stdout of a `gh` call; a failure raises DataError naming the command."""
    command = "gh " + " ".join(args[:3])
    try:
        res = _run_gh(args, cwd=cwd)
    except OSError as exc:
        raise DataError("GitHub", f"cannot run gh ({exc})") from exc
    if not res.ok:
        detail = (res.stderr or res.stdout).strip().splitlines()
        raise DataError("GitHub", f"`{command}` failed: {detail[-1] if detail else 'no output'}")
    return res.stdout


def _json(source: str, text: str) -> Any:
    try:
        return json.loads(text or "null")
    except json.JSONDecodeError as exc:
        raise DataError(source, f"answer is not valid JSON ({exc.msg})") from exc


def fetch_pages(source: str, repo_root: Path, endpoint: str) -> tuple[list[dict[str, Any]], int]:
    """All items of a list endpoint, page by page until a short page; also the page count."""
    joiner = "&" if "?" in endpoint else "?"
    items: list[dict[str, Any]] = []
    for page in range(1, MAX_PAGES + 1):
        text = run_gh(["api", f"{endpoint}{joiner}per_page={PER_PAGE}&page={page}"], repo_root)
        batch = _json(source, text)
        if not isinstance(batch, list) or not all(isinstance(b, dict) for b in batch):
            raise DataError(source, f"page {page} is not a list of objects")
        items.extend(batch)
        if len(batch) < PER_PAGE:
            return items, page
    raise DataError(source, f"more than {MAX_PAGES} pages, refusing to continue")


def fetch_totals(repo_root: Path) -> tuple[int, int]:
    """Repository totals of issues and pull requests, as GitHub counts them."""
    text = run_gh(
        [
            "api",
            "graphql",
            "-F",
            "owner={owner}",
            "-F",
            "name={repo}",
            "-f",
            f"query={_TOTALS_QUERY}",
        ],
        repo_root,
    )
    data = _json("GitHub totals", text)
    try:
        repo = data["data"]["repository"]
        return int(repo["issues"]["totalCount"]), int(repo["pullRequests"]["totalCount"])
    except (KeyError, TypeError, ValueError) as exc:
        raise DataError("GitHub totals", "answer has no issue and pull request totals") from exc


@dataclass(frozen=True)
class GithubData:
    issues: list[dict[str, Any]]  # REST issue objects, pull requests removed
    pulls: list[dict[str, Any]]
    milestones: list[dict[str, Any]]
    expected_issues: int
    expected_pulls: int
    issue_pages: int
    pull_pages: int
    milestone_pages: int


def fetch_github(repo_root: Path) -> GithubData:
    """Issues, pull requests and milestones, state all, verified against the totals."""
    expected_issues, expected_pulls = fetch_totals(repo_root)
    mixed, issue_pages = fetch_pages(
        "GitHub issues", repo_root, "repos/{owner}/{repo}/issues?state=all"
    )
    issues = [i for i in mixed if "pull_request" not in i]
    pulls, pull_pages = fetch_pages(
        "GitHub pull requests", repo_root, "repos/{owner}/{repo}/pulls?state=all"
    )
    milestones, milestone_pages = fetch_pages(
        "GitHub milestones", repo_root, "repos/{owner}/{repo}/milestones?state=all"
    )
    if len(issues) != expected_issues:
        raise DataError(
            "GitHub issues", f"fetched {len(issues)} but GitHub reports {expected_issues}"
        )
    if len(pulls) != expected_pulls:
        raise DataError(
            "GitHub pull requests", f"fetched {len(pulls)} but GitHub reports {expected_pulls}"
        )
    return GithubData(
        issues,
        pulls,
        milestones,
        expected_issues,
        expected_pulls,
        issue_pages,
        pull_pages,
        milestone_pages,
    )
