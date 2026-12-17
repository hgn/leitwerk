"""Pilot exit gate: the big full review that must pass before phase maintain.

The result lives in a GitHub tracking issue as a comment with a machine-readable marker line.
`leitwerk phase maintain` accepts only a marker with verdict ok for the current origin/main SHA.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from leitwerk.github import _run_gh, ensure_label, format_finding

PILOT_EXIT_LABEL = "pilot-exit"
ACCEPTED_LABEL = "accepted"
DEFERRED_LABEL = "deferred"
TRACKING_TITLE = "[GATE] Pilot exit review"
FOLLOWUPS_TITLE = "[DEFECT] Pilot exit follow-ups"
MARKER_RE = re.compile(
    r"<!-- leitwerk:pilot-exit sha=([0-9a-f]{40}) verdict=(ok|changes_requested) -->"
)
# Anonymous commenters must not be able to forge a passing marker.
TRUSTED_ASSOCIATIONS = frozenset({"OWNER", "MEMBER", "COLLABORATOR"})
_BODY_CAP = 1500
_PROMPT_SLICES_CAP = 30_000


@dataclass
class Preconditions:
    open_slices: list[tuple[str, str]] = field(default_factory=list)
    open_deferred: list[tuple[str, str]] = field(default_factory=list)
    accepted: list[tuple[str, str]] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.open_slices and not self.open_deferred

    def missing(self) -> list[str]:
        out = [
            f"Feature slice #{n} is still open: {title}. Close it." for n, title in self.open_slices
        ]
        out.extend(
            f"Issue #{n} is labeled `deferred`: {title}. Close it, or relabel it `accepted` "
            "once a human accepts the risk."
            for n, title in self.open_deferred
        )
        return out


def _gh_rows(root: Path, args: list[str]) -> list[dict[str, Any]]:
    res = _run_gh(args, cwd=root)
    if not res.ok:
        raise RuntimeError(f"gh {' '.join(args[:2])} failed: {res.stderr.strip()}")
    rows = json.loads(res.stdout or "[]")
    return [r for r in rows if isinstance(r, dict)]


def _issues(
    root: Path, state: str, label: str, fields: str = "number,title"
) -> list[dict[str, Any]]:
    return _gh_rows(
        root,
        ["issue", "list", "--state", state, "--label", label, "--json", fields, "--limit", "200"],
    )


def _pairs(rows: list[dict[str, Any]]) -> list[tuple[str, str]]:
    return [(str(r["number"]), str(r["title"])) for r in rows]


def check_preconditions(root: Path) -> Preconditions:
    """Open slices and open `deferred` issues block the exit. `accepted` issues are listed."""
    return Preconditions(
        open_slices=_pairs(_issues(root, "open", "type:slice")),
        open_deferred=_pairs(_issues(root, "open", DEFERRED_LABEL)),
        accepted=_pairs(_issues(root, "open", ACCEPTED_LABEL)),
    )


def parse_marker(text: str) -> tuple[str, str] | None:
    """Last marker in one text as (sha, verdict)."""
    found = MARKER_RE.findall(text)
    return found[-1] if found else None


def latest_marker(comments: list[dict[str, Any]]) -> tuple[str, str] | None:
    """Latest marker among trusted comments, oldest first as the API returns them."""
    result = None
    for comment in comments:
        if str(comment.get("authorAssociation", "")) not in TRUSTED_ASSOCIATIONS:
            continue
        marker = parse_marker(str(comment.get("body", "")))
        if marker is not None:
            result = marker
    return result


def find_tracking_issue(root: Path) -> str | None:
    rows = _issues(root, "all", PILOT_EXIT_LABEL, "number,title,state")
    matches = [r for r in rows if r.get("title") == TRACKING_TITLE]
    matches.sort(key=lambda r: (r.get("state") != "OPEN", int(r["number"])))
    return str(matches[0]["number"]) if matches else None


def recorded_marker(root: Path) -> tuple[str, str] | None:
    number = find_tracking_issue(root)
    if number is None:
        return None
    res = _run_gh(["issue", "view", number, "--json", "comments"], cwd=root)
    if not res.ok:
        raise RuntimeError(f"gh issue view #{number} failed: {res.stderr.strip()}")
    return latest_marker(json.loads(res.stdout or "{}").get("comments", []))


def origin_main_sha(root: Path, *, fetch: bool = True) -> str | None:
    """Full SHA of origin/main after a best-effort fetch, so a stale ref cannot pass the gate."""
    env = {**os.environ, "LC_ALL": "C"}
    if fetch:
        subprocess.run(
            ["git", "-C", str(root), "fetch", "--quiet", "origin", "main"],
            capture_output=True,
            check=False,
            env=env,
        )
    proc = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "origin/main"],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    sha = proc.stdout.strip()
    return sha if proc.returncode == 0 and re.fullmatch(r"[0-9a-f]{40}", sha) else None


def maintain_blockers(root: Path) -> list[str]:
    """Reasons that forbid `leitwerk phase maintain`. Empty when the gate is passed."""
    problems = check_preconditions(root).missing()
    sha = origin_main_sha(root)
    marker = recorded_marker(root)
    if sha is None:
        problems.append("Cannot resolve origin/main with git rev-parse.")
    if marker is None:
        problems.append(f"No pilot exit review is recorded in the issue `{TRACKING_TITLE}`.")
    elif marker[1] != "ok":
        problems.append(f"The latest pilot exit review ({marker[0][:12]}) did not pass.")
    elif sha is not None and marker[0] != sha:
        problems.append(
            f"The passed pilot exit review is for {marker[0][:12]}, but origin/main is {sha[:12]}."
        )
    return problems


def gate_state_lines(root: Path) -> list[str]:
    """Short gate state for status and dashboard. Never raises: GitHub trouble is one line."""
    try:
        pre = check_preconditions(root)
        marker = recorded_marker(root)
    except (RuntimeError, ValueError, OSError) as exc:
        return [
            f"Pilot exit gate state unavailable: {str(exc).splitlines()[0] if str(exc) else exc}"
        ]
    sha = origin_main_sha(root, fetch=False)
    if marker is None:
        last = "no review recorded yet"
    elif marker[0] != sha:
        last = f"{marker[1]} for {marker[0][:12]} (stale, main moved on)"
    else:
        last = f"{marker[1]} for {marker[0][:12]} (current main)"
    return [
        f"Open feature slices: {len(pre.open_slices)}",
        f"Open deferred issues: {len(pre.open_deferred)} (accepted risks: {len(pre.accepted)})",
        f"Last pilot exit review: {last}",
    ]


def acceptance_criteria_block(root: Path) -> str:
    """Closed slices with their issue text, capped so the prompt stays small."""
    rows = _gh_rows(
        root,
        [
            "issue",
            "list",
            "--state",
            "closed",
            "--label",
            "type:slice",
            "--json",
            "number,title,body",
            "--limit",
            "200",
        ],
    )
    parts: list[str] = []
    used = 0
    for row in sorted(rows, key=lambda r: int(r["number"])):
        body = " ".join(str(row.get("body") or "").split())[:_BODY_CAP]
        part = f"- #{row['number']} {row['title']}: {body}"
        if used + len(part) > _PROMPT_SLICES_CAP:
            parts.append("- (more closed slices omitted; read the requirements instead)")
            break
        parts.append(part)
        used += len(part)
    return "\n".join(parts) or "- (no closed slices found)"


def review_prompt(slices_block: str, evidence: list[str]) -> str:
    return (
        "Pilot exit review of the full codebase at the HEAD of main. Follow the skill "
        "review-pilot-exit and rule 04-review-depth.md at full depth (phase maintain rules, "
        "no delta review). Check each shortcut marker in the host evidence.\n\n"
        "Closed feature slices with their acceptance criteria:\n"
        f"{slices_block}\n\nHost evidence:\n" + "\n".join(evidence)
    )


def _findings(payload: dict[str, object]) -> list[dict[str, Any]]:
    raw = payload.get("findings")
    return [f for f in raw if isinstance(f, dict)] if isinstance(raw, list) else []


def verdict_of(payload: dict[str, object]) -> str:
    has_blocker = any(f.get("severity") == "blocker" for f in _findings(payload))
    approved = (
        payload.get("status") == "ok"
        and payload.get("stage1_spec_ok") is True
        and payload.get("stage2_quality_ok") is True
    )
    return "ok" if approved and not has_blocker else "changes_requested"


_PILOT_EXIT_EXPLAINER = (
    "The pilot exit is the full review of the whole codebase that must pass before the project "
    "moves from phase `develop` to phase `maintain`."
)


def _file_issue(root: Path, existing: dict[str, str], title: str, body: str) -> str:
    """Create the issue, or comment on the open one with the same title (reruns, no duplicates)."""
    number = existing.get(title)
    if number is not None:
        res = _run_gh(["issue", "comment", number, "--body", body], cwd=root)
    else:
        res = _run_gh(
            [
                "issue",
                "create",
                "--title",
                title,
                "--label",
                PILOT_EXIT_LABEL,
                "--label",
                "type:defect",
                "--body",
                body,
            ],
            cwd=root,
        )
        number = res.stdout.strip().rsplit("/", 1)[-1]
    if not res.ok:
        raise RuntimeError(f"filing '{title}' failed: {res.stderr.strip()}")
    return f"#{number}"


def file_findings(root: Path, sha: str, payload: dict[str, object]) -> list[str]:
    """One issue per blocker, one issue for all majors and minors. Returns the issue refs."""
    findings = _findings(payload)
    if not findings:
        return []
    ensure_label(root, PILOT_EXIT_LABEL)
    existing = {str(r["title"]): str(r["number"]) for r in _issues(root, "open", PILOT_EXIT_LABEL)}
    refs = []
    for finding in (f for f in findings if f.get("severity") == "blocker"):
        title = f"[DEFECT] Pilot exit: {finding.get('id', '?')}"
        body = (
            f"This is a blocker from the pilot exit review of `{sha}`. {_PILOT_EXIT_EXPLAINER} "
            "A blocker must be fixed before the switch.\n\n" + format_finding(finding)
        )
        refs.append(_file_issue(root, existing, title, body))
    others = [f for f in findings if f.get("severity") != "blocker"]
    if others:
        listed = "\n".join(format_finding(f) for f in others)
        body = (
            f"These are major and minor findings from the pilot exit review of `{sha}`. "
            f"{_PILOT_EXIT_EXPLAINER} They do not block the switch, but a human should decide "
            f"which to fix.\n\n{listed}"
        )
        refs.append(_file_issue(root, existing, FOLLOWUPS_TITLE, body))
    return refs


def record_result(
    root: Path,
    sha: str,
    verdict: str,
    payload: dict[str, object],
    refs: list[str],
    accepted: list[tuple[str, str]],
    ledger: list[str] | None = None,
) -> str:
    """Comment marker and summary on the tracking issue (created if missing). Returns its number."""
    ensure_label(root, PILOT_EXIT_LABEL)
    number = find_tracking_issue(root)
    if number is None:
        res = _run_gh(
            [
                "issue",
                "create",
                "--title",
                TRACKING_TITLE,
                "--label",
                PILOT_EXIT_LABEL,
                "--body",
                "Tracks the big full review that gates the switch from phase `develop` to "
                "`maintain`. Each run adds a comment. Do not edit the marker lines.",
            ],
            cwd=root,
        )
        if not res.ok:
            raise RuntimeError(f"creating '{TRACKING_TITLE}' failed: {res.stderr.strip()}")
        number = res.stdout.strip().rsplit("/", 1)[-1]
    lines = [
        f"<!-- leitwerk:pilot-exit sha={sha} verdict={verdict} -->",
        f"Pilot exit review of `{sha}`: **{verdict}**",
        "",
        str(payload.get("summary", "")).strip(),
        "",
        f"Findings: {len(_findings(payload))}. Filed: {', '.join(refs) or 'none'}.",
    ]
    if accepted:
        lines.append("Accepted risks: " + ", ".join(f"#{n} {t}" for n, t in accepted))
    if ledger:
        lines.extend(["", *ledger])
    res = _run_gh(["issue", "comment", number, "--body", "\n".join(lines)], cwd=root)
    if not res.ok:
        raise RuntimeError(f"commenting on #{number} failed: {res.stderr.strip()}")
    return number
