"""Decisions of a ticket, handed to every reviewer so settled points are not reported again.

Two sources: the `## Operator decisions` section of the issue body, and findings that were
deferred or rejected in earlier rounds. The second source lives in PR (or issue) comments as
`<!-- leitwerk:decisions issue=N items=[...] -->` markers.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

from leitwerk.github import _run_gh
from leitwerk.pilotexit import TRUSTED_ASSOCIATIONS

DECISIONS_MARKER_RE = re.compile(r"<!-- leitwerk:decisions issue=(\d+) items=(\[.*?\]) -->")
_SECTION_RE = re.compile(r"^##\s+Operator decisions\s*$", re.IGNORECASE | re.MULTILINE)
_NEXT_HEADING_RE = re.compile(r"^#{1,2}\s", re.MULTILINE)
RULE = "These decisions are made. Do not report them again unless you have a new concrete case."


def decisions_marker(issue: str, items: list[dict[str, str]]) -> str:
    """Machine-readable line. `<` and `>` are escaped so the text cannot end the comment early."""
    text = json.dumps(items, ensure_ascii=True).replace("<", "\\u003c").replace(">", "\\u003e")
    return f"<!-- leitwerk:decisions issue={issue} items={text} -->"


def operator_decisions(body: str) -> list[str]:
    """Lines of the `## Operator decisions` section of an issue body, without list bullets."""
    start = _SECTION_RE.search(body)
    if start is None:
        return []
    rest = body[start.end() :]
    end = _NEXT_HEADING_RE.search(rest)
    section = rest[: end.start()] if end else rest
    lines = (line.strip().lstrip("-*").strip() for line in section.splitlines())
    return [line for line in lines if line]


def parse_recorded(comments: list[dict[str, Any]], issue: str) -> list[dict[str, str]]:
    """Items of all trusted decision markers for this issue, oldest first, without repeats."""
    items: list[dict[str, str]] = []
    for comment in comments:
        if str(comment.get("authorAssociation", "")) not in TRUSTED_ASSOCIATIONS:
            continue
        for number, raw in DECISIONS_MARKER_RE.findall(str(comment.get("body", ""))):
            if number != str(issue):
                continue
            try:
                rows = json.loads(raw)
            except json.JSONDecodeError:
                continue
            for row in rows:
                item = {k: str(v) for k, v in row.items()} if isinstance(row, dict) else None
                if item and item not in items:
                    items.append(item)
    return items


def _view(root: Path, args: list[str]) -> dict[str, Any]:
    res = _run_gh(args, cwd=root)
    if not res.ok:
        raise RuntimeError(f"gh {' '.join(args[:2])} failed: {res.stderr.strip()}")
    data: dict[str, Any] = json.loads(res.stdout or "{}")
    return data


def collect(root: Path, issue: str) -> tuple[list[str], list[dict[str, str]]]:
    """(operator decision lines, recorded items) of a ticket, read from GitHub."""
    view = _view(root, ["issue", "view", str(issue), "--json", "body,comments"])
    comments = list(view.get("comments", []))
    listed = _run_gh(
        ["pr", "list", "--head", f"ticket/gh-{issue}", "--state", "open", "--json", "url"],
        cwd=root,
    )
    prs = json.loads(listed.stdout or "[]") if listed.ok else []
    if prs:
        comments += _view(root, ["pr", "view", str(prs[0]["url"]), "--json", "comments"]).get(
            "comments", []
        )
    return operator_decisions(str(view.get("body") or "")), parse_recorded(comments, issue)


def format_block(operator: list[str], recorded: list[dict[str, str]]) -> str:
    """The prompt text, empty when there is nothing to say."""
    if not operator and not recorded:
        return ""
    lines = ["Decisions already made for this ticket. " + RULE]
    lines += [f"- operator: {text}" for text in operator]
    for item in recorded:
        where = f" at {item['location']}" if item.get("location") else ""
        reason = f" ({item['reason']})" if item.get("reason") else ""
        lines.append(f"- {item.get('status', 'deferred')} {item.get('id', '?')}{where}{reason}")
    return "\n".join(lines)


def decisions_block(root: Path, issue: str) -> str:
    """Prompt block for a reviewer. Never fails the run: without GitHub there is no block."""
    try:
        return format_block(*collect(root, issue))
    except (RuntimeError, ValueError, OSError) as exc:
        print(f"WARNING: decisions of #{issue} not read: {exc}", file=sys.stderr)
        return ""


def record_decisions(
    root: Path, issue: str, pr_url: str, findings: list[dict[str, object]], status: str, reason: str
) -> None:
    """Store findings as decisions in a PR comment (an issue comment without a PR)."""
    if not findings:
        return
    items = [
        {
            "id": str(f.get("id", "?")),
            "location": str(f.get("location", "")),
            "status": status,
            "reason": reason,
        }
        for f in findings
    ]
    body = (
        f"{decisions_marker(issue, items)}\n"
        f"Recorded {len(items)} {status} finding(s) for #{issue}. Reviewers do not report them "
        f"again.\n\n" + "\n".join(f"- {i['id']} {i['location']}: {reason}" for i in items)
    )
    args = ["pr", "comment", pr_url] if pr_url else ["issue", "comment", str(issue)]
    res = _run_gh([*args, "--body", body], cwd=root)
    if not res.ok:
        print(f"WARNING: decisions of #{issue} not recorded: {res.stderr.strip()}", file=sys.stderr)
