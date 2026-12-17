"""Upgrade to 0.26.0: make the old implicit Rust build cache explicit in implementation.toml.

Before 0.26.0 Leitwerk knew Rust: it kept a Cargo target directory in the user cache and bound
the host rustup toolchain into the bwrap sandbox. Both are configuration now. This is the only
place that still knows about Rust, so that the effective behaviour of an existing Rust project
does not change on upgrade.
"""

from __future__ import annotations

import hashlib
import os
import subprocess
import tomllib
from pathlib import Path

from leitwerk.cache import cache_dir
from leitwerk.config import factory_state_dir, load_implementation_profile

CACHE_SECTION = '[cache]\nenv = { CARGO_TARGET_DIR = ".cache/cargo-target" }\n'
RUNTIME_SECTION = """[runtime]
bwrap_binds = ["~/.rustup", "~/.cargo/bin"]
bwrap_rw_binds = ["~/.cargo/registry", "~/.cargo/git"]
path_prepend = ["~/.cargo/bin"]
env = { RUSTUP_HOME = "~/.rustup" }
"""
_SKIP_DIRS = {"target", "node_modules", ".git", ".venv"}


def is_rust_project(root: Path) -> bool:
    """A command that runs cargo, or a Cargo.toml somewhere under implementation/."""
    profile = load_implementation_profile(root)
    for stage in (
        "setup",
        "lint",
        "build",
        "unit_test",
        "component_test",
        "holdout_test",
        "format",
    ):
        if any(Path(argv[0]).name == "cargo" for argv in profile.commands.steps(stage)):
            return True
    impl = root / "implementation"
    if not impl.is_dir():
        return False
    for _current, dirs, files in os.walk(impl):
        dirs[:] = [d for d in dirs if d not in _SKIP_DIRS]
        if "Cargo.toml" in files:
            return True
    return False


def old_cache_dir(root: Path) -> Path:
    """The per-project directory of the old user cache. Computed, never created."""
    result = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "--path-format=absolute", "--git-common-dir"],
        capture_output=True,
        text=True,
        check=False,
    )
    identity = Path(result.stdout.rstrip("\n")) if result.returncode == 0 else root
    return (
        cache_dir() / "cargo-target" / hashlib.sha256(os.fsencode(identity.resolve())).hexdigest()
    )


def _tree_size(path: Path) -> int:
    total = 0
    for current, _dirs, files in os.walk(path):
        for name in files:
            try:
                total += (Path(current) / name).lstat().st_size
            except OSError:
                continue
    return total


def format_size(size: float) -> str:
    for unit in ("B", "KiB", "MiB", "GiB"):
        if size < 1024 or unit == "GiB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    raise AssertionError("unreachable")


def migrate_build_cache(root: Path) -> list[str]:
    """Append `[cache]` and `[runtime]` to implementation.toml of a Rust project, once.

    The file is project-owned: only missing sections are appended, every other byte stays.
    Returns the notes for the upgrade report (empty when nothing was done).
    """
    path = factory_state_dir(root) / "config/implementation.toml"
    if not path.is_file():
        return []
    raw = path.read_bytes()
    try:
        present = tomllib.loads(raw.decode("utf-8"))
        missing = [
            (name, text)
            for name, text in (("cache", CACHE_SECTION), ("runtime", RUNTIME_SECTION))
            if name not in present
        ]
        if not missing or not is_rust_project(root):
            return []
    except ValueError as exc:  # TOML or schema error: leave the file alone
        return [f"implementation.toml unreadable, build cache migration skipped: {exc}"]
    addition = "".join(f"\n{text}" for _name, text in missing).encode("utf-8")
    sep = b"" if raw.endswith(b"\n") or not raw else b"\n"
    path.write_bytes(raw + sep + addition)
    names = " and ".join(f"[{name}]" for name, _text in missing)
    notes = [
        f"Added {names} to .leitwerk/config/implementation.toml (the Rust build cache and the "
        "bwrap toolchain binds, formerly built in). Review and commit it."
    ]
    old = old_cache_dir(root)
    if old.is_dir():
        notes.append(
            f"old build cache, safe to delete: {old} ({format_size(_tree_size(old))}). "
            "Leitwerk never deletes it."
        )
    return notes
