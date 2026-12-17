"""The summary `leitwerk phase` prints: what each switch needs and what is running.

It never calls an agent. GitHub reads are allowed and degrade to "unknown" when they fail.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from leitwerk import phasechecks as pc
from leitwerk.checkflow import CONCEPT_LABEL, open_issues
from leitwerk.conceptcheck import concept_state
from leitwerk.models import PROJECT_PHASES, ProjectPhase
from leitwerk.phase import phase_rank
from leitwerk.qualitycheck import QualityScope
from leitwerk.qualityrating import rating_split

UNKNOWN_OFFLINE = "unknown (GitHub not reachable)"
UNKNOWN_FLAG = "unknown (--no-github)"
LABEL_WIDTH = 13


def concept_need(root: Path, *, github: bool) -> str:
    """Words for the open part of the concept check; empty when it would pass at once."""
    try:
        state = concept_state(root)
    except pc.PhaseChecksError as exc:
        return f"concept check blocked: unreadable contract ({exc})"
    parts = []
    if state.changed:
        parts.append(f"{len(state.changed)} element(s) changed")
    if state.discovery_changed:
        parts.append("discovery changed")
    if state.freeze_needed:
        parts.append("baseline freeze needed")
    if parts:
        return "concept check open: " + ", ".join(parts)
    if not github:
        return UNKNOWN_FLAG
    try:
        findings = open_issues(root, CONCEPT_LABEL)
    except RuntimeError:
        return UNKNOWN_OFFLINE
    return f"concept check open: {len(findings)} open finding(s)" if findings else ""


def quality_need(root: Path, scope_fn: Callable[[Path], QualityScope], *, github: bool) -> str:
    if not github:
        return UNKNOWN_FLAG
    try:
        scope = scope_fn(root)
    except (RuntimeError, pc.PhaseChecksError):
        return UNKNOWN_OFFLINE
    if scope.clean:
        return ""
    return (
        f"quality check open for {len(scope.reqs)} REQs{_rating_text(root, scope)}, "
        f"{len(scope.changes)} changes without REQ"
    )


def _rating_text(root: Path, scope: QualityScope) -> str:
    """ " (rated: ...)" for the open REQs when any has a rating; empty before the first one."""
    split = rating_split(pc.load_phase_checks(root), pc.element_hashes(root), scope.reqs)
    if split["unrated"] == len(scope.reqs):
        return ""
    parts = [f"{split[name]} {name}" for name in pc.RATINGS]
    if split["unrated"]:
        parts.append(f"{split['unrated']} not rated")
    heavy = split["gaps"] + split["none"]
    return f" (rated: {', '.join(parts)}; {heavy} need a full check)"


def running_text(root: Path, running_fn: Callable[[Path], list[str]], *, github: bool) -> str:
    if not github:
        return UNKNOWN_FLAG
    try:
        items = running_fn(root)
    except RuntimeError:
        return UNKNOWN_OFFLINE
    return "; ".join(items) if items else "none"


def summary_lines(
    root: Path,
    current: ProjectPhase | None,
    *,
    github: bool,
    running_fn: Callable[[Path], list[str]],
    scope_fn: Callable[[Path], QualityScope],
) -> list[str]:
    rank = phase_rank(current)
    lines = []
    concept: str | None = None
    quality: str | None = None
    for target in PROJECT_PHASES:
        target_rank = PROJECT_PHASES.index(target)
        if target_rank == rank:
            continue
        if target_rank < rank:
            text = "free"
        else:
            parts = []
            if rank < 1 <= target_rank:
                concept = concept if concept is not None else concept_need(root, github=github)
                parts.append(concept)
            if target == "maintain":
                quality = (
                    quality if quality is not None else quality_need(root, scope_fn, github=github)
                )
                parts.append(quality)
            text = "; ".join(part for part in parts if part) or "free"
        lines.append(f"{f'To {target}:':<{LABEL_WIDTH}}{text}")
    lines.append(f"{'Running:':<{LABEL_WIDTH}}{running_text(root, running_fn, github=github)}")
    return lines
