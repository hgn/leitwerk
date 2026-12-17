from __future__ import annotations

import fcntl
import shutil
import stat
import subprocess
import sys
import tempfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from leitwerk.cache import legacy_worktree_base, worktree_base_dir, worktree_base_path
from leitwerk.config import factory_state_dir, load_budgets_config, load_implementation_profile
from leitwerk.gitcommit import commit_env, git_commit, off_hours_enabled, unsaved_work
from leitwerk.models import DEFAULT_STAGING_EXCLUDES, RoleCard
from leitwerk.validate import sha256_file, validate_changed_paths

FORBIDDEN_ENV_KEYS: tuple[str, ...] = (
    "GH_TOKEN",
    "GITHUB_TOKEN",
    "SSH_AUTH_SOCK",
    "GIT_ASKPASS",
)


LEGACY_AGY_HOME = Path.home() / ".local/share/tracewerk-factory/agy-home"
LEGACY_CLAUDE_HOME = Path.home() / ".local/share/tracewerk-factory/claude-home"
FACTORY_AGY_HOME = Path.home() / ".local/share/leitwerk/agy-home"
FACTORY_CLAUDE_HOME = Path.home() / ".local/share/leitwerk/claude-home"
FACTORY_CODEX_HOME = Path.home() / ".local/share/leitwerk/codex-home"
FACTORY_LOCKS_DIR = Path.home() / ".local/share/leitwerk/locks"


def adapter_logged_in(adapter: str) -> bool:
    """True when stored credentials exist where `stage_workspace` looks for them."""
    host_home = Path.home()
    if adapter == "claude":
        homes = (FACTORY_CLAUDE_HOME, LEGACY_CLAUDE_HOME, host_home)
        return any((home / ".claude/.credentials.json").is_file() for home in homes)
    if adapter == "codex":
        return any(
            (home / ".codex/auth.json").is_file() for home in (FACTORY_CODEX_HOME, host_home)
        )
    return FACTORY_AGY_HOME.is_dir() or LEGACY_AGY_HOME.is_dir()


@contextmanager
def file_lock(lock_path: Path) -> Iterator[None]:
    """Acquire an exclusive cross-process file lock for safe parallel fleet execution."""
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a+", encoding="utf-8") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


@contextmanager
def adapter_auth_lock(adapter: str) -> Iterator[None]:
    """Serialize OAuth credential reads and refresh-token persistence per adapter."""
    with file_lock(FACTORY_LOCKS_DIR / f"auth-{adapter}.lock"):
        yield


@contextmanager
def review_execution_lock() -> Iterator[None]:
    """Serialize reviewer invocations across parallel fleet workers (protects Claude quota)."""
    with file_lock(FACTORY_LOCKS_DIR / "review.lock"):
        yield


@dataclass(frozen=True)
class StagedWorkspace:
    root: Path
    ro_mounts: list[tuple[Path, str]]
    rw_mounts: list[tuple[Path, str]]
    before_hashes: dict[str, str]
    agent_home: Path | None = None
    cli_binary: tuple[Path, str] | None = None
    start_keyring: bool = False
    exclude_dirs: frozenset[str] = frozenset(DEFAULT_STAGING_EXCLUDES)


