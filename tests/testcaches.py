# ruff: noqa: F811
"""Project-local build caches, the worktree base next to the project and the worktree cleanup."""

from __future__ import annotations

import fcntl
import json
import re
import subprocess
from pathlib import Path

import pytest
from pydantic import ValidationError
from testleitwerk import (  # noqa: F401  (autouse fixtures keep gh and the cache offline)
    demo_project,
    isolate_leitwerk_cache,
    no_network_gh,
    no_shell_model_profile,
)

from leitwerk import cache
from leitwerk.cachemigrate import CACHE_SECTION, RUNTIME_SECTION, format_size
from leitwerk.cleanup import remove_finished_worktrees
from leitwerk.github import GhResult
from leitwerk.implementation import build_implementation_check_container_cmd
from leitwerk.models import ImplementationCache, ImplementationRuntime
from leitwerk.scaffold import upgrade_project

SRC = Path(__file__).resolve().parent.parent / "src/leitwerk"


def _git(root: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, text=True, check=True
    )
    return done.stdout.strip()


@pytest.fixture()
def repo(demo_project: Path) -> Path:
    """demo_project with a seed commit, so that it can have linked worktrees."""
    _git(demo_project, "add", "-A")
    _git(demo_project, "commit", "-q", "-s", "-m", "chore: seed repo")
    return demo_project


def _config(root: Path) -> Path:
    return root / ".leitwerk/config/implementation.toml"


# ---- caches -----------------------------------------------------------------------------


def test_cache_mounts_live_in_the_main_checkout_also_from_a_worktree(
    repo: Path, tmp_path: Path
) -> None:
    linked = tmp_path / "linked"
    _git(repo, "worktree", "add", "--detach", str(linked))
    env = {"UV_CACHE_DIR": ".cache/uv", "CARGO_TARGET_DIR": ".cache/cargo-target"}
    mounts = cache.cache_mounts(linked, env, "podman")
    assert [name for name, _h, _m in mounts] == ["CARGO_TARGET_DIR", "UV_CACHE_DIR"]
    assert mounts[1][1] == repo / ".cache/uv/podman" and mounts[1][1].is_dir()
    assert mounts[0][2] == "/leitwerk-cache/CARGO_TARGET_DIR"
    assert (repo / ".cache/uv/podman").stat().st_mode & 0o777 == 0o700
    assert not (linked / ".cache").exists()


def test_no_cache_config_creates_nothing(demo_project: Path) -> None:
    assert cache.cache_mounts(demo_project, {}, "podman") == []
    assert not (demo_project / ".cache").exists()


@pytest.mark.parametrize("rel", ["/abs/path", "../up", "a/../b", "", "./x", "a//b", "a/"])
def test_cache_dirs_must_stay_inside_the_project(rel: str) -> None:
    with pytest.raises(ValidationError):
        ImplementationCache(env={"X": rel})
    with pytest.raises(ValidationError):
        ImplementationCache(env={"not a name": ".cache/x"})


def test_runtime_paths_need_a_root(rel: str = "relative/dir") -> None:
    with pytest.raises(ValidationError):
        ImplementationRuntime(bwrap_binds=[rel])


def test_container_command_binds_and_sets_the_cache_env(tmp_path: Path) -> None:
    host = tmp_path / "c"
    caches = [("UV_CACHE_DIR", host, "/leitwerk-cache/UV_CACHE_DIR")]
    cmd = build_implementation_check_container_cmd(
        tmp_path, runtime="podman", verify_image="v", steps=[], allow_network=False, caches=caches
    )
    assert f"{host}:/leitwerk-cache/UV_CACHE_DIR:rw" in cmd
    assert "UV_CACHE_DIR=/leitwerk-cache/UV_CACHE_DIR" in cmd
    plain = build_implementation_check_container_cmd(
        tmp_path, runtime="podman", verify_image="v", steps=[], allow_network=False
    )
    assert not any("leitwerk-cache" in part for part in plain)


def test_no_rust_knowledge_left_in_the_source() -> None:
    """Only the upgrade migration may name cargo and rustup, apart from comments."""
    offenders = []
    for path in sorted(SRC.glob("*.py")):
        if path.name == "cachemigrate.py":
            continue
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            if re.search(r"cargo|rustup", line, re.I) and not line.lstrip().startswith("#"):
                offenders.append(f"{path.name}:{number}: {line.strip()}")
    assert offenders == []


