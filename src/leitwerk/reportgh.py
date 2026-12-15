"""GitHub side of the PR report and the nightly security scan, all through the gh CLI.

The sticky PR comment and the advisory issue are found by a hidden marker, so repeated runs
update one object in place and never stack new ones.
"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
from pathlib import Path

from leitwerk.github import _run_gh, ensure_label

PR_MARKER = "<!-- leitwerk:pr-report -->"
ADVISORY_MARKER = "<!-- leitwerk:security-advisories -->"
REPORT_ARTIFACT = "leitwerk-report"
# GitHub rejects comment bodies above 65536 characters.
MAX_BODY = 60000
MAX_TAIL_LINES = 60
MAX_TAIL_CHARS = 8000


def with_marker(marker: str, text: str) -> str:
    body = f"{marker}\n{text}"
    if len(body) > MAX_BODY:
        body = body[:MAX_BODY] + "\n\n_Truncated._\n"
    return body


def upsert_pr_comment(repo_root: Path, pr_number: str, markdown: str) -> str:
    """Create the report comment or update the existing one; returns "created" or "updated"."""
    listing = _run_gh(
        [
            "api",
            "--paginate",
            f"repos/{{owner}}/{{repo}}/issues/{pr_number}/comments",
            "--jq",
            f'.[] | select(.body | contains("{PR_MARKER}")) | .id',
        ],
        cwd=repo_root,
    )
    if not listing.ok:
        msg = f"cannot list comments of PR #{pr_number}: {listing.stderr.strip()}"
        raise RuntimeError(msg)
    ids = [line.strip() for line in listing.stdout.splitlines() if line.strip()]
    payload = json.dumps({"body": with_marker(PR_MARKER, markdown)})
    if ids:
        args = ["api", "--method", "PATCH", f"repos/{{owner}}/{{repo}}/issues/comments/{ids[0]}"]
        action = "updated"
    else:
        args = ["api", "--method", "POST", f"repos/{{owner}}/{{repo}}/issues/{pr_number}/comments"]
        action = "created"
    res = _run_gh([*args, "--input", "-"], cwd=repo_root, input_text=payload)
    if not res.ok:
        msg = f"cannot write the report comment on PR #{pr_number}: {res.stderr.strip()}"
        raise RuntimeError(msg)
    return action


def fetch_baseline(repo_root: Path, out_file: Path, branch: str = "main") -> bool:
    """Copy report.json of the newest unexpired artifact built on `branch` to out_file.

    Returns False when there is none, which is normal for the first run of a project.
    """
    jq = (
        "[.artifacts[] | select(.expired == false)"
        f' | select(.workflow_run.head_branch == "{branch}")]'
        " | .[0].workflow_run.id // empty"
    )
    listing = _run_gh(
        [
            "api",
            f"repos/{{owner}}/{{repo}}/actions/artifacts?name={REPORT_ARTIFACT}&per_page=50",
            "--jq",
            jq,
        ],
        cwd=repo_root,
    )
    run_id = listing.stdout.strip()
    if not listing.ok or not run_id:
        return False
    with tempfile.TemporaryDirectory() as tmp:
        res = _run_gh(["run", "download", run_id, "-n", REPORT_ARTIFACT, "-D", tmp], cwd=repo_root)
        found = Path(tmp) / "report.json"
        if not res.ok or not found.is_file():
            return False
        out_file.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(found, out_file)
    return True


def tail_excerpt(output: str) -> str:
    lines = output.strip().splitlines()[-MAX_TAIL_LINES:]
    return "\n".join(lines)[-MAX_TAIL_CHARS:]


def advisory_issue_body(output: str) -> str:
    server = os.environ.get("GITHUB_SERVER_URL", "https://github.com")
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    run_id = os.environ.get("GITHUB_RUN_ID", "")
    run = f"{server}/{repo}/actions/runs/{run_id}" if repo and run_id else "unknown run"
    tail = tail_excerpt(output) or "(no output)"
    fence = "~~~~" if "```" in tail else "```"
    return (
        "The nightly advisory command exited non-zero. It is a finding until a human has "
        "looked at it. This issue is updated by each failing nightly run and never closed "
        "automatically.\n\n"
        f"Latest run: {run}\n\n"
        f"Output tail:\n\n{fence}\n{tail}\n{fence}\n"
    )


def upsert_advisory_issue(repo_root: Path, output: str) -> tuple[str, str]:
    """Open or update the single `security` issue; returns (action, issue number)."""
    ensure_label(repo_root, "security")
    listing = _run_gh(
        [
            "issue",
            "list",
            "--label",
            "security",
            "--state",
            "open",
            "--limit",
            "100",
            "--json",
            "number,body",
        ],
        cwd=repo_root,
    )
    if not listing.ok:
        msg = f"cannot list security issues: {listing.stderr.strip()}"
        raise RuntimeError(msg)
    existing = sorted(
        int(item["number"])
        for item in json.loads(listing.stdout or "[]")
        if ADVISORY_MARKER in (item.get("body") or "")
    )
    body = with_marker(ADVISORY_MARKER, advisory_issue_body(output))
    if existing:
        number = str(existing[0])
        res = _run_gh(["issue", "edit", number, "--body-file", "-"], cwd=repo_root, input_text=body)
        action = "updated"
    else:
        res = _run_gh(
            [
                "issue",
                "create",
                "--title",
                "Security advisories found by the nightly scan",
                "--label",
                "security",
                "--body-file",
                "-",
            ],
            cwd=repo_root,
            input_text=body,
        )
        number = res.stdout.strip().rsplit("/", 1)[-1]
        action = "created"
    if not res.ok:
        msg = f"cannot write the security issue: {res.stderr.strip()}"
        raise RuntimeError(msg)
    return action, number
