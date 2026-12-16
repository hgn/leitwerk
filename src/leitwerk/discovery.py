"""Schema and checks for discovery/events.yaml and discovery/vision.md."""

from __future__ import annotations

import re
from pathlib import Path

import yaml
from pydantic import Field

from leitwerk.models import GlossaryFile, HlrFile, RequirementsFile, StrictModel

DISCOVERY_DIR = "discovery"
OPEN_MARKER = "[OPEN]"
INITIATIVES_DIR = f"{DISCOVERY_DIR}/initiatives"
RESEARCH_DIR = f"{DISCOVERY_DIR}/research"
TEMPLATE_DIR = Path(__file__).resolve().parent / "templates" / DISCOVERY_DIR
# Templates the tool renders itself. They are never copied into a project.
RENDERED_TEMPLATES: frozenset[str] = frozenset({"initiative.md", "research.md"})


def read_template(name: str) -> str:
    return (TEMPLATE_DIR / name).read_text(encoding="utf-8")


def fill_template(template: str, values: dict[str, str]) -> str:
    for key, value in values.items():
        template = template.replace(f"{{{{{key}}}}}", value)
    return template


PREFIXES: dict[str, str] = {
    "events": "EVT-",
    "commands": "CMD-",
    "actors": "ACT-",
    "external_systems": "EXT-",
    "policies": "POL-",
    "read_models": "RM-",
    "hotspots": "HS-",
    "aggregates": "AGG-",
    "bounded_contexts": "BC-",
}


class Actor(StrictModel):
    id: str = Field(min_length=1)
    name: str = Field(min_length=1)


class Command(StrictModel):
    id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    actor: str | None = None
    rules: list[str] = Field(default_factory=list)


class Event(StrictModel):
    id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    command: str | None = None
    policy: str | None = None
    origin: str | None = None
    pivotal: bool = False


class Policy(StrictModel):
    id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    when: str = Field(min_length=1)
    then: str = Field(min_length=1)


class ReadModel(StrictModel):
    id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    fed_by: list[str] = Field(default_factory=list)
    used_by: list[str] = Field(default_factory=list)


class Hotspot(StrictModel):
    id: str = Field(min_length=1)
    question: str = Field(min_length=1)
    status: str = "open"
    refs: list[str] = Field(default_factory=list)
    resolution: str | None = None


class Flow(StrictModel):
    name: str = Field(min_length=1)
    events: list[str] = Field(default_factory=list)


class Aggregate(StrictModel):
    id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    commands: list[str] = Field(default_factory=list)
    events: list[str] = Field(default_factory=list)


class BoundedContext(StrictModel):
    id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    aggregates: list[str] = Field(default_factory=list)


class EventModel(StrictModel):
    version: int = 1
    actors: list[Actor] = Field(default_factory=list)
    external_systems: list[Actor] = Field(default_factory=list)
    commands: list[Command] = Field(default_factory=list)
    events: list[Event] = Field(default_factory=list)
    policies: list[Policy] = Field(default_factory=list)
    read_models: list[ReadModel] = Field(default_factory=list)
    hotspots: list[Hotspot] = Field(default_factory=list)
    flows: list[Flow] = Field(default_factory=list)
    aggregates: list[Aggregate] = Field(default_factory=list)
    bounded_contexts: list[BoundedContext] = Field(default_factory=list)


def count_open_markers(vision_text: str) -> int:
    return vision_text.count(OPEN_MARKER)


