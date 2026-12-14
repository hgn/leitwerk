from __future__ import annotations

import contextlib
import os
import re
import shutil
import signal
import stat
import subprocess
from dataclasses import dataclass
from pathlib import Path

from leitwerk.cache import cargo_target_dir
from leitwerk.config import factory_state_dir, load_budgets_config
from leitwerk.models import RoleCard, RuntimeBackend
from leitwerk.podman import (
    FORBIDDEN_ENV_KEYS,
    StagedWorkspace,
    build_podman_command,
    podman_available,
)

UNBOXED_WARNING = (
    "WARNING: running in 'unboxed' mode (no container or kernel sandbox; "
    "relies on staged cwd, read-only chmod soft-guard, stripped secret env, and host path guard)."
)


@dataclass(frozen=True)
class RuntimePlan:
    backend: RuntimeBackend
    argv: list[str]
    cwd: Path | None = None
    env: dict[str, str] | None = None
    persist_auth: bool = True
    warning: str | None = None


def bwrap_available() -> bool:
    if shutil.which("bwrap") is None:
        return False
    proc = subprocess.run(["bwrap", "--version"], capture_output=True, text=True, check=False)
    return proc.returncode == 0


def runtime_available(backend: RuntimeBackend) -> bool:
    if backend == "podman":
        return podman_available()
    if backend == "bwrap":
        return bwrap_available()
    return True


def _validate_extra_env(extra_env: dict[str, str] | None) -> None:
    for key in extra_env or {}:
        if key in FORBIDDEN_ENV_KEYS:
            msg = f"Forbidden secret environment variable '{key}' cannot be passed to agents."
            raise PermissionError(msg)


def make_writable_tree(root: Path) -> None:
    """Restore owner-write permissions so read-only soft-guarded trees can be removed cleanly."""
    if not root.exists():
        return
    for dirpath, dirnames, filenames in os.walk(root, topdown=True):
        cur = Path(dirpath)
        try:
            st = cur.lstat()
            if stat.S_ISDIR(st.st_mode):
                cur.chmod(st.st_mode | stat.S_IWUSR | stat.S_IXUSR)
        except OSError:
            pass
        for name in filenames:
            fp = cur / name
            try:
                st = fp.lstat()
                if stat.S_ISREG(st.st_mode):
                    fp.chmod(st.st_mode | stat.S_IWUSR)
            except OSError:
                pass
        # Do not recurse through symlinks during permission restoration.
        dirnames[:] = [d for d in dirnames if not (cur / d).is_symlink()]


def _chmod_readonly_tree(path: Path) -> None:
    if path.is_symlink():
        return
    if path.is_file():
        mode = path.lstat().st_mode
        path.chmod(mode & ~(stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH))
        return
    for dirpath, dirnames, filenames in os.walk(path, topdown=False):
        cur = Path(dirpath)
        for name in filenames:
            fp = cur / name
            if fp.is_symlink():
                continue
            mode = fp.lstat().st_mode
            fp.chmod(mode & ~(stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH))
        for name in dirnames:
            dp = cur / name
            if dp.is_symlink():
                continue
            mode = dp.lstat().st_mode
            dp.chmod(mode & ~(stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH))
    mode = path.lstat().st_mode
    path.chmod(mode & ~(stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH))


def prepare_unboxed_workspace(staged: StagedWorkspace) -> Path:
    """Assemble <staged.root>/workspace/ with read-only copies and symlinks to staged rw trees."""
    ws = staged.root / "workspace"
    ws.mkdir(parents=True, exist_ok=True)

    for host_ro, container_ro in staged.ro_mounts:
        rel = container_ro.removeprefix("/workspace/")
        dst = ws / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        if host_ro.is_file():
            shutil.copy2(host_ro, dst)
        else:
            shutil.copytree(host_ro, dst, dirs_exist_ok=True)
        _chmod_readonly_tree(dst)

    for host_rw, container_rw in staged.rw_mounts:
        rel = container_rw.removeprefix("/workspace/")
        dst = ws / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        if dst.exists() or dst.is_symlink():
            if dst.is_symlink() or dst.is_file():
                dst.unlink()
            else:
                shutil.rmtree(dst)
        dst.symlink_to(host_rw.resolve())

    return ws


BWRAP_RUSTUP_HOME = "/leitwerk-rustup"
BWRAP_CARGO_BIN = "/leitwerk-cargo-bin"
BWRAP_CARGO_TARGET = "/leitwerk-cargo-target"


def _host_rustup_mounts() -> tuple[Path, Path] | None:
    """Return the host rustup home and cargo bin dir when rustup manages the toolchains.

    A project may need a newer Rust than the distribution compiler in /usr/bin. Binding the
    host rustup tree read-only lets the sandbox use the same toolchains as the operator, and
    RUSTUP_TOOLCHAIN from the operator environment still selects one.
    """
    rustup_home = Path(os.environ.get("RUSTUP_HOME") or Path.home() / ".rustup")
    cargo_bin = Path(os.environ.get("CARGO_HOME") or Path.home() / ".cargo") / "bin"
    if (rustup_home / "toolchains").is_dir() and (cargo_bin / "rustup").exists():
        return rustup_home, cargo_bin
    return None


