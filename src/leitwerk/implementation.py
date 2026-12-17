from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from leitwerk.cache import cache_mounts
from leitwerk.config import (
    factory_state_dir,
    load_budgets_config,
    load_cache_runtime,
    load_implementation_profile,
)
from leitwerk.models import DEFAULT_STAGING_EXCLUDES
from leitwerk.validate import validate_changed_paths

BASE_IMAGE_AGENT = "localhost/leitwerk-agent-base:latest"
BASE_IMAGE_VERIFY = "localhost/leitwerk-verify-base:latest"

CI_STAGES: tuple[str, ...] = ("setup", "lint", "build", "unit_test", "component_test")
ALL_STAGES: tuple[str, ...] = (
    "setup",
    "lint",
    "build",
    "unit_test",
    "component_test",
    "holdout_test",
    "format",
)

_CONTAINER_RUNNER_PY = """
import json, subprocess, sys
steps = json.loads(sys.argv[1])
for stage, argv in steps:
    print(f"==> [{stage}] {' '.join(argv)}", flush=True)
    proc = subprocess.run(argv, cwd="/workspace", check=False)
    if proc.returncode != 0:
        sys.exit(proc.returncode)
""".strip()


@dataclass(frozen=True)
class CommandStepResult:
    stage: str
    argv: list[str]
    returncode: int
    duration_seconds: float


@dataclass
class ImplementationCheckReport:
    ok: bool
    skipped: bool
    mode: str
    steps: list[CommandStepResult] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    output: str = ""  # combined stdout and stderr, only filled with capture_output
    timed_out: bool = False


class ContainerRuntimeUnavailableError(RuntimeError):
    """No requested container runtime is available."""


def resolve_container_runtime(preferred: str = "auto") -> str | None:
    candidates = ("podman", "docker") if preferred == "auto" else (preferred,)
    for tool in candidates:
        if shutil.which(tool) is None:
            continue
        proc = subprocess.run([tool, "--version"], capture_output=True, text=True, check=False)
        if proc.returncode == 0:
            return tool
    return None


def _run_container_build(
    runtime: str,
    *,
    tag: str,
    containerfile: Path,
    context_dir: Path,
    build_args: dict[str, str] | None = None,
) -> None:
    cmd = [runtime, "build", "-t", tag, "-f", str(containerfile)]
    for key, val in (build_args or {}).items():
        cmd.extend(["--build-arg", f"{key}={val}"])
    cmd.append(str(context_dir))
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip()[:400]
        msg = f"{runtime} build {tag} failed: {detail}"
        raise RuntimeError(msg)


def build_layered_images(
    repo_root: Path,
    *,
    runtime: str = "auto",
    target: Literal["all", "agent", "verify"] = "all",
) -> list[str]:
    """Build Leitwerk base images and layer project-owned Containerfile.toolchain on top."""
    rt = resolve_container_runtime(runtime)
    if rt is None:
        msg = f"Container runtime '{runtime}' is not available (checked podman/docker)."
        raise ContainerRuntimeUnavailableError(msg)

    state_dir = factory_state_dir(repo_root)
    containers_dir = state_dir / "containers"
    toolchain_file = containers_dir / "Containerfile.toolchain"
    budgets = load_budgets_config(repo_root)

    targets: list[tuple[str, Path, str]] = []
    if target in {"all", "agent"}:
        targets.append(
            (
                BASE_IMAGE_AGENT,
                containers_dir / "Containerfile.agent",
                budgets.container.image_agent,
            )
        )
    if target in {"all", "verify"}:
        targets.append(
            (
                BASE_IMAGE_VERIFY,
                containers_dir / "Containerfile.verify",
                budgets.container.image_verify,
            )
        )

    notes: list[str] = []
    for base_tag, base_file, final_tag in targets:
        if not base_file.is_file():
            msg = f"Missing base Containerfile: {base_file}"
            raise FileNotFoundError(msg)
        if toolchain_file.is_file():
            _run_container_build(
                rt,
                tag=base_tag,
                containerfile=base_file,
                context_dir=state_dir,
            )
            _run_container_build(
                rt,
                tag=final_tag,
                containerfile=toolchain_file,
                context_dir=state_dir,
                build_args={"BASE_IMAGE": base_tag},
            )
            notes.append(f"Built layered image {final_tag} (base={base_tag}, runtime={rt}).")
        else:
            _run_container_build(
                rt,
                tag=final_tag,
                containerfile=base_file,
                context_dir=state_dir,
            )
            notes.append(f"Built image {final_tag} (runtime={rt}).")
    return notes


def collect_implementation_steps(
    repo_root: Path,
    stages: Sequence[str] = CI_STAGES,
) -> list[tuple[str, list[str]]]:
    profile = load_implementation_profile(repo_root)
    collected: list[tuple[str, list[str]]] = []
    for stage in stages:
        if stage not in ALL_STAGES:
            msg = f"Unknown implementation check stage '{stage}'. Valid: {', '.join(ALL_STAGES)}"
            raise ValueError(msg)
        for argv in profile.commands.steps(stage):
            collected.append((stage, argv))
    return collected


