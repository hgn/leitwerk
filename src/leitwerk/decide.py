"""Operator decision on a ticket parked with `gate:decision`: read its blockers, release it."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from leitwerk.github import GATE_MARKER_RE, _run_gh
from leitwerk.pilotexit import TRUSTED_ASSOCIATIONS

GATE_LABEL = "gate:decision"


def parse_blockers(comments: list[dict[str, Any]], issue: str) -> list[dict[str, object]] | None:
    """Blockers of the latest trusted gate-decision marker for this issue, else None."""
    result = None
    for comment in comments:
        if str(comment.get("authorAssociation", "")) not in TRUSTED_ASSOCIATIONS:
            continue
        for number, raw in GATE_MARKER_RE.findall(str(comment.get("body", ""))):
            if number != str(issue):
                continue
            try:
                rows = json.loads(raw)
            except json.JSONDecodeError:
                continue
            result = [r for r in rows if isinstance(r, dict)]
    return result


def _view(root: Path, args: list[str], what: str) -> dict[str, Any]:
    res = _run_gh(args, cwd=root)
    if not res.ok:
        raise RuntimeError(f"gh {what} failed: {res.stderr.strip()}")
    data: dict[str, Any] = json.loads(res.stdout or "{}")
    return data


def load_decision(root: Path, issue: str) -> tuple[str, list[dict[str, object]]]:
    """Open PR URL (empty when none) and the parked blockers. Raises RuntimeError if not parked."""
    view = _view(root, ["issue", "view", str(issue), "--json", "labels,comments"], "issue view")
    if GATE_LABEL not in {str(lab.get("name")) for lab in view.get("labels", [])}:
        raise RuntimeError(f"issue #{issue} has no `{GATE_LABEL}` label. Nothing to decide.")
    listed = _run_gh(
        ["pr", "list", "--head", f"ticket/gh-{issue}", "--state", "open", "--json", "url"],
        cwd=root,
    )
    prs = json.loads(listed.stdout or "[]") if listed.ok else []
    pr_url = str(prs[0]["url"]) if prs else ""
    blockers = None
    if pr_url:
        pr_view = _view(root, ["pr", "view", pr_url, "--json", "comments"], "pr view")
        blockers = parse_blockers(pr_view.get("comments", []), issue)
    if blockers is None:
        blockers = parse_blockers(view.get("comments", []), issue)
    if not blockers:
        raise RuntimeError(f"no trusted gate-decision marker with blockers found for #{issue}.")
    return pr_url, blockers


def as_findings(blockers: list[dict[str, object]]) -> list[dict[str, object]]:
    return [{**b, "severity": "blocker"} for b in blockers]


def release(root: Path, issue: str, pr_url: str, note: str) -> None:
    """Record the decision on the issue and remove `gate:decision` from issue and PR."""
    res = _run_gh(["issue", "comment", str(issue), "--body", note], cwd=root)
    if not res.ok:
        raise RuntimeError(f"commenting on #{issue} failed: {res.stderr.strip()}")
    _run_gh(["issue", "edit", str(issue), "--remove-label", GATE_LABEL], cwd=root)
    if pr_url:
        _run_gh(["pr", "edit", pr_url, "--remove-label", GATE_LABEL], cwd=root)