def build_bwrap_command(
    card: RoleCard,
    staged: StagedWorkspace,
    inner_cmd: list[str],
    *,
    extra_env: dict[str, str] | None = None,
    cargo_target: Path | None = None,
) -> list[str]:
    """Build a Linux Bubblewrap kernel-sandboxed command (no OCI image build required)."""
    _validate_extra_env(extra_env)

    cmd: list[str] = [
        "bwrap",
        "--die-with-parent",
        "--unshare-pid",
        "--proc",
        "/proc",
        "--dev",
        "/dev",
        "--tmpfs",
        "/tmp",
    ]
    if card.network == "none":
        cmd.append("--unshare-net")

    # Mount read-only host OS trees (handling merged-/usr symlinks cleanly across distros).
    for sys_path in ("/usr", "/bin", "/sbin", "/lib", "/lib64", "/etc", "/opt"):
        p = Path(sys_path)
        if p.is_symlink():
            cmd.extend(["--symlink", os.readlink(p), sys_path])
        elif p.is_dir():
            cmd.extend(["--ro-bind", sys_path, sys_path])

    # Mount isolated workspace with strict kernel-enforced RO and RW boundaries.
    cmd.extend(["--tmpfs", "/workspace"])
    for host_ro, container_ro in staged.ro_mounts:
        cmd.extend(["--ro-bind", str(host_ro), container_ro])
    for host_rw, container_rw in staged.rw_mounts:
        cmd.extend(["--bind", str(host_rw), container_rw])

    # Isolated HOME and optional bind-mounted CLI binary inside a writable tmpfs bin dir.
    cmd.extend(["--tmpfs", "/home"])
    if staged.agent_home is not None:
        cmd.extend(["--bind", str(staged.agent_home), "/home/agent"])
    else:
        cmd.extend(["--dir", "/home/agent"])

    path_parts = ["/leitwerk-bin", "/usr/local/bin", "/usr/bin", "/bin"]
    rustup_mounts = _host_rustup_mounts()
    if rustup_mounts is not None:
        rustup_home, cargo_bin = rustup_mounts
        cmd.extend(["--ro-bind", str(rustup_home), BWRAP_RUSTUP_HOME])
        cmd.extend(["--ro-bind", str(cargo_bin), BWRAP_CARGO_BIN])
        cmd.extend(["--setenv", "RUSTUP_HOME", BWRAP_RUSTUP_HOME])
        path_parts.insert(1, BWRAP_CARGO_BIN)
        # Reuse the host crate cache and a persistent target dir: a cold build of a large
        # crate graph takes long enough that agent CLIs move it into the background and stop.
        cargo_home = cargo_bin.parent
        for sub in ("registry", "git"):
            if (cargo_home / sub).is_dir():
                cmd.extend(["--bind", str(cargo_home / sub), f"/home/agent/.cargo/{sub}"])
        if cargo_target is not None:
            cmd.extend(["--bind", str(cargo_target), BWRAP_CARGO_TARGET])
            cmd.extend(["--setenv", "CARGO_TARGET_DIR", BWRAP_CARGO_TARGET])
    if staged.cli_binary is not None:
        host_bin, container_bin = staged.cli_binary
        bin_name = Path(container_bin).name
        # Keep system-installed wrappers (like npm /usr/local/bin/codex) at their real path
        # inside --ro-bind /usr so relative package imports resolve cleanly.
        resolved_host = host_bin.resolve()
        system_matches = any(
            (Path(sys_dir) / bin_name).resolve() == resolved_host
            for sys_dir in ("/usr/local/bin", "/usr/bin", "/bin")
            if (Path(sys_dir) / bin_name).exists()
        )
        if not system_matches:
            cmd.extend(["--tmpfs", "/leitwerk-bin"])
            cmd.extend(["--ro-bind", str(host_bin), f"/leitwerk-bin/{bin_name}"])

    cmd.extend(["--chdir", "/workspace"])
    cmd.extend(["--setenv", "HOME", "/home/agent"])
    cmd.extend(["--setenv", "PATH", ":".join(path_parts)])
    cmd.extend(["--setenv", "LC_ALL", "C"])

    for forbidden in FORBIDDEN_ENV_KEYS:
        cmd.extend(["--unsetenv", forbidden])
    if staged.start_keyring:
        cmd.extend(["--unsetenv", "DBUS_SESSION_BUS_ADDRESS"])
        cmd.extend(["--setenv", "XDG_RUNTIME_DIR", "/tmp/leitwerk-runtime"])
        # dbus-run-session needs the directory before the unlock script could create it.
        cmd.extend(["--perms", "0700", "--dir", "/tmp/leitwerk-runtime"])
    for key, val in (extra_env or {}).items():
        cmd.extend(["--setenv", key, val])

    if staged.start_keyring and shutil.which("dbus-run-session") is not None:
        if shutil.which("gnome-keyring-daemon") is not None:
            unlock_script = (
                'mkdir -p "${HOME}/.local/share/keyrings" "${XDG_RUNTIME_DIR}"; '
                'chmod 700 "${XDG_RUNTIME_DIR}"; '
                "eval \"$(printf 'factory-keyring\\n' | "
                'gnome-keyring-daemon --unlock --components=secrets 2>/dev/null || true)"; '
                'exec "$@"'
            )
            cmd.extend(["--", "dbus-run-session", "--", "sh", "-c", unlock_script, "_", *inner_cmd])
        else:
            cmd.extend(["--", "dbus-run-session", "--", *inner_cmd])
    else:
        cmd.extend(["--", *inner_cmd])
    return cmd