def _project_cache_mounts(repo_root: Path) -> list[tuple[str, Path, str]]:
    cache, _runtime = load_cache_runtime(repo_root)
    return cache_mounts(repo_root, cache.env, "podman")


def build_implementation_check_container_cmd(
    repo_root: Path,
    *,
    runtime: str,
    verify_image: str,
    steps: list[tuple[str, list[str]]],
    allow_network: bool,
    caches: list[tuple[str, Path, str]] | None = None,
    container_name: str | None = None,
) -> list[str]:
    cmd: list[str] = [runtime, "run", "--rm"]
    if container_name is not None:
        cmd.extend(["--name", container_name])
    if runtime == "podman":
        cmd.append("--userns=keep-id")
    elif hasattr(os, "getuid") and hasattr(os, "getgid"):
        cmd.extend(["-u", f"{os.getuid()}:{os.getgid()}"])
    if not allow_network:
        cmd.append("--network=none")
    for name, host_dir, mount in caches or []:
        cmd.extend(["-v", f"{host_dir}:{mount}:rw", "-e", f"{name}={mount}"])
    cmd.extend(
        [
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges",
            "-v",
            f"{repo_root.resolve()}:/workspace:rw",
            "-w",
            "/workspace",
            verify_image,
            "python3",
            "-c",
            _CONTAINER_RUNNER_PY,
            json.dumps([[stage, argv] for stage, argv in steps]),
        ]
    )
    return cmd


def _kill_verify_container(runtime: str, name: str) -> None:
    try:
        killed = subprocess.run(
            [runtime, "kill", name], capture_output=True, check=False, timeout=5
        )
        if killed.returncode == 0:
            return
    except (OSError, subprocess.TimeoutExpired):
        pass

    # A timeout during startup can leave a named container that is not running yet.
    try:
        removed = subprocess.run(
            [runtime, "rm", "--force", name],
            capture_output=True,
            text=True,
            errors="replace",
            check=False,
            timeout=5,
        )
        if removed.returncode == 0:
            return
        detail = removed.stderr.strip() or f"exit code {removed.returncode}"
        if "no such container" in detail.lower():
            return
    except (OSError, subprocess.TimeoutExpired) as exc:
        detail = str(exc)
    print(f"WARNING: could not clean up verify container {name}: {detail}", file=sys.stderr)


def run_implementation_checks(
    repo_root: Path,
    *,
    stages: Sequence[str] = CI_STAGES,
    in_container: bool = False,
    build_image: bool = False,
    runtime: str = "auto",
    capture_output: bool = False,
    use_cache: bool = False,
    timeout_seconds: float | None = None,
) -> ImplementationCheckReport:
    """Run the polyglot commands from implementation.toml locally or in the verify container.

    In container mode, `capture_output` collects logs and `use_cache`
    binds the `[cache]` directories of implementation.toml.
    `timeout_seconds` limits the container run, including startup.
    """
    steps = collect_implementation_steps(repo_root, stages)
    return run_steps(
        repo_root,
        steps,
        in_container=in_container,
        build_image=build_image,
        runtime=runtime,
        capture_output=capture_output,
        use_cache=use_cache,
        timeout_seconds=timeout_seconds,
    )


