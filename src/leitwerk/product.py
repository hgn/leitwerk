from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from leitwerk.config import factory_state_dir, load_budgets_config, load_product_profile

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
class ProductCheckReport:
    ok: bool
    skipped: bool
    mode: str
    steps: list[CommandStepResult] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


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
        raise RuntimeError(msg)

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


def collect_product_steps(
    repo_root: Path,
    stages: Sequence[str] = CI_STAGES,
) -> list[tuple[str, list[str]]]:
    profile = load_product_profile(repo_root)
    collected: list[tuple[str, list[str]]] = []
    for stage in stages:
        if stage not in ALL_STAGES:
            msg = f"Unknown product check stage '{stage}'. Valid: {', '.join(ALL_STAGES)}"
            raise ValueError(msg)
        for argv in profile.commands.steps(stage):
            collected.append((stage, argv))
    return collected


def build_product_check_container_cmd(
    repo_root: Path,
    *,
    runtime: str,
    verify_image: str,
    steps: list[tuple[str, list[str]]],
    allow_network: bool,
) -> list[str]:
    cmd: list[str] = [runtime, "run", "--rm"]
    if runtime == "podman":
        cmd.append("--userns=keep-id")
    elif hasattr(os, "getuid") and hasattr(os, "getgid"):
        cmd.extend(["-u", f"{os.getuid()}:{os.getgid()}"])
    if not allow_network:
        cmd.append("--network=none")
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


def run_product_checks(
    repo_root: Path,
    *,
    stages: Sequence[str] = CI_STAGES,
    in_container: bool = False,
    build_image: bool = False,
    runtime: str = "auto",
) -> ProductCheckReport:
    """Execute configured polyglot product.toml commands locally or inside the verify container."""
    steps = collect_product_steps(repo_root, stages)
    mode = "container" if in_container else "host"
    if not steps:
        return ProductCheckReport(
            ok=True,
            skipped=True,
            mode=mode,
            notes=["No product commands configured in product.toml; skipping product checks."],
        )

    if not in_container:
        results: list[CommandStepResult] = []
        for stage, argv in steps:
            t0 = time.monotonic()
            proc = subprocess.run(argv, cwd=str(repo_root), check=False)
            dur = time.monotonic() - t0
            results.append(CommandStepResult(stage, argv, proc.returncode, dur))
            if proc.returncode != 0:
                return ProductCheckReport(ok=False, skipped=False, mode=mode, steps=results)
        return ProductCheckReport(ok=True, skipped=False, mode=mode, steps=results)

    rt = resolve_container_runtime(runtime)
    if rt is None:
        msg = f"Container runtime '{runtime}' is not available for --in-container product checks."
        raise RuntimeError(msg)

    notes: list[str] = []
    if build_image:
        notes.extend(build_layered_images(repo_root, runtime=rt, target="verify"))

    budgets = load_budgets_config(repo_root)
    allow_network = any(stage == "setup" for stage, _ in steps)
    cmd = build_product_check_container_cmd(
        repo_root,
        runtime=rt,
        verify_image=budgets.container.image_verify,
        steps=steps,
        allow_network=allow_network,
    )
    t0 = time.monotonic()
    proc = subprocess.run(cmd, cwd=str(repo_root), check=False)
    dur = time.monotonic() - t0
    step_res = [
        CommandStepResult(
            stage=",".join(dict.fromkeys(s for s, _ in steps)),
            argv=[rt, "run", budgets.container.image_verify],
            returncode=proc.returncode,
            duration_seconds=dur,
        )
    ]
    return ProductCheckReport(
        ok=proc.returncode == 0,
        skipped=False,
        mode=f"container:{rt}",
        steps=step_res,
        notes=notes,
    )