def build_unboxed_plan(
    staged: StagedWorkspace,
    inner_cmd: list[str],
    *,
    extra_env: dict[str, str] | None = None,
) -> RuntimePlan:
    """Prepare direct unboxed execution using existing host logins and toolchains."""
    _validate_extra_env(extra_env)
    ws = prepare_unboxed_workspace(staged)
    env = {k: v for k, v in os.environ.items() if k not in FORBIDDEN_ENV_KEYS}
    env["LC_ALL"] = "C"
    for key, val in (extra_env or {}).items():
        env[key] = val
    return RuntimePlan(
        backend="unboxed",
        argv=list(inner_cmd),
        cwd=ws,
        env=env,
        persist_auth=False,
        warning=UNBOXED_WARNING,
    )


def build_runtime_plan(
    repo_root: Path,
    card: RoleCard,
    staged: StagedWorkspace,
    inner_cmd: list[str],
    *,
    backend: RuntimeBackend | None = None,
    image: str | None = None,
    extra_env: dict[str, str] | None = None,
) -> RuntimePlan:
    """Resolve configured runtime backend (podman | bwrap | unboxed) into an execution plan."""
    chosen: RuntimeBackend = backend or load_budgets_config(repo_root).container.runtime
    if chosen == "podman":
        argv = build_podman_command(
            repo_root,
            card,
            staged,
            inner_cmd,
            image=image,
            extra_env=extra_env,
        )
        return RuntimePlan(backend="podman", argv=argv, persist_auth=True)
    if chosen == "bwrap":
        cargo_target = cargo_target_dir(repo_root) / "bwrap"
        cargo_target.mkdir(mode=0o700, exist_ok=True)
        argv = build_bwrap_command(
            card, staged, inner_cmd, extra_env=extra_env, cargo_target=cargo_target
        )
        return RuntimePlan(backend="bwrap", argv=argv, persist_auth=True)
    return build_unboxed_plan(staged, inner_cmd, extra_env=extra_env)


def update_runtime_config(repo_root: Path, *, runtime: RuntimeBackend) -> RuntimeBackend:
    """Persist [container].runtime in .leitwerk/config/budgets.toml cleanly."""
    budgets_path = factory_state_dir(repo_root) / "config/budgets.toml"
    text = budgets_path.read_text(encoding="utf-8")

    section_re = re.compile(r"(\[container\]\n)(.*?)(?=^\[|\Z)", flags=re.M | re.S)
    match = section_re.search(text)
    if match is None:
        msg = f"Missing [container] section in {budgets_path}."
        raise ValueError(msg)

    header, body = match.group(1), match.group(2)
    runtime_line_re = re.compile(r'^runtime\s*=\s*"[^"]*"\s*$', flags=re.M)
    if runtime_line_re.search(body):
        new_body = runtime_line_re.sub(f'runtime = "{runtime}"', body, count=1)
    else:
        new_body = f'runtime = "{runtime}"\n' + body

    new_text = text[: match.start()] + header + new_body + text[match.end() :]
    budgets_path.write_text(new_text, encoding="utf-8")
    return load_budgets_config(repo_root).container.runtime


def run_agent_process(
    argv: list[str],
    *,
    cwd: str | None,
    env: dict[str, str] | None,
    timeout: float,
    grace_seconds: float = 10,
) -> subprocess.CompletedProcess[str]:
    """Run an agent CLI in its own process group; on timeout stop the whole group.

    Plain `subprocess.run(timeout=)` kills only the direct child, so the sandbox and agent
    processes below it could keep writing into the workspace while it is collected. Here the
    group gets SIGTERM, `grace_seconds` to flush, then SIGKILL. Raises TimeoutExpired carrying
    the output written so far.
    """
    with subprocess.Popen(
        argv,
        cwd=cwd,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    ) as proc:
        try:
            stdout, stderr = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            _signal_group(proc, signal.SIGTERM)
            with contextlib.suppress(subprocess.TimeoutExpired):
                proc.communicate(timeout=grace_seconds)
            _signal_group(proc, signal.SIGKILL)
            stdout, stderr = proc.communicate()
            raise subprocess.TimeoutExpired(argv, timeout, output=stdout, stderr=stderr) from None
        except BaseException:
            _signal_group(proc, signal.SIGKILL)
            raise
    return subprocess.CompletedProcess(argv, proc.returncode, stdout, stderr)


def _signal_group(proc: subprocess.Popen[str], sig: int) -> None:
    with contextlib.suppress(ProcessLookupError):
        os.killpg(proc.pid, sig)