def _stage_adapter_runtime(
    stage_dir: Path, adapter: str
) -> tuple[Path, tuple[Path, str] | None, bool]:
    """Stage minimal per-adapter auth into an ephemeral HOME and resolve host CLI binary."""
    agent_home = stage_dir / "home"
    agent_home.mkdir(parents=True, exist_ok=True)
    start_keyring = False

    host_bin_str = shutil.which(adapter)
    cli_binary: tuple[Path, str] | None = None
    if host_bin_str is not None:
        real_bin = Path(host_bin_str).resolve()
        cli_binary = (real_bin, f"/usr/local/bin/{adapter}")

    host_home = Path.home()
    if adapter == "claude":
        with adapter_auth_lock("claude"):
            # Prefer isolated leitwerk claude-home so container token rotation never logs out host.
            if (FACTORY_CLAUDE_HOME / ".claude/.credentials.json").is_file():
                claude_source = FACTORY_CLAUDE_HOME
            elif (LEGACY_CLAUDE_HOME / ".claude/.credentials.json").is_file():
                claude_source = LEGACY_CLAUDE_HOME
            else:
                claude_source = host_home
            for rel in (".claude/.credentials.json", ".claude.json"):
                src = claude_source / rel
                if src.is_file():
                    dst = agent_home / rel
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(src, dst)
    elif adapter == "agy":
        start_keyring = True
        with adapter_auth_lock("agy"):
            agy_source = FACTORY_AGY_HOME if FACTORY_AGY_HOME.is_dir() else LEGACY_AGY_HOME
            if agy_source.is_dir():
                _copy_without_git(agy_source, agent_home)
            for rel in (
                ".gemini/antigravity-cli/jetski_state.pbtxt",
                ".gemini/antigravity-cli/installation_id",
                ".gemini/antigravity-cli/settings.json",
            ):
                src = host_home / rel
                dst = agent_home / rel
                if src.is_file() and not dst.exists():
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(src, dst)
            for rel_dir in (".gemini/config", ".config/antigravity"):
                src_dir = host_home / rel_dir
                dst_dir = agent_home / rel_dir
                if src_dir.is_dir() and not dst_dir.exists():
                    _copy_without_git(src_dir, dst_dir)
    elif adapter == "codex":
        with adapter_auth_lock("codex"):
            codex_source = (
                FACTORY_CODEX_HOME
                if (FACTORY_CODEX_HOME / ".codex/auth.json").is_file()
                else host_home
            )
            src = codex_source / ".codex/auth.json"
            if src.is_file():
                dst = agent_home / ".codex/auth.json"
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)

    return agent_home, cli_binary, start_keyring


def persist_adapter_auth(staged: StagedWorkspace, adapter: str) -> None:
    """Persist rotated OAuth tokens back into isolated factory auth homes before staging cleanup."""
    if staged.agent_home is None or not staged.agent_home.is_dir():
        return
    if adapter == "claude":
        with adapter_auth_lock("claude"):
            for rel in (".claude/.credentials.json", ".claude.json"):
                src = staged.agent_home / rel
                if src.is_file():
                    dst = FACTORY_CLAUDE_HOME / rel
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(src, dst)
    elif adapter == "agy":
        with adapter_auth_lock("agy"):
            for rel_dir in (".local/share/keyrings", ".config/antigravity"):
                src_dir = staged.agent_home / rel_dir
                if src_dir.is_dir():
                    _copy_without_git(src_dir, FACTORY_AGY_HOME / rel_dir)
    elif adapter == "codex":
        with adapter_auth_lock("codex"):
            src = staged.agent_home / ".codex/auth.json"
            if src.is_file():
                dst = FACTORY_CODEX_HOME / ".codex/auth.json"
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)


def _resolve_staging_excludes(repo_root: Path) -> frozenset[str]:
    cfg_path = factory_state_dir(repo_root) / "config/implementation.toml"
    if cfg_path.is_file():
        try:
            return load_implementation_profile(repo_root).staging.effective_excludes()
        except Exception:
            pass
    return frozenset(DEFAULT_STAGING_EXCLUDES)


def _make_ignore_fn(exclude_dirs: frozenset[str]) -> Callable[[str, list[str]], set[str]]:
    def _ignore(src_dir: str, names: list[str]) -> set[str]:
        skip: set[str] = set()
        base = Path(src_dir)
        for name in names:
            if name in exclude_dirs:
                skip.add(name)
                continue
            try:
                mode = (base / name).lstat().st_mode
            except OSError:
                skip.add(name)
                continue
            # Skip Unix sockets, FIFOs, and device nodes (e.g. gnome-keyring control sockets).
            if not (stat.S_ISREG(mode) or stat.S_ISDIR(mode) or stat.S_ISLNK(mode)):
                skip.add(name)
        return skip

    return _ignore


def _copy_without_git(
    src: Path,
    dst: Path,
    *,
    exclude_dirs: frozenset[str] = frozenset(DEFAULT_STAGING_EXCLUDES),
) -> None:
    if src.is_file():
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        return
    shutil.copytree(
        src,
        dst,
        ignore=_make_ignore_fn(exclude_dirs),
        dirs_exist_ok=True,
    )


