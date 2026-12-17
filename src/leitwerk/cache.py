from __future__ import annotations

import os
import subprocess
from pathlib import Path

CACHE_MOUNT_ROOT = "/leitwerk-cache"


def cache_dir() -> Path:
    xdg = Path(os.environ.get("XDG_CACHE_HOME", ""))
    return (xdg if xdg.is_absolute() else Path.home() / ".cache") / "leitwerk"


def legacy_worktree_base() -> Path:
    """Where ticket worktrees lived before they moved next to the project."""
    return cache_dir() / "worktrees"


def main_checkout(repo_root: Path) -> Path:
    """The main checkout of the repository, also when `repo_root` is a linked worktree."""
    result = subprocess.run(
        ["git", "-C", str(repo_root), "rev-parse", "--path-format=absolute", "--git-common-dir"],
        capture_output=True,
        text=True,
        check=False,
    )
    common = Path(result.stdout.rstrip("\n")) if result.returncode == 0 else None
    if common is not None and common.name == ".git":
        return common.parent
    return repo_root.resolve()


def worktree_base_path(repo_root: Path) -> Path:
    """`<parent of the main checkout>/<repo name>-worktrees`, or LEITWERK_WORKTREE_DIR."""
    override = os.environ.get("LEITWERK_WORKTREE_DIR")
    if override:
        return Path(override).expanduser().resolve()
    main = main_checkout(repo_root)
    return main.parent / f"{main.name}-worktrees"


def worktree_base_dir(repo_root: Path) -> Path:
    base = worktree_base_path(repo_root)
    base.mkdir(mode=0o700, parents=True, exist_ok=True)
    return base


def cache_mounts(repo_root: Path, env: dict[str, str], backend: str) -> list[tuple[str, Path, str]]:
    """The project-local build caches a sandbox gets: (env var, host dir, path in the sandbox).

    `env` maps a variable to a directory relative to the main checkout. Each backend gets its
    own subdirectory, because the toolchain inside a container and the one on the host differ.
    """
    if not env:
        return []
    main = main_checkout(repo_root)
    mounts = []
    for name, rel in sorted(env.items()):
        host = main / rel / backend
        host.mkdir(mode=0o700, parents=True, exist_ok=True)
        mounts.append((name, host, f"{CACHE_MOUNT_ROOT}/{name}"))
    return mounts
