from __future__ import annotations

import fnmatch
import os
import re
import subprocess
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from leitwerk.config import load_budgets_config, load_fitness_config
from leitwerk.models import DEFAULT_STAGING_EXCLUDES, PhaseConfig, ProjectPhase

_IGNORED_DIRS: frozenset[str] = frozenset(DEFAULT_STAGING_EXCLUDES)

_SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("aws-access-key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("github-token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{36}|github_pat_[A-Za-z0-9_]{20,})\b")),
    ("private-key-block", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----")),
    ("anthropic-api-key", re.compile(r"\bsk-ant-[A-Za-z0-9\-_]{20,}\b")),
    ("openai-api-key", re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9]{32,}\b")),
)


@dataclass(frozen=True)
class FitnessViolation:
    rule_id: str
    category: str
    path: str
    line: int | None
    message: str

    def format_line(self) -> str:
        loc = f"{self.path}:{self.line}" if self.line is not None else self.path
        return f"[{self.category}:{self.rule_id}] {loc} - {self.message}"


@dataclass
class FitnessReport:
    checked_files: int = 0
    max_observed_lines: int = 0
    violations: list[FitnessViolation] = field(default_factory=list)
    command_results: list[tuple[str, int]] = field(default_factory=list)
    warnings: list[FitnessViolation] = field(default_factory=list)
    phase: ProjectPhase = "maintain"

    @property
    def ok(self) -> bool:
        return not self.violations

    def format_feedback(self) -> str:
        return "\n".join(v.format_line() for v in self.violations)

    @property
    def size_violations(self) -> list[FitnessViolation]:
        return [v for v in self.violations if v.category == "size"]

    def format_warnings(self) -> str:
        return "".join(f"\nWARNING: {warning.format_line()}" for warning in self.warnings)


def _file_lines_guidance(target: int) -> str:
    return f"Aim to keep implementation files under {target} lines; split when natural."


def implementer_fitness_prompt(repo_root: Path) -> str:
    return _file_lines_guidance(load_fitness_config(repo_root).size_limits.pilot_target_file_lines)


def _glob_to_regex(pattern: str) -> re.Pattern[str]:
    """Compile a POSIX glob supporting '**', '*', and '?' (compatible with Python 3.12+)."""
    parts: list[str] = ["^"]
    i = 0
    n = len(pattern)
    while i < n:
        ch = pattern[i]
        if ch == "*" and i + 1 < n and pattern[i + 1] == "*":
            if i + 2 < n and pattern[i + 2] == "/":
                parts.append("(?:.*/)?")
                i += 3
            else:
                parts.append(".*")
                i += 2
        elif ch == "*":
            parts.append("[^/]*")
            i += 1
        elif ch == "?":
            parts.append("[^/]")
            i += 1
        else:
            parts.append(re.escape(ch))
            i += 1
    parts.append("$")
    return re.compile("".join(parts))


def _matches_any_glob(rel_posix: str, patterns: list[str]) -> bool:
    for pat in patterns:
        norm = pat.strip().lstrip("./")
        if not norm:
            continue
        if "/" not in norm and "**" not in norm:
            if fnmatch.fnmatch(Path(rel_posix).name, norm):
                return True
        elif _glob_to_regex(norm).match(rel_posix):
            return True
    return False


def _iter_source_files(
    repo_root: Path,
    roots: Sequence[str],
) -> list[Path]:
    files: list[Path] = []
    for rel_root in roots:
        base = repo_root / rel_root
        if not base.is_dir():
            continue
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = sorted(d for d in dirnames if d not in _IGNORED_DIRS)
            cur = Path(dirpath)
            for name in sorted(filenames):
                fp = cur / name
                if fp.is_file() and not fp.is_symlink():
                    files.append(fp)
    return files


def _read_text_if_source(path: Path) -> str | None:
    try:
        raw = path.read_bytes()
    except OSError:
        return None
    if b"\x00" in raw[:4096]:
        return None
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return None


