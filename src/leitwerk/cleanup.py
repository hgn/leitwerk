"""Remove the ticket worktrees Leitwerk created once their pull request is merged or closed.

Only worktrees that git lists for this repository, that sit in the worktree base (or the old
cache location, before 0.26.0) and that carry the `leitwerk-ticket-` or `leitwerk-task-`
name Leitwerk gave them are looked at. Anything else is never touched.
"""

from __future__ import annotations

import fcntl
import json
import re
import subprocess
import sys
from pathlib import Path

from leitwerk.cache import legacy_worktree_base, worktree_base_path
from leitwerk.github import _run_gh

_NAME = re.compile(r"^leitwerk-(?:ticket|task)-(?P<number>.+)-[^-]+$")


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(root), *args],
        capture_output=True,
        text=True,
        errors="surrogateescape",
        check=False,
    )


def _listed_worktrees(root: Path) -> list[tuple[Path, str]]:
    """(path, branch) of every linked worktree of the repository; branch is empty if detached."""
    out = _git(root, "worktree", "list", "--porcelain", "-z").stdout
    found = []
    for entry in out.split("\0\0"):
        first, *fields = entry.split("\0")
        if not first.startswith("worktree "):
            continue
        branch = next(
            (f.removeprefix("branch refs/heads/") for f in fields if f.startswith("branch ")), ""
        )
        found.append((Path(first.removeprefix("worktree ")), branch))
    return found[1:]  # the first entry is the main checkout


def _pr_states(root: Path, branches: list[str]) -> list[str] | None:
    """States of all pull requests of these branches, or None when GitHub does not answer."""
    states: list[str] = []
    for branch in branches:
        res = _run_gh(
            ["pr", "list", "--head", branch, "--state", "all", "--json", "state", "--limit", "20"],
            cwd=root,
        )
        if not res.ok:
            return None
        states += [str(row.get("state", "")) for row in json.loads(res.stdout or "[]")]
    return states


def _lock_path(root: Path, number: str) -> Path:
    common = _git(root, "rev-parse", "--path-format=absolute", "--git-common-dir").stdout.strip()
    return Path(common) / "leitwerk-locks" / f"gh-{number.replace('/', '%2F')}.lock"


def remove_finished_worktrees(root: Path, *, keep: Path | None = None) -> list[Path]:
    """Remove worktrees whose pull request is merged or closed; return the removed paths.

    A worktree stays when its ticket lock is held, when it is `keep` (the one the command
    runs in), when no pull request exists yet, or when git refuses to remove it. Each failure
    prints one warning.
    """
    bases = {worktree_base_path(root), legacy_worktree_base().resolve()}
    keep_path = keep.resolve() if keep is not None else None
    removed: list[Path] = []
    for path, branch in _listed_worktrees(root):
        match = _NAME.match(path.name)
        if match is None or path.resolve().parent not in bases or path.resolve() == keep_path:
            continue
        number = match.group("number")
        branches = [branch] if branch else [f"ticket/gh-{number}", f"task/gh-{number}"]
        states = _pr_states(root, branches)
        if states is None:
            print("WARNING: cannot ask GitHub about old worktrees, keeping them", file=sys.stderr)
            break
        if not states or "OPEN" in states:
            continue
        lock = _lock_path(root, number)
        lock.parent.mkdir(parents=True, exist_ok=True)
        with lock.open("a+", encoding="utf-8") as handle:
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                continue
            try:
                result = _git(root, "worktree", "remove", str(path))
            finally:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        if result.returncode:
            print(
                f"WARNING: keeping finished worktree {path}: {result.stderr.strip()}",
                file=sys.stderr,
            )
            continue
        print(f"Removed finished worktree {path}", file=sys.stderr)
        removed.append(path)
    if removed:
        _git(root, "worktree", "prune")
    return removed