def vision_is_empty(root: Path) -> bool:
    """True while vision.md exists and every section body is still just `[OPEN]`."""
    path = root / DISCOVERY_DIR / "vision.md"
    if not path.is_file():
        return False
    bodies: list[list[str]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("## "):
            bodies.append([])
        elif bodies and line.strip():
            bodies[-1].append(line.strip())
    return bool(bodies) and all(body == [OPEN_MARKER] for body in bodies)


def _collect_ids(model: EventModel) -> tuple[dict[str, str], list[str]]:
    """Map every ID to its list name; report duplicates and wrong prefixes."""
    errors: list[str] = []
    seen: dict[str, str] = {}
    for kind, prefix in PREFIXES.items():
        items: list[Actor | Command | Event | Policy | ReadModel | Hotspot | Aggregate]
        items = list(getattr(model, kind))
        for item in items:
            if not item.id.startswith(prefix):
                errors.append(f"events.yaml: {kind} ID '{item.id}' must start with {prefix}")
            if item.id in seen:
                errors.append(f"events.yaml: duplicate ID {item.id}")
            seen[item.id] = kind
    return seen, errors


def _check_ref(
    errors: list[str], owner: str, field: str, ref: str, ids: dict[str, str], kind: str
) -> None:
    if ref not in ids:
        errors.append(f"events.yaml: {owner} {field} '{ref}' does not resolve to any ID")
    elif ids[ref] != kind:
        errors.append(f"events.yaml: {owner} {field} '{ref}' is not in {kind}")


def check_event_model(model: EventModel, glossary: GlossaryFile | None) -> list[str]:
    ids, errors = _collect_ids(model)
    for event in model.events:
        triggers = [t for t in (event.command, event.policy, event.origin) if t]
        if not triggers:
            errors.append(
                f"events.yaml: {event.id} has no trigger (set command, policy or origin: time)"
            )
        if len(triggers) > 1:
            errors.append(f"events.yaml: {event.id} has more than one trigger")
        if event.origin is not None and event.origin != "time":
            errors.append(f"events.yaml: {event.id} origin must be 'time', got '{event.origin}'")
        if event.command:
            _check_ref(errors, event.id, "command", event.command, ids, "commands")
        if event.policy:
            _check_ref(errors, event.id, "policy", event.policy, ids, "policies")
    for command in model.commands:
        if command.actor:
            _check_ref(errors, command.id, "actor", command.actor, ids, "actors")
    for policy in model.policies:
        _check_ref(errors, policy.id, "when", policy.when, ids, "events")
        _check_ref(errors, policy.id, "then", policy.then, ids, "commands")
    for rm in model.read_models:
        for ref in rm.fed_by:
            _check_ref(errors, rm.id, "fed_by", ref, ids, "events")
        for ref in rm.used_by:
            _check_ref(errors, rm.id, "used_by", ref, ids, "actors")
    for spot in model.hotspots:
        if spot.status not in {"open", "resolved"}:
            errors.append(f"events.yaml: {spot.id} status must be open or resolved")
        if spot.status == "resolved" and not spot.resolution:
            errors.append(f"events.yaml: resolved {spot.id} needs a resolution")
        for ref in spot.refs:
            if ref not in ids:
                errors.append(f"events.yaml: {spot.id} refs '{ref}' does not resolve to any ID")
    for flow in model.flows:
        for ref in flow.events:
            _check_ref(errors, f"flow '{flow.name}'", "event", ref, ids, "events")
    for agg in model.aggregates:
        for ref in agg.commands:
            _check_ref(errors, agg.id, "commands", ref, ids, "commands")
        for ref in agg.events:
            _check_ref(errors, agg.id, "events", ref, ids, "events")
    for ctx in model.bounded_contexts:
        for ref in ctx.aggregates:
            _check_ref(errors, ctx.id, "aggregates", ref, ids, "aggregates")
    if glossary is not None:
        errors.extend(_alias_errors(model, glossary))
    return errors


def _alias_errors(model: EventModel, glossary: GlossaryFile) -> list[str]:
    errors: list[str] = []
    named = [(e.id, e.name) for e in model.events] + [(c.id, c.name) for c in model.commands]
    for term in glossary.terms:
        for alias in term.forbidden_aliases:
            if not alias.strip():
                continue
            pattern = re.compile(rf"\b{re.escape(alias)}\b", re.IGNORECASE)
            errors.extend(
                f"events.yaml: {ident} name '{name}' uses forbidden alias '{alias}' "
                f"(use '{term.term}')"
                for ident, name in named
                if pattern.search(name)
            )
    return errors


def validate_discovery(root: Path) -> tuple[list[str], list[str]]:
    """Return (errors, info lines) for the discovery directory of a project."""
    errors: list[str] = []
    info: list[str] = []
    base = root / DISCOVERY_DIR
    vision = base / "vision.md"
    if vision.is_file():
        open_count = count_open_markers(vision.read_text(encoding="utf-8"))
        info.append(f"discovery/vision.md: {open_count} {OPEN_MARKER} marker(s) left")
    events = base / "events.yaml"
    if not events.is_file():
        return errors, info
    try:
        model = EventModel.model_validate(yaml.safe_load(events.read_text(encoding="utf-8")) or {})
    except (yaml.YAMLError, ValueError) as exc:
        return [f"Invalid discovery/events.yaml: {exc}"], info
    glossary = None
    glossary_path = root / "specs/glossary.yaml"
    if glossary_path.is_file():
        try:
            glossary = GlossaryFile.model_validate(
                yaml.safe_load(glossary_path.read_text(encoding="utf-8"))
            )
        except (yaml.YAMLError, ValueError):
            glossary = None  # validate_specs reports the broken glossary itself
    errors.extend(check_event_model(model, glossary))
    open_spots = sum(1 for h in model.hotspots if h.status == "open")
    info.append(f"discovery/events.yaml: {open_spots} open hotspot(s)")
    return errors, info


_GOAL_ID = re.compile(r"\bVIS-G(\d+)\b")
_SOURCE_FORMS = (
    re.compile(r"VIS-G\d+"),
    re.compile(r"PROP-\d+"),
    re.compile(r"INIT-[a-z0-9]+(?:-[a-z0-9]+)*"),
)
_DOMAIN_FORMS = re.compile(r"(?:CMD|EVT)-\S+")


def vision_goal_ids(root: Path) -> set[str]:
    """Anchors `VIS-G<n>` written in the Goals section of vision.md."""
    path = root / DISCOVERY_DIR / "vision.md"
    if not path.is_file():
        return set()
    goals: list[str] = []
    in_goals = False
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("## "):
            in_goals = line[3:].strip().lower() == "goals"
        elif in_goals:
            goals.append(line)
    return {f"VIS-G{n}" for n in _GOAL_ID.findall("\n".join(goals))}


def load_event_model(root: Path) -> EventModel | None:
    """The parsed events.yaml, or None when it is absent or invalid (validate reports that)."""
    path = root / DISCOVERY_DIR / "events.yaml"
    if not path.is_file():
        return None
    try:
        return EventModel.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")) or {})
    except (yaml.YAMLError, ValueError):
        return None


def check_contract_links(root: Path, hlr_file: HlrFile, req_file: RequirementsFile) -> list[str]:
    """Resolve `source` of HLRs and `domain_ref` of REQs. PROP-<n> is checked by format only."""
    errors: list[str] = []
    goals = vision_goal_ids(root)
    initiatives = {p.stem for p in (root / INITIATIVES_DIR).glob("*.md")}
    for hlr in hlr_file.hlr:
        for ref in hlr.source:
            if not any(form.fullmatch(ref) for form in _SOURCE_FORMS):
                errors.append(f"{hlr.id}: source '{ref}' must be VIS-G<n>, PROP-<n> or INIT-<slug>")
            elif ref.startswith("VIS-G") and ref not in goals:
                errors.append(f"{hlr.id}: source '{ref}' has no anchor in the goals of vision.md")
            elif ref.startswith("INIT-") and ref.removeprefix("INIT-") not in initiatives:
                errors.append(f"{hlr.id}: source '{ref}' has no brief {INITIATIVES_DIR}/<slug>.md")
    model: EventModel | None = None
    loaded = False
    for req in req_file.requirements:
        for ref in req.domain_ref:
            if not _DOMAIN_FORMS.fullmatch(ref):
                errors.append(f"{req.id}: domain_ref '{ref}' must be CMD-<name> or EVT-<name>")
                continue
            if not loaded:
                model, loaded = load_event_model(root), True
            known = (
                {c.id for c in model.commands} | {e.id for e in model.events} if model else set()
            )
            if ref not in known:
                errors.append(f"{req.id}: domain_ref '{ref}' is not in discovery/events.yaml")
    return errors


def open_hotspots(model: EventModel) -> list[Hotspot]:
    return [spot for spot in model.hotspots if spot.status == "open"]


def hotspots_touching(
    model: EventModel, hlr_file: HlrFile, req_file: RequirementsFile
) -> dict[str, list[str]]:
    """HLR ID to the open hotspots that touch it.

    A hotspot touches an HLR when its text names the HLR, or when one of its refs is the
    `domain_ref` of a REQ derived from that HLR.
    """
    refs_by_hlr: dict[str, set[str]] = {}
    for req in req_file.requirements:
        refs_by_hlr.setdefault(req.parent_id, set()).update(req.domain_ref)
    found: dict[str, list[str]] = {}
    for hlr in hlr_file.hlr:
        for spot in open_hotspots(model):
            named = hlr.id in spot.question or hlr.id in (spot.resolution or "")
            if named or set(spot.refs) & refs_by_hlr.get(hlr.id, set()):
                found.setdefault(hlr.id, []).append(spot.id)
    return found