def run_fitness_checks(
    repo_root: Path,
    *,
    run_commands: bool = True,
    phase: ProjectPhase | None = None,
) -> FitnessReport:
    """Run deterministic architectural fitness functions and secret scans on the scan roots."""
    cfg = load_fitness_config(repo_root)
    if phase is None:
        try:
            phase = load_budgets_config(repo_root).phase.current
        except FileNotFoundError:
            phase = PhaseConfig().current
    limits = cfg.size_limits
    max_lines = limits.pilot_max_file_lines if phase == "pilot" else limits.max_file_lines
    warning_threshold = limits.pilot_target_file_lines if phase == "pilot" else max_lines
    cap_label = "pilot cap" if phase == "pilot" else "limit"
    report = FitnessReport(phase=phase)

    compiled_boundaries: list[tuple[str, str, list[str], list[str], list[re.Pattern[str]]]] = [
        (
            rule.id,
            rule.description or f"Forbidden import or reference matching boundary rule {rule.id}",
            rule.paths,
            rule.exclude_paths,
            [re.compile(p) for p in rule.forbid_patterns],
        )
        for rule in cfg.boundary_rules
    ]
    compiled_patterns: list[tuple[str, str, list[str], list[str], list[re.Pattern[str]]]] = [
        (
            rule.id,
            rule.description or f"Forbidden pattern matching rule {rule.id}",
            rule.paths,
            rule.exclude_paths,
            [re.compile(p) for p in rule.forbid_patterns],
        )
        for rule in cfg.pattern_rules
    ]

    for file_path in _iter_source_files(repo_root, cfg.scan_roots):
        rel = file_path.relative_to(repo_root).as_posix()
        text = _read_text_if_source(file_path)
        if text is None:
            continue
        report.checked_files += 1
        lines = text.splitlines()
        line_count = len(lines)
        if line_count > report.max_observed_lines:
            report.max_observed_lines = line_count

        # 1. File size limit (prevents agent-generated god files)
        if (
            rel.startswith("implementation/")
            and line_count > warning_threshold
            and not _matches_any_glob(rel, limits.exclude_globs)
        ):
            if line_count > max_lines:
                report.violations.append(
                    FitnessViolation(
                        rule_id="max-file-lines",
                        category="size",
                        path=rel,
                        line=None,
                        message=(
                            f"File has {line_count} lines ({cap_label}: {max_lines}). "
                            "Split into focused modules."
                        ),
                    )
                )
            else:
                report.warnings.append(
                    FitnessViolation(
                        rule_id="file-lines-target",
                        category="size",
                        path=rel,
                        line=None,
                        message=f"File has {line_count} lines. "
                        + _file_lines_guidance(limits.pilot_target_file_lines),
                    )
                )

        # 2. Built-in deterministic secret scanner
        if cfg.security.block_secrets:
            for idx, line in enumerate(lines, start=1):
                for sec_id, pat in _SECRET_PATTERNS:
                    if pat.search(line):
                        report.violations.append(
                            FitnessViolation(
                                rule_id=sec_id,
                                category="secret",
                                path=rel,
                                line=idx,
                                message=f"Possible hardcoded secret ({sec_id}) detected.",
                            )
                        )

        # 3. Declarative ADR layer / module boundary rules
        for rule_id, desc, paths, excludes, regexes in compiled_boundaries:
            if not _matches_any_glob(rel, paths):
                continue
            if excludes and _matches_any_glob(rel, excludes):
                continue
            for idx, line in enumerate(lines, start=1):
                for pat in regexes:
                    if pat.search(line):
                        report.violations.append(
                            FitnessViolation(
                                rule_id=rule_id,
                                category="boundary",
                                path=rel,
                                line=idx,
                                message=desc,
                            )
                        )
                        break

        # 4. Declarative anti-pattern rules
        for rule_id, desc, paths, excludes, regexes in compiled_patterns:
            if not _matches_any_glob(rel, paths):
                continue
            if excludes and _matches_any_glob(rel, excludes):
                continue
            for idx, line in enumerate(lines, start=1):
                for pat in regexes:
                    if pat.search(line):
                        report.violations.append(
                            FitnessViolation(
                                rule_id=rule_id,
                                category="pattern",
                                path=rel,
                                line=idx,
                                message=desc,
                            )
                        )
                        break

    # 5. Optional native language fitness tool checks
    if run_commands:
        for cmd_rule in cfg.command_checks:
            proc = subprocess.run(
                cmd_rule.command,
                cwd=str(repo_root),
                capture_output=True,
                text=True,
                check=False,
            )
            report.command_results.append((cmd_rule.id, proc.returncode))
            if proc.returncode != 0:
                detail = (proc.stderr or proc.stdout).strip().splitlines()
                tail = detail[-1][:180] if detail else f"exit code {proc.returncode}"
                report.violations.append(
                    FitnessViolation(
                        rule_id=cmd_rule.id,
                        category="command",
                        path=" ".join(cmd_rule.command),
                        line=None,
                        message=f"{cmd_rule.description or 'Command check failed'}: {tail}",
                    )
                )

    return report