def test_size_is_human_readable() -> None:
    assert format_size(512) == "512 B"
    assert format_size(3 * 1024**3) == "3.0 GiB"


# ---- upgrade migration ------------------------------------------------------------------


def _rust_project(root: Path) -> bytes:
    original = (
        _config(root)
        .read_text(encoding="utf-8")
        .replace("build = []", 'build = ["cargo", "build"]')
    )
    _config(root).write_text(original, encoding="utf-8")
    return original.encode("utf-8")


def test_rust_project_gets_explicit_entries_once(
    demo_project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = _rust_project(demo_project)
    old = cache.cache_dir() / "cargo-target"
    common = Path(_git(demo_project, "rev-parse", "--path-format=absolute", "--git-common-dir"))
    import hashlib
    import os

    key = hashlib.sha256(os.fsencode(common.resolve())).hexdigest()
    (old / key / "bwrap").mkdir(parents=True)
    (old / key / "bwrap/blob").write_bytes(b"x" * 2048)

    report = upgrade_project(demo_project)
    data = _config(demo_project).read_bytes()
    assert data.startswith(original)  # byte preserving
    assert data == original + b"\n" + CACHE_SECTION.encode() + b"\n" + RUNTIME_SECTION.encode()
    text = "\n".join(report.notes)
    assert "Added [cache] and [runtime]" in text
    assert f"old build cache, safe to delete: {old / key} (2.0 KiB)" in text
    assert (old / key / "bwrap/blob").is_file()  # never deleted

    again = upgrade_project(demo_project)
    assert _config(demo_project).read_bytes() == data
    assert "old build cache" not in "\n".join(again.notes)

    from leitwerk.config import load_implementation_profile

    profile = load_implementation_profile(demo_project)
    assert profile.cache.env == {"CARGO_TARGET_DIR": ".cache/cargo-target"}
    assert profile.runtime.path_prepend == ["~/.cargo/bin"]


def test_cargo_manifest_marks_a_rust_project(demo_project: Path) -> None:
    (demo_project / "implementation/core").mkdir(parents=True)
    (demo_project / "implementation/core/Cargo.toml").write_text("[package]\n", encoding="utf-8")
    upgrade_project(demo_project)
    assert "CARGO_TARGET_DIR" in _config(demo_project).read_text(encoding="utf-8")


def test_other_projects_get_nothing(demo_project: Path) -> None:
    before = _config(demo_project).read_bytes()
    report = upgrade_project(demo_project)
    assert _config(demo_project).read_bytes() == before
    assert not any("[cache]" in note for note in report.notes)


def test_existing_sections_are_never_overwritten(demo_project: Path) -> None:
    _rust_project(demo_project)
    with _config(demo_project).open("a", encoding="utf-8") as file:
        file.write('\n[cache]\nenv = { UV_CACHE_DIR = ".cache/uv" }\n')
    upgrade_project(demo_project)
    text = _config(demo_project).read_text(encoding="utf-8")
    assert text.splitlines().count("[cache]") == 1 and "\nenv = { CARGO_TARGET_DIR" not in text
    assert "[runtime]" in text.splitlines()  # the missing table is still added


def test_upgrade_ignores_the_cache_dir_in_git(demo_project: Path) -> None:
    upgrade_project(demo_project)
    ignore = (demo_project / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert ignore.count(".cache/") == 1
    upgrade_project(demo_project)
    assert (demo_project / ".gitignore").read_text(encoding="utf-8").splitlines().count(
        ".cache/"
    ) == 1


# ---- worktree base ----------------------------------------------------------------------


def test_worktree_base_is_a_sibling_of_the_main_checkout(
    repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("LEITWERK_WORKTREE_DIR", raising=False)
    base = cache.worktree_base_dir(repo)
    assert base == tmp_path / "demo-project-worktrees"
    assert base.stat().st_mode & 0o777 == 0o700
    linked = tmp_path / "elsewhere"
    _git(repo, "worktree", "add", "--detach", str(linked))
    assert cache.worktree_base_dir(linked) == base
    monkeypatch.setenv("LEITWERK_WORKTREE_DIR", str(tmp_path / "mine"))
    assert cache.worktree_base_dir(repo) == tmp_path / "mine"


# ---- cleanup of finished worktrees ------------------------------------------------------


@pytest.fixture()
def worktrees(repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Path]:
    monkeypatch.delenv("LEITWERK_WORKTREE_DIR", raising=False)
    base = cache.worktree_base_dir(repo)
    legacy = cache.legacy_worktree_base()
    legacy.mkdir(parents=True, exist_ok=True)
    made = {}
    for name, where in (
        ("leitwerk-ticket-1-aaaa1111", base),
        ("leitwerk-ticket-2-bbbb2222", base),
        ("leitwerk-ticket-3-cccc3333", base),
        ("leitwerk-ticket-4-dddd4444", base),
        ("leitwerk-task-5-eeee5555", base),
        ("leitwerk-ticket-6-ffff6666", legacy),
        ("my-own-checkout", base),
    ):
        path = where / name
        number = name.split("-")[2] if name.startswith("leitwerk") else "x"
        prefix = "task" if "-task-" in name else "ticket"
        _git(repo, "worktree", "add", "-b", f"{prefix}/gh-{number}", str(path))
        made[name] = path
    return made


class FakeGh:
    def __init__(self, states: dict[str, list[str]]) -> None:
        self.states = states
        self.asked: list[str] = []

    def __call__(self, args: list[str], cwd: Path) -> GhResult:
        branch = args[args.index("--head") + 1]
        self.asked.append(branch)
        rows = [{"state": state} for state in self.states.get(branch, [])]
        return GhResult(True, json.dumps(rows), "")


def test_finished_worktrees_are_removed_and_the_rest_stays(
    repo: Path,
    worktrees: dict[str, Path],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    gh = FakeGh(
        {
            "ticket/gh-1": ["MERGED"],
            "ticket/gh-2": ["OPEN"],
            "ticket/gh-3": [],
            "ticket/gh-4": ["CLOSED"],
            "task/gh-5": ["MERGED"],
            "ticket/gh-6": ["MERGED"],
            "ticket/gh-x": ["MERGED"],
        }
    )
    monkeypatch.setattr("leitwerk.cleanup._run_gh", gh)
    removed = remove_finished_worktrees(repo)
    names = sorted(path.name for path in removed)
    assert names == [
        "leitwerk-task-5-eeee5555",
        "leitwerk-ticket-1-aaaa1111",
        "leitwerk-ticket-4-dddd4444",
        "leitwerk-ticket-6-ffff6666",
    ]
    for name, path in worktrees.items():
        assert path.exists() == (name not in names), name
    assert "ticket/gh-x" not in gh.asked  # not named by Leitwerk: never even asked
    assert "leitwerk-ticket-1-aaaa1111" in capsys.readouterr().err
    assert "aaaa1111" not in _git(repo, "worktree", "list")  # pruned


def test_a_held_ticket_lock_keeps_the_worktree(
    repo: Path, worktrees: dict[str, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("leitwerk.cleanup._run_gh", FakeGh({"ticket/gh-1": ["MERGED"]}))
    common = Path(_git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir"))
    lock = common / "leitwerk-locks/gh-1.lock"
    lock.parent.mkdir(parents=True, exist_ok=True)
    with lock.open("a+", encoding="utf-8") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        assert remove_finished_worktrees(repo) == []
    assert worktrees["leitwerk-ticket-1-aaaa1111"].exists()
    assert len(remove_finished_worktrees(repo)) == 1


def test_a_worktree_git_refuses_to_remove_stays_with_one_warning(
    repo: Path,
    worktrees: dict[str, Path],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr("leitwerk.cleanup._run_gh", FakeGh({"ticket/gh-1": ["MERGED"]}))
    dirty = worktrees["leitwerk-ticket-1-aaaa1111"]
    (dirty / "unsaved.txt").write_text("work\n", encoding="utf-8")
    assert remove_finished_worktrees(repo) == []
    assert dirty.exists()
    err = capsys.readouterr().err
    assert err.count("WARNING") == 1 and "aaaa1111" in err


def test_the_worktree_a_command_runs_in_is_kept(
    repo: Path, worktrees: dict[str, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("leitwerk.cleanup._run_gh", FakeGh({"ticket/gh-1": ["MERGED"]}))
    here = worktrees["leitwerk-ticket-1-aaaa1111"]
    assert remove_finished_worktrees(here, keep=here) == []
    assert here.exists()


def test_github_trouble_keeps_everything_with_one_warning(
    repo: Path,
    worktrees: dict[str, Path],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr("leitwerk.cleanup._run_gh", lambda args, cwd: GhResult(False, "", "boom"))
    assert remove_finished_worktrees(repo) == []
    assert all(path.exists() for path in worktrees.values())
    assert capsys.readouterr().err.count("WARNING") == 1
