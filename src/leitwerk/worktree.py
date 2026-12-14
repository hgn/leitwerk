"""Per-ticket git worktree for every runtime: the main checkout is never switched.

The worktree continues from the ticket branch (local, else origin) and otherwise starts at
origin/main, so a stopped run resumes and tickets can run in parallel.
"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from leitwerk.autopilot import _refresh_base_ref
from leitwerk.cache import worktree_base_dir
from leitwerk.config import factory_state_dir
from leitwerk.modelprofile import local_path
from leitwerk.podman import (
    checkout_ticket_worktree,
    cleanup_ticket_worktree,
    finish_ticket_worktree,
)


class WorktreeError(RuntimeError):
    """The ticket worktree could not be created."""


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, text=True, check=False
    )


def _is_linked_worktree(root: Path) -> bool:
    git_dir = _git(root, "rev-parse", "--path-format=absolute", "--git-dir").stdout.strip()
    common = _git(root, "rev-parse", "--path-format=absolute", "--git-common-dir").stdout.strip()
    return bool(git_dir) and git_dir != common


@contextmanager
def ticket_worktree(repo_root: Path, issue: str, *, require_branch: bool = False) -> Iterator[Path]:
    """Yield the directory a ticket runs in.

    Runs in place when repo_root already is a linked worktree (fly) or has no commit to branch
    off. Otherwise it creates a worktree, copies the git-ignored local.toml into it and removes
    it on success. `require_branch` refuses a ticket that has no branch yet.
    """
    if (
        _is_linked_worktree(repo_root)
        or _git(repo_root, "rev-parse", "--verify", "-q", "HEAD").returncode
    ):
        yield repo_root
        return
    try:
        wt_dir = checkout_ticket_worktree(repo_root, issue, base_ref=_refresh_base_ref(repo_root))
    except RuntimeError as exc:
        raise WorktreeError(str(exc)) from None
    if require_branch and _git(wt_dir, "symbolic-ref", "--quiet", "HEAD").returncode != 0:
        cleanup_ticket_worktree(repo_root, wt_dir, force=True)
        raise WorktreeError(f"ticket branch ticket/gh-{issue} does not exist locally or on origin.")
    succeeded = False
    try:
        with _worktree_profile(repo_root, wt_dir):
            yield wt_dir
        succeeded = True
    finally:
        finish_ticket_worktree(repo_root, wt_dir, succeeded=succeeded)


@contextmanager
def committed_worktree(repo_root: Path, sha: str, *, prefix: str) -> Iterator[Path]:
    with tempfile.TemporaryDirectory(prefix=prefix, dir=worktree_base_dir()) as temp_dir:
        wt_dir = Path(temp_dir) / "worktree"
        result = _git(repo_root, "worktree", "add", "--detach", str(wt_dir), sha)
        if result.returncode:
            raise WorktreeError(f"Cannot check out {sha}: {result.stderr.strip()}")
        try:
            yield wt_dir
        finally:
            cleanup_ticket_worktree(repo_root, wt_dir, force=True)


@contextmanager
def review_worktree(repo_root: Path, branch: str, sha: str) -> Iterator[Path]:
    """Review the published commit without advancing the ticket branch or merging main."""
    if _git(repo_root, "cat-file", "-e", f"{sha}^{{commit}}").returncode:
        result = _git(repo_root, "fetch", "--quiet", "origin", branch)
        if result.returncode:
            raise WorktreeError(f"Cannot fetch {branch} for review: {result.stderr.strip()}")
    with (
        committed_worktree(repo_root, sha, prefix="leitwerk-review-") as wt_dir,
        _worktree_profile(repo_root, wt_dir),
    ):
        yield wt_dir


@contextmanager
def _worktree_profile(repo_root: Path, wt_dir: Path) -> Iterator[None]:
    src, dst = local_path(factory_state_dir(repo_root)), local_path(factory_state_dir(wt_dir))
    if src.is_file():
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
    try:
        yield
    finally:
        # An automatic model profile switch writes local.toml; keep it for the next run.
        if dst.is_file() and (not src.is_file() or dst.read_bytes() != src.read_bytes()):
            shutil.copy2(dst, src)
