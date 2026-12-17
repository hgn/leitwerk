from __future__ import annotations

import os
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

# Captured before any patching so the guard keeps watching the real directories.
REAL_HOME = Path(os.path.expanduser("~"))
GUARDED_DIRS = (REAL_HOME / ".local/share/leitwerk", REAL_HOME / ".cache/leitwerk")

# Module-level constants computed from Path.home() at import time, relative to the home.
HOME_CONSTANTS = {
    "FACTORY_METRICS_DIR": ".local/share/leitwerk",
    "FACTORY_DASHBOARDS_DIR": ".local/share/leitwerk",
    "FACTORY_AGY_HOME": ".local/share/leitwerk/agy-home",
    "FACTORY_CLAUDE_HOME": ".local/share/leitwerk/claude-home",
    "FACTORY_CODEX_HOME": ".local/share/leitwerk/codex-home",
    "FACTORY_LOCKS_DIR": ".local/share/leitwerk/locks",
    "LEGACY_AGY_HOME": ".local/share/tracewerk-factory/agy-home",
    "LEGACY_CLAUDE_HOME": ".local/share/tracewerk-factory/claude-home",
}

BEFORE: dict[Path, dict[str, tuple[int, int]]] = {}


def fingerprint(root: Path) -> dict[str, tuple[int, int]]:
    """Map every path below root (and root itself) to (size, mtime_ns); empty if missing."""
    if not root.exists():
        return {}
    result: dict[str, tuple[int, int]] = {}
    for path in [root, *root.rglob("*")]:
        try:
            info = path.lstat()
        except OSError:
            continue
        result[str(path)] = (info.st_size, info.st_mtime_ns)
    return result


def pytest_sessionstart(session: pytest.Session) -> None:
    BEFORE.update({d: fingerprint(d) for d in GUARDED_DIRS})


def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    touched = []
    for directory in GUARDED_DIRS:
        after = fingerprint(directory)
        old = BEFORE[directory]
        touched += sorted(p for p in old.keys() | after.keys() if old.get(p) != after.get(p))
    if touched:
        shown = "\n".join(f"  {p}" for p in touched[:20])
        sys.stderr.write(f"\nERROR: the test run modified real Leitwerk data:\n{shown}\n")
        session.exitstatus = pytest.ExitCode.TESTS_FAILED


@pytest.fixture(autouse=True)
def isolated_home(
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Path]:
    home = tmp_path_factory.mktemp("home")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CACHE_HOME", str(home / ".cache"))
    monkeypatch.setenv("LEITWERK_WORKTREE_DIR", str(home / ".cache/leitwerk/worktrees"))
    # Real podman runs in a few selftests; a fresh HOME would make it import its image store
    # into the tmp dir (hundreds of thousands of inodes). Leitwerk never reads these two.
    monkeypatch.setenv("XDG_DATA_HOME", str(REAL_HOME / ".local/share"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(REAL_HOME / ".config"))
    for name, module in list(sys.modules.items()):
        if not name.startswith("leitwerk"):
            continue
        for constant, relative in HOME_CONSTANTS.items():
            if hasattr(module, constant):
                monkeypatch.setattr(module, constant, home / relative)
    yield home


@pytest.fixture(autouse=True)
def develop_phase(monkeypatch: pytest.MonkeyPatch) -> None:
    """Most tests run implementation commands, which need a phase. Tests of the phase itself
    remove the variable."""
    monkeypatch.setenv("LEITWERK_PHASE", "develop")
