"""Local verify gate: run the CI container checks on the host before anything is pushed."""

from __future__ import annotations

import re
import sys
from collections.abc import Callable
from contextlib import AbstractContextManager, ExitStack, nullcontext
from dataclasses import dataclass
from pathlib import Path

from leitwerk.implementation import (
    CI_STAGES,
    ContainerRuntimeUnavailableError,
    ImplementationCheckReport,
    collect_implementation_steps,
    run_implementation_checks,
)
from leitwerk.logexcerpt import MAX_EXCERPT_CHARS, build_excerpt, failing_stage, last_output_line
from leitwerk.models import DEFAULT_LOCAL_VERIFY_TIMEOUT_MINUTES

CheckRunner = Callable[..., ImplementationCheckReport]


_MISSING_IMAGE = re.compile(r"image|manifest unknown|not known", re.IGNORECASE)


def _unavailable(reason: str, rounds: int) -> LocalVerifyResult:
    detail = f"skipped, {reason}"
    print(f"NOTICE: local verify {detail}", file=sys.stderr)
    return LocalVerifyResult("skipped", detail, fix_rounds=rounds)


@dataclass(frozen=True)
class LocalVerifyResult:
    status: str  # "passed", "skipped", "failed" or "error" (infrastructure)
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
    timeout_minutes: int = DEFAULT_LOCAL_VERIFY_TIMEOUT_MINUTES,
    check: CheckRunner = run_implementation_checks,
    checkout: Callable[[], AbstractContextManager[Path]] | None = None,
) -> LocalVerifyResult:
    """Run the container checks; on red let `request_fix(excerpt, stage, round_no)` repair.

    Skips with a notice on stderr when no container runtime or no commands are configured.
    """
    rounds = 0
    build_tried = False
    build_next = False  # one-shot: only the retry after a missing image rebuilds
    while True:
        build_now, build_next = build_next, False
        try:
            with ExitStack() as stack:
                try:
                    check_root = stack.enter_context(checkout() if checkout else nullcontext(root))
                except (RuntimeError, OSError) as exc:
                    return _infrastructure_error(f"verify checkout: {exc}", rounds)
                report = check(
                    check_root,
                    stages=CI_STAGES,
                    in_container=True,
                    capture_output=True,
                    build_image=build_now,
                    cache_cargo=True,
                    timeout_seconds=timeout_minutes * 60,
                )
        except ContainerRuntimeUnavailableError as exc:
            return _unavailable(f"container checks unavailable: {exc}", rounds)
        except (RuntimeError, OSError, ValueError) as exc:
            return _infrastructure_error(f"container checks could not run: {exc}", rounds)
        if report.skipped:
            return _unavailable("no implementation commands configured", rounds)
        if report.ok:
            detail = f"passed in container ({report.mode})"
            if rounds:
                detail += f" after {rounds} fix round(s)"
            return LocalVerifyResult("passed", detail, fix_rounds=rounds)

        stage = failing_stage(report.output)
        code = report.steps[0].returncode if report.steps else 1
        if report.timed_out:
            stage = stage or "startup"
        if not stage:
            # The container never ran the project commands, so the code is not to blame.
            if not build_tried and _MISSING_IMAGE.search(report.output):
                build_tried = build_next = True
                print("Local verify image is missing; building it once.", file=sys.stderr)
                continue
            lines = [ln.strip() for ln in report.output.splitlines() if ln.strip()]
            reason = lines[-1][:160] if lines else f"exit code {code}"
            return _infrastructure_error(f"container did not run the checks: {reason}", rounds)
        excerpt = build_excerpt(report.output, deny_warnings=_denies_warnings(root))
        if report.timed_out:
            last_output = last_output_line(report.output) or "no output"
            summary = (
                f"local verify timed out after {timeout_minutes} min in stage {stage} "
                f"(last output: {last_output})"
            )
            if excerpt:
                room = MAX_EXCERPT_CHARS - len(summary) - 2
                excerpt = f"{summary}\n\n{excerpt[-room:]}"
            else:
                excerpt = summary
        if rounds >= max_fix_rounds:
            detail = f"failed at stage '{stage}' after {rounds} fix round(s)"
            return LocalVerifyResult("failed", detail, stage, excerpt, rounds)
        rounds += 1
        print(f"Local verify failed at stage '{stage}'; fix round {rounds}.", file=sys.stderr)
        request_fix(excerpt, stage, rounds)


def _infrastructure_error(reason: str, rounds: int) -> LocalVerifyResult:
    return LocalVerifyResult("error", f"infrastructure error: {reason}", fix_rounds=rounds)
