from __future__ import annotations

import os
import re
from collections.abc import Callable
from pathlib import Path

from leitwerk.config import factory_state_dir
from leitwerk.modelprofile import load_local, write_local
from leitwerk.models import PROJECT_PHASES, PhaseConfig, ProjectPhase

ENV_VAR = "LEITWERK_PHASE"

PHASE_RULES: dict[str, str] = {
    "concept": (
        "Design the product: ideas, vision, HLRs, REQs, ADRs, glossary. No implementation: "
        "ticket, fly and task stop. Discovery, research and specification work in every phase."
    ),
    "develop": (
        "Fast features that work flawlessly for real use. Light review: check acceptance criteria "
        "and REQ behavior, happy and normal error paths, no crash or hang on realistic input. "
        "No corner case hunt: those findings are major or minor. A blocker is a missing "
        "criterion, a crash or hang on realistic input, a security problem, or a failing build "
        "or test. Re-reviews check only the delta. API stability plays no role."
    ),
    "maintain": (
        "Full review depth. Safety guarantees for any input are blockers. Re-reviews are full. "
        "Breaking a public interface is a blocker unless an ADR or spec change allows it."
    ),
}

DEVELOP_FAILING_TEST_RULE = (
    "A single failing independent test (tests/component or a holdout result) that you believe "
    "contradicts the spec is no reason to halt. Finish the work, keep the code conformant to "
    "the spec, and name the test, the spec line and your reason in the handoff summary. The "
    "reviewer decides. Halt only for a real contradiction between specs and the issue that "
    "blocks the implementation itself."
)

NO_PHASE_MESSAGE = "no phase set in this checkout: run leitwerk phase <name>"
CONCEPT_MESSAGE = "phase concept: no implementation; switch with `leitwerk phase develop`"
RENAMED_PHASES = {"pilot": "develop", "build": "develop"}


class PhaseError(ValueError):
    """The phase of this checkout is unset, invalid or forbids the requested work."""


def _local_file(repo_root: Path) -> Path:
    return factory_state_dir(repo_root) / "local.toml"


def _valid(value: object, source: str) -> ProjectPhase:
    if value in PROJECT_PHASES:
        return value
    if value in RENAMED_PHASES:
        raise PhaseError(f"{source}: `{value}` is now {RENAMED_PHASES[str(value)]}.")
    raise PhaseError(f"{source}: phase must be one of {', '.join(PROJECT_PHASES)}.")


def current_phase(repo_root: Path) -> ProjectPhase | None:
    """Phase of this checkout: the environment (set for ticket worktrees) beats local.toml.

    None means no phase is set. There is no default.
    """
    env = os.environ.get(ENV_VAR, "").strip()
    if env:
        return _valid(env, f"${ENV_VAR}")
    value = load_local(factory_state_dir(repo_root)).get("phase")
    if value is None or value == "":
        return None
    return _valid(value, str(_local_file(repo_root)))


def phase_label(repo_root: Path) -> str:
    """Phase for one-line headers; never raises."""
    try:
        return current_phase(repo_root) or "not set"
    except PhaseError:
        return "invalid"


def require_implementation_phase(repo_root: Path) -> ProjectPhase:
    """The phase for work that writes code. Unset and concept both stop the run."""
    phase = current_phase(repo_root)
    if phase is None:
        raise PhaseError(NO_PHASE_MESSAGE)
    if phase == "concept":
        raise PhaseError(CONCEPT_MESSAGE)
    return phase


def set_phase(repo_root: Path, target: ProjectPhase) -> None:
    """Write the phase to local.toml (uncommitted, per checkout)."""
    write_local(factory_state_dir(repo_root), phase=_valid(target, "phase"))


def phase_rank(phase: ProjectPhase | None) -> int:
    """Order concept < develop < maintain. A checkout without a phase ranks as concept."""
    return PROJECT_PHASES.index(phase) if phase else 0


def is_upward(current: ProjectPhase | None, target: ProjectPhase) -> bool:
    return phase_rank(target) > phase_rank(current)


_PHASE_SECTION = re.compile(r"^\[phase\][ \t]*\n.*?(?=^\[|\Z)", flags=re.M | re.S)
_DISCOVERY_SECTION = re.compile(r"^\[discovery\][ \t]*\n.*?(?=^\[|\Z)", flags=re.M | re.S)
_CURRENT_LINE = re.compile(r'^current[ \t]*=[ \t]*"([^"\n]*)"[^\n]*\n', flags=re.M)
_OLD_COMMENT = re.compile(
    r"^# (?:pilot|build): fast feature work, narrow reviews\. maintain: full review depth\.\n",
    flags=re.M,
)
_NEW_COMMENT = (
    "# Review round limits per phase. The phase itself is per checkout: leitwerk phase <name>.\n"
)
_GATE_LINES = re.compile(
    r"^(?:proposal_gate(?:_since)?[ \t]*=[^\n]*\n"
    r"|# Contract changes need an accepted proposal\. warn becomes enforce two weeks after the\n"
    r"|# day below; the maintain phase always enforces\.\n)",
    flags=re.M,
)