def run_steps(
    repo_root: Path,
    steps: list[tuple[str, list[str]]],
    *,
    in_container: bool = False,
    build_image: bool = False,
    runtime: str = "auto",
    capture_output: bool = False,
    use_cache: bool = False,
    timeout_seconds: float | None = None,
    allow_network: bool | None = None,
) -> ImplementationCheckReport:
    """Run (stage, argv) steps like `run_implementation_checks`.

    The container has no network unless `allow_network` is true or a `setup` step is present.
    The repository is mounted read-write at /workspace, so files a step writes under the repo
    are visible on the host afterwards.
    """
    mode = "container" if in_container else "host"
    if not steps:
        return ImplementationCheckReport(
            ok=True,
            skipped=True,
            mode=mode,
            notes=[
                "No commands configured in implementation.toml; skipping implementation checks."
            ],
        )

    if not in_container:
        results: list[CommandStepResult] = []
        logs: list[str] = []
        for stage, argv in steps:
            t0 = time.monotonic()
            proc = subprocess.run(
                argv,
                cwd=str(repo_root),
                check=False,
                stdout=subprocess.PIPE if capture_output else None,
                stderr=subprocess.STDOUT if capture_output else None,
                text=True,
                errors="replace",
            )
            dur = time.monotonic() - t0
            logs.append(proc.stdout or "")
            results.append(CommandStepResult(stage, argv, proc.returncode, dur))
            if proc.returncode != 0:
                break
        failed = results[-1].returncode != 0
        return ImplementationCheckReport(
            ok=not failed, skipped=False, mode=mode, steps=results, output="".join(logs)
        )

    rt = resolve_container_runtime(runtime)
    if rt is None:
        msg = (
            f"Container runtime '{runtime}' is not available "
            "for --in-container implementation checks."
        )
        raise ContainerRuntimeUnavailableError(msg)

    notes: list[str] = []
    if build_image:
        notes.extend(build_layered_images(repo_root, runtime=rt, target="verify"))

    budgets = load_budgets_config(repo_root)
    if allow_network is None:
        allow_network = any(stage == "setup" for stage, _ in steps)
    name = f"leitwerk-verify-{uuid.uuid4().hex}" if timeout_seconds is not None else None
    cmd = build_implementation_check_container_cmd(
        repo_root,
        runtime=rt,
        verify_image=budgets.container.image_verify,
        steps=steps,
        allow_network=allow_network,
        caches=_project_cache_mounts(repo_root) if use_cache else None,
        container_name=name,
    )
    t0 = time.monotonic()
    timed_out = False
    try:
        cproc = subprocess.run(
            cmd,
            cwd=str(repo_root),
            check=False,
            stdout=subprocess.PIPE if capture_output else None,
            stderr=subprocess.STDOUT if capture_output else None,
            text=True,
            errors="replace",
            timeout=timeout_seconds,
        )
        returncode = cproc.returncode
        output = cproc.stdout or ""
    except subprocess.TimeoutExpired as exc:
        timed_out = True
        returncode = 124
        output = (exc.output or b"").decode(errors="replace")
        if name is not None:
            _kill_verify_container(rt, name)
    dur = time.monotonic() - t0
    step_res = [
        CommandStepResult(
            stage=",".join(dict.fromkeys(s for s, _ in steps)),
            argv=[rt, "run", budgets.container.image_verify],
            returncode=returncode,
            duration_seconds=dur,
        )
    ]
    return ImplementationCheckReport(
        ok=returncode == 0,
        skipped=False,
        mode=f"container:{rt}",
        steps=step_res,
        notes=notes,
        output=output,
        timed_out=timed_out,
    )


@dataclass
class FormatReport:
    steps: list[CommandStepResult] = field(default_factory=list)
    changed: list[str] = field(default_factory=list)


def _snapshot_repo(repo_root: Path, exclude_dirs: frozenset[str]) -> dict[str, str]:
    hashes: dict[str, str] = {}
    for dirpath, dirnames, filenames in os.walk(repo_root):
        dirnames[:] = sorted(d for d in dirnames if d != ".git" and d not in exclude_dirs)
        for name in filenames:
            path = Path(dirpath) / name
            if path.is_symlink() or not path.is_file():
                continue
            rel = path.relative_to(repo_root).as_posix()
            hashes[rel] = hashlib.sha256(path.read_bytes()).hexdigest()
    return hashes


def run_format_stage(repo_root: Path, role: str = "implementer") -> FormatReport:
    """Run the `format` commands on the host in repo_root; return the files they changed.

    Raises RuntimeError when a command fails or is missing, and PermissionError when the
    formatter modified a path the role may not write (same contract as the apply path guard).
    """
    cfg_path = factory_state_dir(repo_root) / "config/implementation.toml"
    if not cfg_path.is_file():
        return FormatReport()
    profile = load_implementation_profile(repo_root)
    steps = profile.commands.steps("format")
    if not steps:
        return FormatReport()

    exclude_dirs = profile.staging.effective_excludes() | frozenset(DEFAULT_STAGING_EXCLUDES)
    before = _snapshot_repo(repo_root, exclude_dirs)
    report = FormatReport()
    for argv in steps:
        cmd = " ".join(argv)
        t0 = time.monotonic()
        try:
            proc = subprocess.run(
                argv, cwd=str(repo_root), capture_output=True, text=True, check=False
            )
        except OSError as exc:
            msg = f"format command failed to start: {cmd} ({exc})"
            raise RuntimeError(msg) from exc
        report.steps.append(
            CommandStepResult("format", argv, proc.returncode, time.monotonic() - t0)
        )
        if proc.returncode != 0:
            detail = "\n".join(p for p in (proc.stderr, proc.stdout) if p).strip()[-800:]
            msg = f"format command failed (exit {proc.returncode}): {cmd}"
            raise RuntimeError(f"{msg}\n{detail}" if detail else msg)

    after = _snapshot_repo(repo_root, exclude_dirs)
    keys = sorted(before.keys() | after.keys())
    report.changed = [k for k in keys if before.get(k) != after.get(k)]
    violations = validate_changed_paths(repo_root, role, report.changed)
    if violations:
        msg = "Format stage touched files outside the allowed paths:\n" + "\n".join(violations)
        raise PermissionError(msg)
    return report
