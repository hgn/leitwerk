from __future__ import annotations

import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from leitwerk.config import factory_state_dir, load_implementation_profile
from leitwerk.podman import checkout_ticket_worktree, cleanup_ticket_worktree

RunClass = Literal["passed", "behavioral_failure", "build_or_setup_error"]
ProbeVerdict = Literal[
    "verified_fail_to_pass",
    "base_passed_unexpectedly",
    "base_build_or_setup_error",
    "fix_failed",
    "missing_regression_test",
    "no_test_command",
]

_BUILD_OR_SETUP_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\b(?:SyntaxError|IndentationError|ImportError|ModuleNotFoundError)\b"),
    re.compile(r"\b(?:NameError|AttributeError: module .* has no attribute)\b"),
    re.compile(r"\berror\[E\d+\]:|could not compile\b"),
    re.compile(r"\bcannot find package\b|\bbuild failed\b|\bundefined:\s+\w+"),
    re.compile(r"\bCannot find module\b|\bTS2307\b|\bTSError\b"),
    re.compile(r"\bcommand not found\b|\bNo such file or directory\b"),
)

_TEST_FILE_RE = re.compile(
    r"(^|/)(tests?/|test_[^/]+\.py$|[^/]+_test\.(py|go|rs|cpp|cc|c)$|"
    r"[^/]+\.(test|spec)\.(ts|tsx|js|jsx)$|[^/]+Test\.java$)"
)


@dataclass(frozen=True)
class RegressionProbeResult:
    verdict: ProbeVerdict
    reproduction_verified: bool
    test_files: tuple[str, ...]
    command: tuple[str, ...]
    base_exit_code: int | None = None
    base_class: RunClass | None = None
    base_output: str = ""
    fix_exit_code: int | None = None
    fix_class: RunClass | None = None
    fix_output: str = ""

    def format_for_reviewer(self) -> str:
        lines = [
            "### Independent Bugfix Regression Probe (Base vs. Fix)",
            f"- **Verdict:** `{self.verdict}` (reproduction_verified={self.reproduction_verified})",
            f"- **Regression test files:** {', '.join(self.test_files) or 'none'}",
            f"- **Command:** `{' '.join(self.command) or 'unconfigured'}`",
        ]
        if self.base_exit_code is not None:
            lines.append(
                f"- **Run 1 (Base / defective commit):** exit={self.base_exit_code}, "
                f"class=`{self.base_class}`"
            )
            if self.base_output:
                lines.append(f"  Output: `{self.base_output[:400]}`")
        if self.fix_exit_code is not None:
            lines.append(
                f"- **Run 2 (Fixed workspace):** exit={self.fix_exit_code}, "
                f"class=`{self.fix_class}`"
            )
            if self.fix_output:
                lines.append(f"  Output: `{self.fix_output[:400]}`")
        return "\n".join(lines)


def is_test_file(rel_path: str) -> bool:
    return _TEST_FILE_RE.search(rel_path.replace("\\", "/")) is not None


def classify_test_run(returncode: int, output: str, *, is_pytest: bool = False) -> RunClass:
    """Distinguish real behavioral test failures from build, import, or setup errors."""
    if returncode == 0:
        return "passed"
    if is_pytest and returncode in {2, 3, 4, 5}:
        return "build_or_setup_error"
    for pat in _BUILD_OR_SETUP_PATTERNS:
        if pat.search(output):
            return "build_or_setup_error"
    return "behavioral_failure"


def _run_cmd(argv: list[str], cwd: Path) -> tuple[int, str]:
    try:
        proc = subprocess.run(
            argv,
            cwd=str(cwd),
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError as exc:
        return 127, f"command not found or OS error: {exc}"
    combined = "\n".join(part for part in (proc.stdout, proc.stderr) if part).strip()
    return proc.returncode, combined


def run_fail_to_pass_probe(
    repo_root: Path,
    *,
    changed_files: list[str],
    test_command: list[str] | None = None,
    base_ref: str = "HEAD",
) -> RegressionProbeResult:
    """Run new/changed regression tests on both unfixed base commit and fixed workspace."""
    test_files = tuple(sorted(f for f in changed_files if is_test_file(f)))
    if not test_files:
        return RegressionProbeResult(
            verdict="missing_regression_test",
            reproduction_verified=False,
            test_files=(),
            command=tuple(test_command or ()),
        )

    argv = list(test_command) if test_command else []
    if not argv and (factory_state_dir(repo_root) / "config/implementation.toml").is_file():
        steps = load_implementation_profile(repo_root).commands.steps("unit_test")
        if steps:
            argv = list(steps[0])
    if not argv:
        return RegressionProbeResult(
            verdict="no_test_command",
            reproduction_verified=False,
            test_files=test_files,
            command=(),
        )

    is_pytest = any("pytest" in tok for tok in argv)

    # Run 1: Copy ONLY the new/changed test files onto the unfixed base commit worktree.
    wt_dir = checkout_ticket_worktree(repo_root, "repro-base", base_ref=base_ref)
    try:
        for rel in test_files:
            src = repo_root / rel
            dst = wt_dir / rel
            if src.is_file():
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
        base_rc, base_out = _run_cmd(argv, wt_dir)
    finally:
        cleanup_ticket_worktree(repo_root, wt_dir, force=True)
    base_cls = classify_test_run(base_rc, base_out, is_pytest=is_pytest)

    # Run 2: Run the exact same test command against the fixed workspace.
    fix_rc, fix_out = _run_cmd(argv, repo_root)
    fix_cls = classify_test_run(fix_rc, fix_out, is_pytest=is_pytest)

    if fix_cls != "passed":
        verdict: ProbeVerdict = "fix_failed"
        verified = False
    elif base_cls == "passed":
        verdict = "base_passed_unexpectedly"
        verified = False
    elif base_cls == "build_or_setup_error":
        verdict = "base_build_or_setup_error"
        verified = False
    else:
        verdict = "verified_fail_to_pass"
        verified = True

    return RegressionProbeResult(
        verdict=verdict,
        reproduction_verified=verified,
        test_files=test_files,
        command=tuple(argv),
        base_exit_code=base_rc,
        base_class=base_cls,
        base_output=base_out,
        fix_exit_code=fix_rc,
        fix_class=fix_cls,
        fix_output=fix_out,
    )