def _rewrite_section(text: str, pattern: re.Pattern[str], rewrite: Callable[[str], str]) -> str:
    section = pattern.search(text)
    if section is None:
        return text
    return text[: section.start()] + rewrite(section.group(0)) + text[section.end() :]


def legacy_phase(repo_root: Path) -> str | None:
    """The phase an un-migrated budgets.toml names (`pilot` is `develop`), else None."""
    path = factory_state_dir(repo_root) / "config/budgets.toml"
    if not path.is_file():
        return None
    section = _PHASE_SECTION.search(path.read_text(encoding="utf-8"))
    found = _CURRENT_LINE.search(section.group(0)) if section else None
    return RENAMED_PHASES.get(found.group(1), found.group(1)) if found else None


def migrate_phase_settings(repo_root: Path) -> list[str]:
    """Move the phase out of budgets.toml (0.23.0). Idempotent; all other bytes stay.

    `[phase] current` becomes the phase of this checkout in local.toml (pilot and build become
    develop), `pilot_review_rounds` becomes `develop_review_rounds`, and the date switch keys of
    the proposal gate go. Returns one report line per step taken.
    """
    path = factory_state_dir(repo_root) / "config/budgets.toml"
    text = path.read_text(encoding="utf-8")
    notes: list[str] = []
    moved: list[str] = []

    def phase_body(body: str) -> str:
        found = _CURRENT_LINE.search(body)
        if found is not None:
            old = found.group(1)
            new = RENAMED_PHASES.get(old, old)
            body = body[: found.start()] + body[found.end() :]
            moved.append(new)
        has_new = re.search(r"^develop_review_rounds\b", body, flags=re.M) is not None
        if not has_new:
            body, count = re.subn(
                r"^(?:pilot|build)_review_rounds\b", "develop_review_rounds", body, flags=re.M
            )
            if count:
                notes.append(
                    "Renamed pilot_review_rounds to develop_review_rounds in budgets.toml."
                )
        return _OLD_COMMENT.sub(_NEW_COMMENT, body)

    def discovery_body(body: str) -> str:
        cleaned = _GATE_LINES.sub("", body)
        if cleaned != body:
            notes.append(
                "Removed proposal_gate and proposal_gate_since from budgets.toml "
                "(the proposal gate always enforces)."
            )
        return cleaned

    new_text = _rewrite_section(text, _PHASE_SECTION, phase_body)
    new_text = _rewrite_section(new_text, _DISCOVERY_SECTION, discovery_body)
    if moved:
        state_dir = factory_state_dir(repo_root)
        if load_local(state_dir).get("phase"):
            notes.insert(
                0,
                "Removed `current` from budgets.toml; this checkout keeps its own phase "
                "from local.toml.",
            )
        else:
            write_local(state_dir, phase=moved[0])
            notes.insert(
                0,
                f"Moved the project phase to .leitwerk/local.toml of this checkout: {moved[0]}. "
                "Other checkouts have no phase until `leitwerk phase <name>` runs there.",
            )
    if new_text != text:
        path.write_text(new_text, encoding="utf-8")
    return notes


def review_round_limit(config: PhaseConfig, phase: str, max_iterations: int) -> int:
    """Rounds are limited by the phase and by the ticket iteration budget, whichever is less."""
    return min(config.review_rounds(phase), max_iterations)


def blocker_findings(findings: list[dict[str, object]]) -> list[dict[str, object]]:
    return [f for f in findings if f.get("severity") == "blocker"]


def format_blocker(finding: dict[str, object]) -> str:
    where = f" at {finding['location']}" if finding.get("location") else ""
    text = str(finding.get("actual") or finding.get("expected") or "").strip()
    return f"{finding.get('id', '?')}{where}: {' '.join(text.split())}"


def reviewer_phase_prompt(
    phase: str,
    *,
    round_no: int | None = None,
    round_limit: int | None = None,
    previous_blockers: list[dict[str, object]] | None = None,
) -> str:
    """Prompt block that tells the reviewer the phase, the round and the blockers to verify."""
    lines = [f"Project phase: {phase}. Follow rule 05-project-phase.md."]
    if round_no is not None and round_limit is not None:
        lines.append(f"Review round: {round_no} of {round_limit}.")
    if previous_blockers:
        lines.append("Previous blockers (verify these first, then review only the delta):")
        lines.extend(f"- {format_blocker(f)}" for f in previous_blockers)
    return "\n".join(lines)


def implementer_phase_prompt(phase: str) -> str:
    """Phase block for the implementer: the phase line plus the develop rule for failing tests."""
    block = reviewer_phase_prompt(phase)
    return f"{block}\n{DEVELOP_FAILING_TEST_RULE}" if phase == "develop" else block