def _snapshot_tree_hashes(
    base: Path,
    rel_root: str,
    *,
    exclude_dirs: frozenset[str] = frozenset(DEFAULT_STAGING_EXCLUDES),
) -> dict[str, str]:
    hashes: dict[str, str] = {}
    if not base.exists():
        return hashes
    if base.is_file():
        hashes[rel_root] = sha256_file(base)
        return hashes
    for file_path in sorted(p for p in base.rglob("*") if p.is_file()):
        rel_parts = file_path.relative_to(base).parts
        if any(part in exclude_dirs for part in rel_parts):
            continue
        rel = f"{rel_root}/{'/'.join(rel_parts)}"
        hashes[rel] = sha256_file(file_path)
    return hashes


def stage_workspace(
    repo_root: Path,
    card: RoleCard,
    *,
    holdout_root: Path | None = None,
    staging_parent: Path | None = None,
    adapter: str | None = None,
) -> StagedWorkspace:
    exclude_dirs = _resolve_staging_excludes(repo_root)
    stage_dir = Path(tempfile.mkdtemp(prefix=f"factory-{card.role}-", dir=staging_parent))
    ro_mounts: list[tuple[Path, str]] = []
    rw_mounts: list[tuple[Path, str]] = []
    before_hashes: dict[str, str] = {}

    def resolve_source(rel: str) -> Path:
        if rel == "holdout" or rel.startswith("holdout/"):
            if holdout_root is None:
                msg = f"Role '{card.role}' requires holdout_root for mount '{rel}'."
                raise ValueError(msg)
            return holdout_root if rel == "holdout" else holdout_root / rel.removeprefix("holdout/")
        return repo_root / rel

    for rel in card.mount_ro:
        src = resolve_source(rel)
        if not src.exists():
            continue
        dst = stage_dir / "ro" / rel
        _copy_without_git(src, dst, exclude_dirs=exclude_dirs)
        ro_mounts.append((dst, f"/workspace/{rel}"))

    agents_md = repo_root / "AGENTS.md"
    if agents_md.is_file():
        dst = stage_dir / "meta/AGENTS.md"
        _copy_without_git(agents_md, dst, exclude_dirs=exclude_dirs)
        ro_mounts.append((dst, "/workspace/AGENTS.md"))

    # Least-privilege .agents mount: only rules, own role card, and assigned skills.
    rules_dir = repo_root / ".agents/rules"
    if rules_dir.is_dir():
        _copy_without_git(rules_dir, stage_dir / "meta/.agents/rules", exclude_dirs=exclude_dirs)

    role_md = repo_root / f".agents/roles/{card.role}.md"
    if role_md.is_file():
        _copy_without_git(
            role_md, stage_dir / f"meta/.agents/roles/{card.role}.md", exclude_dirs=exclude_dirs
        )

    for skill in card.skills:
        skill_dir = repo_root / ".agents/skills" / skill
        if skill_dir.is_dir():
            _copy_without_git(
                skill_dir, stage_dir / "meta/.agents/skills" / skill, exclude_dirs=exclude_dirs
            )

    meta_agents = stage_dir / "meta/.agents"
    if meta_agents.is_dir():
        ro_mounts.append((meta_agents, "/workspace/.agents"))

    for rel in card.mount_rw:
        src = resolve_source(rel)
        dst = stage_dir / "rw" / rel
        if src.exists():
            _copy_without_git(src, dst, exclude_dirs=exclude_dirs)
        else:
            dst.mkdir(parents=True, exist_ok=True)
        rw_mounts.append((dst, f"/workspace/{rel}"))
        before_hashes.update(_snapshot_tree_hashes(dst, rel, exclude_dirs=exclude_dirs))

    agent_home: Path | None = None
    cli_binary: tuple[Path, str] | None = None
    start_keyring = False
    if adapter is not None:
        agent_home, cli_binary, start_keyring = _stage_adapter_runtime(stage_dir, adapter)

    return StagedWorkspace(
        root=stage_dir,
        ro_mounts=ro_mounts,
        rw_mounts=rw_mounts,
        before_hashes=before_hashes,
        agent_home=agent_home,
        cli_binary=cli_binary,
        start_keyring=start_keyring,
        exclude_dirs=exclude_dirs,
    )


