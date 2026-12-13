"""Local verify gate: run the CI container checks on the host before anything is pushed."""

from __future__ import annotations

import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from leitwerk.implementation import (
    CI_STAGES,
    ImplementationCheckReport,
    collect_implementation_steps,
    run_implementation_checks,
)
from leitwerk.logexcerpt import build_excerpt, failing_stage

CheckRunner = Callable[..., ImplementationCheckReport]


@dataclass(frozen=True)
class LocalVerifyResult:
    status: str  # "passed", "skipped" or "failed"
    detail: str  # one line for the PR evidence and the halt message
    stage: str = ""
    excerpt: str = ""
    fix_rounds: int = 0


def _denies_warnings(root: Path) -> bool:
    try:
        steps = collect_implementation_steps(root, CI_STAGES)
    except (OSError, ValueError):
        return False
    for _stage, argv in steps:
        joined = " ".join(argv).replace("-D ", "-D").replace("-Dwarnings", "-D warnings")
        if "-D warnings" in joined:
            return True
    return False


def run_local_verify(
    root: Path,
    *,
    max_fix_rounds: int,
    request_fix: Callable[[str, str, int], None],
    check: CheckRunner = run_implementation_checks,
) -> LocalVerifyResult:
    """Run the container checks; on red let `request_fix(excerpt, stage, round_no)` repair.

    Skips with a notice on stderr when no container runtime or no commands are configured.
    """
    rounds = 0
    while True:
        try:
            report = check(root, stages=CI_STAGES, in_container=True, capture_output=True)
        except RuntimeError as exc:
            detail = f"skipped, container checks unavailable: {exc}"
            print(f"NOTICE: local verify {detail}", file=sys.stderr)
            return LocalVerifyResult("skipped", detail, fix_rounds=rounds)
        if report.skipped:
            detail = "skipped, no implementation commands configured"
            print(f"NOTICE: local verify {detail}", file=sys.stderr)
            return LocalVerifyResult("skipped", detail, fix_rounds=rounds)
        if report.ok:
            detail = f"passed in container ({report.mode})"
            if rounds:
                detail += f" after {rounds} fix round(s)"
            return LocalVerifyResult("passed", detail, fix_rounds=rounds)

        stage = failing_stage(report.output) or "unknown"
        excerpt = build_excerpt(report.output, deny_warnings=_denies_warnings(root))
        if rounds >= max_fix_rounds:
            detail = f"failed at stage '{stage}' after {rounds} fix round(s)"
            return LocalVerifyResult("failed", detail, stage, excerpt, rounds)
        rounds += 1
        print(f"Local verify failed at stage '{stage}'; fix round {rounds}.", file=sys.stderr)
        request_fix(excerpt, stage, rounds)
