"""The discovery numbers shown by `leitwerk status` and the dashboard."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import date
from pathlib import Path

import yaml

from leitwerk.discovery import (
    DISCOVERY_DIR,
    RESEARCH_DIR,
    count_open_markers,
    load_event_model,
    open_hotspots,
)
from leitwerk.github import IssueThread
from leitwerk.models import GlossaryFile, HlrFile
from leitwerk.proposal import latest_package, state_of
from leitwerk.research import inspect_research

UNTRIAGED = "untriaged"


@dataclass(frozen=True)
class DiscoveryStats:
    present: bool = False  # discovery/ exists in the project
    open_markers: int = 0
    open_hotspots: int = 0
    hlrs_without_source: int = 0
    expired_research: int = 0
    proposals_read: bool = False  # False without GitHub: the proposal numbers are unknown
    open_by_route: tuple[tuple[str, int], ...] = ()
    # Every proposal by the route of its latest change package, open and closed: the history.
    routed_by_route: tuple[tuple[str, int], ...] = ()
    parked: int = 0
    parked_affected: tuple[int, ...] = ()  # proposal numbers a model change may unblock
    retro: int = 0


def _hlrs_without_source(root: Path) -> int:
    path = root / "specs/hlr.yaml"
    try:
        hlrs = HlrFile.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")) or {})
    except (OSError, yaml.YAMLError, ValueError):
        return 0
    return sum(1 for hlr in hlrs.hlr if not hlr.source)


def _glossary_terms(root: Path) -> set[str]:
    try:
        data = yaml.safe_load((root / "specs/glossary.yaml").read_text(encoding="utf-8"))
        return {t.term.lower() for t in GlossaryFile.model_validate(data).terms}
    except (OSError, yaml.YAMLError, ValueError):
        return set()


def local_stats(root: Path, today: date) -> DiscoveryStats:
    base = root / DISCOVERY_DIR
    if not base.is_dir():
        return DiscoveryStats()
    vision = base / "vision.md"
    markers = count_open_markers(vision.read_text(encoding="utf-8")) if vision.is_file() else 0
    model = load_event_model(root)
    research = sorted((root / RESEARCH_DIR).glob("*.md"))
    return DiscoveryStats(
        present=True,
        open_markers=markers,
        open_hotspots=len(open_hotspots(model)) if model else 0,
        hlrs_without_source=_hlrs_without_source(root),
        expired_research=sum(1 for p in research if inspect_research(p, today).status == "expired"),
    )


def affected_parked(root: Path, parked: Iterable[IssueThread]) -> tuple[int, ...]:
    """Parked proposals whose open question a model change may have answered.

    That is a proposal that names a hotspot which is resolved now, or that touches a glossary
    term which exists now.
    """
    model = load_event_model(root)
    resolved = {h.id for h in model.hotspots if h.status == "resolved"} if model else set()
    terms = _glossary_terms(root)
    found: list[int] = []
    for thread in parked:
        package = latest_package(thread)
        text = f"{thread.body}\n{package.open_question if package else ''}"
        named = any(spot in text for spot in resolved)
        added = package is not None and any(
            item.removeprefix("glossary:").lower() in terms
            for item in package.touched()
            if item.startswith("glossary:")
        )
        if named or added:
            found.append(thread.number)
    return tuple(sorted(found))


def with_proposals(
    root: Path,
    stats: DiscoveryStats,
    issues: Mapping[int, tuple[frozenset[str], str]],
    threads: Mapping[int, IssueThread] | None,
) -> DiscoveryStats:
    """Add the proposal numbers. `issues` maps number to (labels, state) of proposal issues;
    `threads` carries their comments and is None when those could not be read."""
    states = {number: state_of(labels, state) for number, (labels, state) in issues.items()}
    routes: Counter[str] = Counter()
    routed: Counter[str] = Counter()
    parked_threads: list[IssueThread] = []
    for number, state in sorted(states.items()):
        thread = threads.get(number) if threads is not None else None
        routed_package = latest_package(thread) if thread else None
        if routed_package is not None:
            routed[routed_package.route] += 1
        if state == "open":
            package = latest_package(thread) if thread else None
            routes[package.route if package else UNTRIAGED] += 1
        elif state == "parked" and thread is not None:
            parked_threads.append(thread)
    retro = sum(
        1
        for number, (labels, _s) in issues.items()
        if "retro" in labels and states[number] != "rejected"
    )
    return replace(
        stats,
        proposals_read=True,
        open_by_route=tuple(sorted(routes.items())),
        routed_by_route=tuple(sorted(routed.items())),
        parked=sum(1 for state in states.values() if state == "parked"),
        parked_affected=affected_parked(root, parked_threads),
        retro=retro,
    )


def format_lines(stats: DiscoveryStats) -> list[str]:
    """Lines for `leitwerk status`; empty when the project has no discovery directory."""
    if not stats.present:
        return []
    parts: list[str] = []
    if stats.proposals_read:
        open_total = sum(n for _route, n in stats.open_by_route)
        routes = ", ".join(f"{route} {n}" for route, n in stats.open_by_route)
        parts.append(f"{open_total} open proposal(s)" + (f" ({routes})" if routes else ""))
        parts.append(f"{stats.parked} parked")
    parts += [
        f"{stats.open_hotspots} open hotspot(s)",
        f"{stats.open_markers} [OPEN] marker(s) in the vision",
        f"{stats.hlrs_without_source} HLR(s) without source",
    ]
    if stats.proposals_read:
        parts.append(f"{stats.retro} retro")
    parts.append(f"{stats.expired_research} expired research")
    lines = ["Discovery: " + " | ".join(parts)]
    if stats.parked_affected:
        numbers = ", ".join(f"#{n}" for n in stats.parked_affected)
        lines.append(
            f"Parked and affected by recent model changes: {numbers} (leitwerk proposal triage N)"
        )
    return lines