def build_podman_command(
    repo_root: Path,
    card: RoleCard,
    staged: StagedWorkspace,
    inner_cmd: list[str],
    *,
    image: str | None = None,
    extra_env: dict[str, str] | None = None,
) -> list[str]:
    budgets = load_budgets_config(repo_root)
    chosen_image = image or (
        budgets.container.image_verify if card.network == "none" else budgets.container.image_agent
    )

    cmd: list[str] = [
        "podman",
        "run",
        "--rm",
        "--userns=keep-id",
        "--read-only",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--tmpfs",
        "/tmp:rw,nosuid,nodev,size=512m",
        f"--memory={budgets.container.memory_limit}",
        f"--cpus={budgets.container.cpu_limit}",
        f"--pids-limit={budgets.container.pids_limit}",
        "--workdir",
        "/workspace",
    ]

    if card.network == "none":
        cmd.append("--network=none")

    if staged.agent_home is not None:
        cmd.extend(["-v", f"{staged.agent_home}:/home/agent:rw", "-e", "HOME=/home/agent"])
    if staged.start_keyring:
        cmd.extend(["-e", "FACTORY_START_KEYRING=1"])

    if staged.cli_binary is not None:
        host_bin, container_bin = staged.cli_binary
        cmd.extend(["-v", f"{host_bin}:{container_bin}:ro"])

    for host_path, container_path in staged.ro_mounts:
        cmd.extend(["-v", f"{host_path}:{container_path}:ro"])

    for host_path, container_path in staged.rw_mounts:
        cmd.extend(["-v", f"{host_path}:{container_path}:rw"])

    for key, val in (extra_env or {}).items():
        if key in FORBIDDEN_ENV_KEYS:
            msg = f"Forbidden environment variable cannot enter container: {key}"
            raise PermissionError(msg)
        cmd.extend(["-e", f"{key}={val}"])

    cmd.append(chosen_image)
    cmd.extend(inner_cmd)
    return cmd


def collect_staged_changes(staged: StagedWorkspace, card: RoleCard) -> list[str]:
    after_hashes: dict[str, str] = {}
    for host_path, container_path in staged.rw_mounts:
        rel_root = container_path.removeprefix("/workspace/")
        after_hashes.update(
            _snapshot_tree_hashes(host_path, rel_root, exclude_dirs=staged.exclude_dirs)
        )

    all_keys = sorted(set(staged.before_hashes) | set(after_hashes))
    return [k for k in all_keys if staged.before_hashes.get(k) != after_hashes.get(k)]


def _copy_staged_files(
    repo_root: Path,
    staged: StagedWorkspace,
    changed: list[str],
    holdout_root: Path | None,
) -> None:
    for rel in changed:
        if rel == "holdout" or rel.startswith("holdout/"):
            if holdout_root is None:
                msg = "holdout_root is required when applying holdout changes."
                raise ValueError(msg)
            sub = rel.removeprefix("holdout/")
            src = staged.root / "rw" / rel
            dst = holdout_root / sub
        else:
            src = staged.root / "rw" / rel
            dst = repo_root / rel

        if src.is_file():
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
        elif dst.is_file():
            dst.unlink()


def apply_verified_changes(
    repo_root: Path,
    card: RoleCard,
    staged: StagedWorkspace,
    *,
    holdout_root: Path | None = None,
) -> list[str]:
    changed = collect_staged_changes(staged, card)
    for rel in changed:
        if rel == ".review" or rel.startswith(".review/"):
            msg = f"Path guard violation during apply: '{rel}' is host-written review context."
            raise PermissionError(msg)
    violations = validate_changed_paths(repo_root, card.role, changed)
    if violations:
        msg = "Path guard violation during apply:\n" + "\n".join(violations)
        raise PermissionError(msg)
    _copy_staged_files(repo_root, staged, changed, holdout_root)
    return changed


def salvage_staged_changes(
    repo_root: Path, card: RoleCard, staged: StagedWorkspace
) -> tuple[list[str], list[str]]:
    """Apply what a failed agent run already wrote; returns (applied, rejected) paths.

    Same path guard as `apply_verified_changes`, but a violation rejects only that file
    instead of dropping the whole run. Holdout files are never salvaged.
    """
    applied: list[str] = []
    rejected: list[str] = []
    for rel in collect_staged_changes(staged, card):
        host_written = rel == ".review" or rel.startswith(".review/")
        in_holdout = rel == "holdout" or rel.startswith("holdout/")
        if host_written or in_holdout or validate_changed_paths(repo_root, card.role, [rel]):
            rejected.append(rel)
        else:
            applied.append(rel)
    _copy_staged_files(repo_root, staged, applied, None)
    return applied, rejected


