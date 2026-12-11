from __future__ import annotations

import re
from pathlib import Path

from leitwerk.config import factory_state_dir, load_budgets_config
from leitwerk.models import PhaseConfig, ProjectPhase

PHASE_RULES: dict[str, str] = {
    "build": (
        "Fast feature work. A blocker is only a missing acceptance criterion or REQ behavior "
        "for realistic input, a crash or hang on realistic input, a security problem, or a "
        "failing build or test. Exotic input findings are major or minor. Re-reviews check "
        "only the delta since the last review."
    ),
    "maintain": (
        "Full review depth. Safety guarantees for any input are blockers. Re-reviews are full."
    ),
}

PHASE_TABLE = (
    "[phase]\n"
    "# build: fast feature work, narrow reviews. maintain: full review depth.\n"
    'current = "build"\n'
    "build_review_rounds = 2\n"
    "maintain_review_rounds = 4\n"
)

_PHASE_SECTION = re.compile(r"^\[phase\][ \t]*\n.*?(?=^\[|\Z)", flags=re.M | re.S)
_CURRENT_LINE = re.compile(r'^current[ \t]*=[ \t]*"[^"\n]*"', flags=re.M)


def _budgets_path(repo_root: Path) -> Path:
    return factory_state_dir(repo_root) / "config/budgets.toml"


def ensure_phase_table(repo_root: Path) -> bool:
    """Append the [phase] table (default build) when budgets.toml lacks it."""
    path = _budgets_path(repo_root)
    text = path.read_text(encoding="utf-8")
    if _PHASE_SECTION.search(text):
        return False
    if text and not text.endswith("\n"):
        text += "\n"
    sep = "\n" if text else ""
    path.write_text(f"{text}{sep}{PHASE_TABLE}", encoding="utf-8")
    return True


def set_phase(repo_root: Path, target: ProjectPhase) -> PhaseConfig:
    """Rewrite only the `current` line of [phase]; every other byte stays as it was."""
    ensure_phase_table(repo_root)
    path = _budgets_path(repo_root)
    text = path.read_text(encoding="utf-8")
    section = _PHASE_SECTION.search(text)
    if section is None:  # ensure_phase_table just created it
        raise RuntimeError(f"{path}: [phase] table missing.")
    body, count = _CURRENT_LINE.subn(f'current = "{target}"', section.group(0), count=1)
    if count == 0:
        body = body.replace("[phase]\n", f'[phase]\ncurrent = "{target}"\n', 1)
    path.write_text(text[: section.start()] + body + text[section.end() :], encoding="utf-8")
    return load_budgets_config(repo_root).phase


def review_round_limit(phase: PhaseConfig, max_iterations: int) -> int:
    """Rounds are limited by the phase and by the ticket iteration budget, whichever is less."""
    return min(phase.review_rounds, max_iterations)


def blocker_findings(findings: list[dict[str, object]]) -> list[dict[str, object]]:
    return [f for f in findings if f.get("severity") == "blocker"]


def format_blocker(finding: dict[str, object]) -> str:
    where = f" at {finding['location']}" if finding.get("location") else ""
    text = str(finding.get("actual") or finding.get("expected") or "").strip()
    return f"{finding.get('id', '?')}{where}: {' '.join(text.split())}"


def reviewer_phase_prompt(
    phase: PhaseConfig,
    *,
    round_no: int | None = None,
    round_limit: int | None = None,
    previous_blockers: list[dict[str, object]] | None = None,
) -> str:
    """Prompt block that tells the reviewer the phase, the round and the blockers to verify."""
    lines = [f"Project phase: {phase.current}. Follow rule 05-project-phase.md."]
    if round_no is not None and round_limit is not None:
        lines.append(f"Review round: {round_no} of {round_limit}.")
    if previous_blockers:
        lines.append("Previous blockers (verify these first, then review only the delta):")
        lines.extend(f"- {format_blocker(f)}" for f in previous_blockers)
    return "\n".join(lines)
