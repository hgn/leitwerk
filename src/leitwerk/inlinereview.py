"""Post reviewer findings as one GitHub review with an inline comment per finding.

GitHub rejects a whole review when one comment sits outside the PR diff, so every location is
checked against the diff first. A finding outside the diff goes into the review body and is
never a blocker. Threads of findings that a later round no longer reports are answered and
resolved. Every GitHub call degrades to a warning: the review verdict never depends on it.
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any

from leitwerk.github import _extract_number_from_ref, _run_gh, format_finding

THREAD_MARKER_RE = re.compile(r"<!-- leitwerk:finding key=([0-9a-f]{10}) -->")
_LOCATION_RE = re.compile(r"^\s*`?([^\s:`]+):(\d+)")
_HUNK_RE = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@")
_THREADS_QUERY = (
    "query($owner:String!,$name:String!,$number:Int!){repository(owner:$owner,name:$name)"
    "{pullRequest(number:$number){reviewThreads(first:100){nodes{id isResolved "
    "comments(first:1){nodes{body}}}}}}}"
)
_REPLY_MUTATION = (
    "mutation($id:ID!,$body:String!){addPullRequestReviewThreadReply(input:"
    "{pullRequestReviewThreadId:$id,body:$body}){comment{id}}}"
)
_RESOLVE_MUTATION = "mutation($id:ID!){resolveReviewThread(input:{threadId:$id}){thread{id}}}"


def _warn(text: str) -> None:
    print(f"WARNING: {text}", file=sys.stderr)


def finding_key(finding: dict[str, object]) -> str:
    """Stable id of a finding across rounds: its place and its rule, not the reviewer's id."""
    raw = f"{finding.get('location', '')}|{finding.get('rule_or_req', '')}"
    return hashlib.sha1(raw.encode("utf-8"), usedforsecurity=False).hexdigest()[:10]


def parse_location(location: object) -> tuple[str, int] | None:
    found = _LOCATION_RE.match(str(location))
    return (found.group(1), int(found.group(2))) if found else None


def diff_lines(diff: str) -> dict[str, set[int]]:
    """New-side line numbers a review comment can use, per file: added and context lines."""
    result: dict[str, set[int]] = {}
    path = ""
    number = 0
    previous = ""
    for line in diff.splitlines():
        header = line.startswith("+++ ") and previous.startswith("--- ")
        previous = line
        if header:
            target = line[4:].strip()
            path = target[2:] if target.startswith("b/") else ""
            if path:
                result.setdefault(path, set())
        elif line.startswith("@@"):
            hunk = _HUNK_RE.match(line)
            number = int(hunk.group(1)) if hunk else 0
        elif path and number and line[:1] in {" ", "+"}:
            result[path].add(number)
            number += 1
        elif path and number and not line.startswith(("-", "\\")):
            number = 0  # next file header or noise
    return result


def split_findings(
    findings: list[dict[str, object]], lines: dict[str, set[int]]
) -> tuple[list[tuple[dict[str, object], str, int]], list[dict[str, object]]]:
    """(findings with a diff line, findings outside the diff)."""
    inline: list[tuple[dict[str, object], str, int]] = []
    outside: list[dict[str, object]] = []
    for finding in findings:
        place = parse_location(finding.get("location", ""))
        if place and place[1] in lines.get(place[0], set()):
            inline.append((finding, *place))
        else:
            outside.append(finding)
    return inline, outside


def approve_without_blockers(payload: dict[str, object]) -> dict[str, object]:
    """Approve a review only when no blocker remains."""
    if payload.get("status") not in ("ok", "changes_requested"):
        return payload
    findings = payload.get("findings")
    if isinstance(findings, list) and any(
        isinstance(f, dict) and f.get("severity") == "blocker" for f in findings
    ):
        return {**payload, "status": "changes_requested"}
    return {**payload, "status": "ok", "stage1_spec_ok": True, "stage2_quality_ok": True}


def downgrade(payload: dict[str, object], outside: list[dict[str, object]]) -> dict[str, object]:
    """Copy of the review payload where findings outside the diff are minor, never blockers.

    A verdict that only had such blockers becomes `ok`: the ticket loop then files them as
    deferred follow-ups instead of sending them back to the implementer.
    """
    ids = {id(f) for f in outside if f.get("severity") == "blocker"}
    if not ids:
        return payload
    raw = payload.get("findings")
    findings = [
        {**f, "severity": "minor"} if isinstance(f, dict) and id(f) in ids else f
        for f in (raw if isinstance(raw, list) else [])
    ]
    return approve_without_blockers({**payload, "findings": findings})


