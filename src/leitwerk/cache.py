from __future__ import annotations

import hashlib
import os
import subprocess
from pathlib import Path


def cache_dir() -> Path:
    xdg = Path(os.environ.get("XDG_CACHE_HOME", ""))
    return (xdg if xdg.is_absolute() else Path.home() / ".cache") / "leitwerk"


def worktree_base_dir() -> Path:
    override = os.environ.get("LEITWERK_WORKTREE_DIR")
    base = Path(override).expanduser().resolve() if override else cache_dir() / "worktrees"
    base.mkdir(mode=0o700, parents=True, exist_ok=True)
    return base


def cargo_target_dir(repo_root: Path) -> Path:
    # Linked worktrees share the common Git directory, even when their paths are temporary.
    result = subprocess.run(
        ["git", "-C", str(repo_root), "rev-parse", "--path-format=absolute", "--git-common-dir"],
        capture_output=True,
        text=True,
        check=False,
    )
    identity = Path(result.stdout.rstrip("\n")) if result.returncode == 0 else repo_root
    key = hashlib.sha256(os.fsencode(identity.resolve())).hexdigest()
    target = cache_dir() / "cargo-target" / key
    target.mkdir(mode=0o700, parents=True, exist_ok=True)
    return target
