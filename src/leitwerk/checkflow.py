"""Plumbing both phase checks share: a scratch checkout of main, findings as issues, the PR."""

from __future__ import annotations

import json
import subprocess
import tempfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from leitwerk.cache import worktree_base_dir
from leitwerk.gitcommit import git_commit, off_hours_enabled
from leitwerk.github import _run_gh, ensure_label
from leitwerk.podman import cleanup_ticket_worktree
from leitwerk.worktree import _worktree_profile

CONCEPT_LABEL = "concept-check"
QUALITY_LABEL = "quality"

# One structured answer of a role: (root, role, skill, prompt) -> payload.
RoleRunner = Callable[[Path, str, str, str], dict[str, Any]]


_ISSUE_LIST = ("issue", "list", "--state", "open", "--label")


class CheckError(RuntimeError):
    """A phase check cannot finish; the message says what to do. The command exits 1."""


class CheckPauseError(CheckError):
    """A role hit a quota or auth pause. `code` is the exit code (3 quota, 4 auth)."""

    def __init__(self, message: str, code: int) -> None:
        super().__init__(message)
        self.code = code


@dataclass
class CheckResult:
    """What a phase check tells the switch command."""

    passed: bool
    lines: list[str] = field(default_factory=list)
    exit_code: int = 0


def git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(cwd), *args], capture_output=True, text=True, check=False
    )


def sync_main(root: Path) -> str:
    """Fetch origin/main and return its SHA, so a check never rests on a stale ref."""
    if git(root, "fetch", "--quiet", "origin", "main").returncode != 0:
        raise CheckError("cannot fetch origin/main; the phase check needs the current main")
    done = git(root, "rev-parse", "--verify", "origin/main")
    if done.returncode != 0:
        raise CheckError("origin/main does not exist")
    return done.stdout.strip()


def open_check_pr(root: Path, kind: str) -> tuple[str, str] | None:
    """(number, url) of an open `phase/<kind>-...` pull request, or None."""
    res = _run_gh(
        ["pr", "list", "--state", "open", "--json", "number,url,headRefName", "--limit", "100"],
        cwd=root,
    )
    if not res.ok:
        raise CheckError(f"cannot list pull requests: {res.stderr.strip()}")
    for row in json.loads(res.stdout or "[]"):
        if str(row.get("headRefName", "")).startswith(f"phase/{kind}-"):
            return str(row["number"]), str(row["url"])
    return None


@contextmanager
def check_worktree(root: Path, kind: str) -> Iterator[tuple[Path, str]]:
    """A scratch checkout of origin/main on a new branch `phase/<kind>-<stamp>`.

    The check reads and writes there, so the checkout of the human stays untouched.
    """
    sync_main(root)
    branch = f"phase/{kind}-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
    with tempfile.TemporaryDirectory(
        prefix=f"leitwerk-{kind}-", dir=worktree_base_dir(root)
    ) as tmp:
        wt = Path(tmp) / "worktree"
        done = git(root, "worktree", "add", "--no-track", "-b", branch, str(wt), "origin/main")
        if done.returncode != 0:
            raise CheckError(f"cannot create the check worktree: {done.stderr.strip()}")
        try:
            with _worktree_profile(root, wt):
                yield wt, branch
        finally:
            cleanup_ticket_worktree(root, wt, force=True)
            git(root, "branch", "-D", branch)


def file_issues(root: Path, label: str, items: list[tuple[str, str]]) -> list[str]:
    """One issue per (title, body); an open issue with the same title gets a comment instead."""
    if not items:
        return []
    ensure_label(root, label)
    listed = _run_gh(
        [*_ISSUE_LIST, label, "--limit", "200", "--json", "number,title"],
        cwd=root,
    )
    if not listed.ok:
        raise CheckError(f"cannot list issues: {listed.stderr.strip()}")
    open_titles = {str(r["title"]): str(r["number"]) for r in json.loads(listed.stdout or "[]")}
    refs: list[str] = []
    for title, body in items:
        number = open_titles.get(title)
        if number is not None:
            res = _run_gh(["issue", "comment", number, "--body", body], cwd=root)
        else:
            args = ["issue", "create", "--title", title, "--label", label]
            if label == QUALITY_LABEL:
                ensure_label(root, "type:defect")
                args += ["--label", "type:defect"]
            res = _run_gh([*args, "--body", body], cwd=root)
            number = res.stdout.strip().rsplit("/", 1)[-1]
        if not res.ok:
            raise CheckError(f"filing '{title}' failed: {res.stderr.strip()}")
        open_titles[title] = number  # the same finding twice in one run stays one issue
        if f"#{number}" not in refs:
            refs.append(f"#{number}")
    return refs


def open_issues(root: Path, label: str) -> list[tuple[str, str]]:
    """Open issues with the label as (number, title) pairs."""
    res = _run_gh(
        [*_ISSUE_LIST, label, "--limit", "200", "--json", "number,title"],
        cwd=root,
    )
    if not res.ok:
        raise CheckError(f"cannot list issues: {res.stderr.strip()}")
    return [(str(r["number"]), str(r["title"])) for r in json.loads(res.stdout or "[]")]


def publish(
    root: Path,
    wt: Path,
    branch: str,
    *,
    subject: str,
    commit_body: str,
    pr_body: str,
    draft: bool = False,
) -> str:
    """Commit everything in the check worktree, push the branch and open the PR. Returns its URL."""
    git(wt, "add", "-A")
    if git(wt, "diff", "--cached", "--quiet").returncode == 0:
        raise CheckError("the check changed nothing, so there is nothing to record")
    try:
        git_commit(wt, ["-s", "-m", subject, "-m", commit_body], off_hours=off_hours_enabled(root))
    except subprocess.CalledProcessError as exc:
        raise CheckError(f"git commit failed: {exc.stderr.strip()}") from None
    pushed = git(wt, "push", "origin", f"{branch}:refs/heads/{branch}")
    if pushed.returncode != 0:
        raise CheckError(f"git push failed: {pushed.stderr.strip()}")
    args = ["pr", "create", "--head", branch, "--base", "main", "--title", subject]
    res = _run_gh([*args, *(["--draft"] if draft else []), "--body", pr_body], cwd=root)
    if not res.ok:
        raise CheckError(f"gh pr create failed: {res.stderr.strip()}")
    return res.stdout.strip()


def pr_number(url: str) -> str:
    return url.rstrip("/").rsplit("/", 1)[-1]