def podman_available() -> bool:
    if shutil.which("podman") is None:
        return False
    proc = subprocess.run(["podman", "--version"], capture_output=True, text=True, check=False)
    return proc.returncode == 0


def checkout_holdout_worktree(repo_root: Path) -> Path:
    """Create a temporary worktree for orphan branch holdout/main."""
    wt_dir = Path(tempfile.mkdtemp(prefix="factory-holdout-wt-"))
    proc = subprocess.run(
        ["git", "-C", str(repo_root), "worktree", "add", str(wt_dir), "holdout/main"],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        shutil.rmtree(wt_dir, ignore_errors=True)
        msg = f"Failed to create holdout/main worktree: {proc.stderr.strip()}"
        raise RuntimeError(msg)
    return wt_dir


def cleanup_holdout_worktree(repo_root: Path, wt_dir: Path, *, commit_message: str | None) -> None:
    try:
        if commit_message is not None:
            status = subprocess.run(
                ["git", "-C", str(wt_dir), "status", "--porcelain"],
                capture_output=True,
                text=True,
                check=False,
            )
            if status.stdout.strip():
                subprocess.run(["git", "-C", str(wt_dir), "add", "-A"], check=True)
                git_commit(
                    wt_dir, ["-s", "-m", commit_message], off_hours=off_hours_enabled(repo_root)
                )
    finally:
        subprocess.run(
            ["git", "-C", str(repo_root), "worktree", "remove", "--force", str(wt_dir)],
            capture_output=True,
            text=True,
            check=False,
        )
        shutil.rmtree(wt_dir, ignore_errors=True)


def _ref_exists(repo_root: Path, ref: str) -> bool:
    proc = subprocess.run(
        ["git", "-C", str(repo_root), "rev-parse", "--verify", "--quiet", ref],
        capture_output=True,
        check=False,
    )
    return proc.returncode == 0


def is_leitwerk_ticket_worktree(path: Path, issue_number: str) -> bool:
    path = path.resolve()
    # Worktrees created before 0.26.0 sit in the old cache location and still count.
    bases = {worktree_base_path(path), legacy_worktree_base().resolve()}
    return path.parent in bases and path.name.startswith(f"leitwerk-ticket-{issue_number}-")


def _existing_ticket_worktree(repo_root: Path, issue_number: str) -> Path | None:
    result = subprocess.run(
        ["git", "-C", str(repo_root), "worktree", "list", "--porcelain", "-z"],
        capture_output=True,
        text=True,
        errors="surrogateescape",
        check=True,
    )
    branch = f"branch refs/heads/ticket/gh-{issue_number}"
    for entry in result.stdout.split("\0\0"):
        first, *fields = entry.split("\0")
        if first.startswith("worktree ") and branch in fields:
            path = Path(first.removeprefix("worktree "))
            if is_leitwerk_ticket_worktree(path, issue_number) and (path / ".git").is_file():
                return path
    return None


@contextmanager
def ticket_checkout_lock(repo_root: Path, issue_number: str) -> Iterator[None]:
    # All checkouts of the repository share the lock, including explicit resumes.
    result = subprocess.run(
        ["git", "-C", str(repo_root), "rev-parse", "--path-format=absolute", "--git-common-dir"],
        capture_output=True,
        text=True,
        check=True,
    )
    common_dir = Path(result.stdout.removesuffix("\n"))
    lock_name = f"gh-{issue_number.replace('/', '%2F')}.lock"
    with file_lock(common_dir / "leitwerk-locks" / lock_name):
        yield


def checkout_ticket_worktree(
    repo_root: Path,
    issue_number: str,
    *,
    base_ref: str = "HEAD",
) -> Path:
    """Reuse a ticket checkout or create an isolated git worktree.

    A fresh ticket gets a detached worktree on base_ref. When the ticket branch already exists
    (locally or on origin), for example after a halted run, the worktree continues from that
    branch and merges base_ref into it, so earlier work is never started over.
    """
    existing = _existing_ticket_worktree(repo_root, issue_number)
    if existing is not None:
        return existing
    branch = f"ticket/gh-{issue_number}"
    git = ["git", "-C", str(repo_root)]
    subprocess.run([*git, "fetch", "--quiet", "origin", branch], capture_output=True, check=False)
    wt_dir = Path(
        tempfile.mkdtemp(
            prefix=f"leitwerk-ticket-{issue_number}-", dir=worktree_base_dir(repo_root)
        )
    )
    if _ref_exists(repo_root, f"refs/heads/{branch}"):
        add = ["worktree", "add", str(wt_dir), branch]
    elif _ref_exists(repo_root, f"refs/remotes/origin/{branch}"):
        add = ["worktree", "add", "-b", branch, str(wt_dir), f"origin/{branch}"]
    else:
        add = ["worktree", "add", "--detach", str(wt_dir), base_ref]
    proc = subprocess.run([*git, *add], capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        shutil.rmtree(wt_dir, ignore_errors=True)
        hint = (
            " Switch the main checkout away from that branch (git switch main) and retry."
            if "already checked out" in proc.stderr or "already used by worktree" in proc.stderr
            else ""
        )
        msg = (
            f"Failed to create ticket worktree for issue #{issue_number}: "
            f"{proc.stderr.strip()}{hint}"
        )
        raise RuntimeError(msg)
    remote = f"origin/{branch}"
    if "--detach" not in add and _ref_exists(repo_root, f"refs/remotes/{remote}"):
        # A local branch that is behind its remote must continue from the remote tip.
        ff = subprocess.run(
            ["git", "-C", str(wt_dir), "merge", "--ff-only", remote],
            capture_output=True,
            text=True,
            check=False,
        )
        if ff.returncode != 0:
            cleanup_ticket_worktree(repo_root, wt_dir, force=True)  # the branch keeps the work
            msg = f"Cannot fast-forward {branch} to {remote}: {ff.stderr.strip()}"
            raise RuntimeError(msg)
    if "--detach" not in add:
        # base_ref may be HEAD, which means something else inside the new worktree.
        base_sha = subprocess.run(
            [*git, "rev-parse", base_ref], capture_output=True, text=True, check=False
        ).stdout.strip()
        merge = subprocess.run(
            ["git", "-C", str(wt_dir), "merge", "--no-edit", "--signoff", base_sha or base_ref],
            env=commit_env(wt_dir, off_hours=off_hours_enabled(repo_root)),
            capture_output=True,
            text=True,
            check=False,
        )
        if merge.returncode != 0:
            subprocess.run(["git", "-C", str(wt_dir), "merge", "--abort"], check=False)
            cleanup_ticket_worktree(repo_root, wt_dir, force=True)  # the branch keeps the work
            msg = (
                f"Cannot merge {base_ref} into existing branch {branch}; resolve it by hand: "
                f"{merge.stdout.strip() or merge.stderr.strip()}"
            )
            raise RuntimeError(msg)
    return wt_dir


def cleanup_ticket_worktree(repo_root: Path, wt_dir: Path, *, force: bool = False) -> bool:
    """Remove an isolated ticket worktree; refuse while it holds work that exists nowhere else.

    Uncommitted changes or unpushed commits keep the worktree and print its path. `force` is for
    scratch worktrees that were filled on purpose and are meant to be thrown away.
    Returns True when the worktree is gone.
    """
    unsaved = [] if force else unsaved_work(wt_dir)
    if unsaved:
        print(
            f"WARNING: keeping worktree {wt_dir}: {', '.join(unsaved)}. "
            "Commit and push from there, then run `git worktree remove` on it.",
            file=sys.stderr,
        )
        return False
    result = subprocess.run(
        ["git", "-C", str(repo_root), "worktree", "remove", "--force", str(wt_dir)],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode:
        print(
            f"WARNING: could not remove worktree {wt_dir}: {result.stderr.strip()}", file=sys.stderr
        )
        return False
    return True


def finish_ticket_worktree(repo_root: Path, wt_dir: Path, *, succeeded: bool) -> None:
    if not succeeded:
        print(f"Keeping worktree {wt_dir}. Resume the ticket from this checkout.", file=sys.stderr)
        return
    git = ["git", "-C", str(wt_dir)]
    branch = subprocess.run(
        [*git, "symbolic-ref", "--quiet", "HEAD"], capture_output=True, check=False
    )
    status = subprocess.run(
        [*git, "status", "--porcelain", "--untracked-files=all"], capture_output=True, check=False
    )
    clean_branch = branch.returncode == status.returncode == 0 and not status.stdout
    cleanup_ticket_worktree(repo_root, wt_dir, force=clean_branch)