def comment_body(finding: dict[str, object]) -> str:
    text = format_finding(finding).strip()
    return f"{text}\n\n<!-- leitwerk:finding key={finding_key(finding)} -->"


def _gh_json(root: Path, args: list[str], *, input_text: str | None = None) -> Any | None:
    res = _run_gh(args, cwd=root, input_text=input_text)
    if not res.ok:
        _warn(f"gh {' '.join(args[:2])} failed: {res.stderr.strip()[:200]}")
        return None
    try:
        return json.loads(res.stdout or "null")
    except json.JSONDecodeError:
        return {}


def _open_threads(root: Path, number: str) -> dict[str, str]:
    """Unresolved leitwerk review threads as {finding key: thread id}."""
    data = _gh_json(
        root,
        [
            "api", "graphql", "-F", "owner={owner}", "-F", "name={repo}", "-F", f"number={number}",
            "-f", f"query={_THREADS_QUERY}",
        ],
    ) or {}  # fmt: skip
    try:
        nodes = data["data"]["repository"]["pullRequest"]["reviewThreads"]["nodes"]
    except (KeyError, TypeError):
        return {}
    threads: dict[str, str] = {}
    for node in nodes:
        first = (node.get("comments", {}).get("nodes") or [{}])[0].get("body", "")
        marker = THREAD_MARKER_RE.search(str(first))
        if marker and not node.get("isResolved"):
            threads[marker.group(1)] = str(node["id"])
    return threads


def _resolve_thread(root: Path, thread_id: str, sha: str) -> None:
    note = f"Fixed in {sha[:12]}." if sha else "Fixed."
    for query, extra in ((_REPLY_MUTATION, ["-f", f"body={note}"]), (_RESOLVE_MUTATION, [])):
        if (
            _gh_json(
                root, ["api", "graphql", "-f", f"query={query}", "-f", f"id={thread_id}", *extra]
            )
            is None
        ):
            return


def _review_body(round_note: str, outside: list[dict[str, object]], fallback: list[str]) -> str:
    parts = [round_note]
    if outside:
        parts.append(
            "Findings outside the diff of this PR. They never block the merge and go to the "
            "deferred follow-up:\n\n" + "\n".join(format_finding(f) for f in outside)
        )
    if fallback:
        parts.append("Findings (inline comments were refused by GitHub):\n\n" + "\n".join(fallback))
    return "\n\n".join(parts)


def publish_review(
    root: Path, pr_url: str, payload: dict[str, object], sha: str
) -> dict[str, object]:
    """Post the findings as one review, resolve fixed threads, return the payload to act on.

    Downgrading blockers outside the diff can also approve the review.
    Without the diff nothing is posted or downgraded.
    """
    number = _extract_number_from_ref(pr_url)
    raw = payload.get("findings")
    findings = [f for f in raw if isinstance(f, dict)] if isinstance(raw, list) else []
    diff = _run_gh(["pr", "diff", pr_url], cwd=root)
    if not diff.ok:
        _warn(f"inline review skipped, PR diff unavailable: {diff.stderr.strip()[:200]}")
        return payload
    inline, outside = split_findings(findings, diff_lines(diff.stdout))
    review_url = ""
    open_threads = _open_threads(root, number)
    current = {finding_key(f) for f in findings}
    for key, thread_id in sorted(open_threads.items()):
        if key not in current:
            _resolve_thread(root, thread_id, sha)
    fresh = [(f, p, n) for f, p, n in inline if finding_key(f) not in open_threads]
    if fresh or outside:
        verdict = payload.get("status", "unknown")
        note = f"Review verdict: {verdict}. {str(payload.get('summary', '')).strip()}"
        review: dict[str, object] = {
            "event": "COMMENT",
            "body": _review_body(note, outside, []),
            "comments": [
                {"path": p, "line": n, "side": "RIGHT", "body": comment_body(f)}
                for f, p, n in fresh
            ],
        }
        if sha:
            review["commit_id"] = sha
        endpoint = f"repos/{{owner}}/{{repo}}/pulls/{number}/reviews"
        args = ["api", "--method", "POST", endpoint, "--input", "-"]
        posted = _gh_json(root, args, input_text=json.dumps(review))
        if posted is None and fresh:
            # One bad comment sinks the whole review, so say it all in the body instead.
            review.update(
                comments=[],
                body=_review_body(note, outside, [format_finding(f) for f, _p, _n in fresh]),
            )
            posted = _gh_json(root, args, input_text=json.dumps(review))
        if isinstance(posted, dict) and posted.get("html_url"):
            review_url = str(posted["html_url"])
    result = downgrade(payload, outside)
    return {**result, "review_url": review_url} if review_url else result
