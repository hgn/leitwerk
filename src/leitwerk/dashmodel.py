"""What the dashboard tabs share: display states, milestone groups and per-ticket flow numbers."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime
from itertools import pairwise

from leitwerk import modelspec
from leitwerk.flowdata import PROJECT_STREAM, Run, stream_of, timed_runs
from leitwerk.metrics import TicketRunMetric, latest_efforts
from leitwerk.status import MilestoneInfo, ProjectSnapshot, TicketStatus

STATES = ("open", "progress", "review", "done", "blocked")
STATE_LABEL = {
    "open": "Open",
    "progress": "In progress",
    "review": "In review",
    "done": "Done",
    "blocked": "Blocked",
}
_FROM_STATUS = {
    "open": "open",
    "in-progress": "progress",
    "in-review": "review",
    "done": "done",
    "halted": "blocked",
}
KINDS = ("slice", "defect", "task", "clarification", "other", "internal")


def state_key(status: str) -> str:
    return _FROM_STATUS.get(status, "open")


def state_of(item: TicketStatus) -> str:
    """Board state; a blocked or halt label wins over the closed state."""
    return "blocked" if item.blocked_label else state_key(item.status)


def all_items(snap: ProjectSnapshot) -> list[TicketStatus]:
    items = [*snap.tickets, *snap.work_items, *snap.internal_items]
    return sorted(items, key=lambda t: int(t.number))


def count_states(items: list[TicketStatus]) -> dict[str, int]:
    counts = Counter(state_of(i) for i in items)
    return {s: counts[s] for s in STATES}


@dataclass(frozen=True)
class MilestoneGroup:
    title: str
    kind: str  # current, open, finished, backlog, none
    info: MilestoneInfo | None
    items: tuple[TicketStatus, ...]

    @property
    def finished_on_open(self) -> bool:
        return self.kind == "finished" and self.info is not None and self.info.state == "open"

    @property
    def tag(self) -> str:
        if self.finished_on_open:
            return "finished, open on GitHub"
        return {"none": "no milestone"}.get(self.kind, self.kind)


def milestone_groups(snap: ProjectSnapshot) -> list[MilestoneGroup]:
    """Current first, then other open ones, finished ones, backlog, and issues without any."""
    by_title: dict[str, list[TicketStatus]] = {}
    for item in all_items(snap):
        by_title.setdefault(item.milestone, []).append(item)
    infos = {m.title: m for m in snap.milestones}
    titles = sorted({*infos, *(t for t in by_title if t)}, key=lambda t: _number(infos.get(t)))
    unfinished = [
        t
        for t in titles
        if t.lower() != "backlog"
        and any(not i.closed for i in by_title.get(t, []))
        and (infos[t].state == "open" if t in infos else True)
    ]
    current = max(unfinished, key=lambda t: _number(infos.get(t)), default="")
    groups: list[MilestoneGroup] = []
    for title in sorted(titles, key=lambda t: -_number(infos.get(t))):
        items = tuple(by_title.get(title, ()))
        if title.lower() == "backlog":
            kind = "backlog"
        elif title == current:
            kind = "current"
        elif title in unfinished:
            kind = "open"
        else:
            kind = "finished"
        groups.append(MilestoneGroup(title, kind, infos.get(title), items))
    order = {"current": 0, "open": 1, "finished": 2, "backlog": 3}
    groups.sort(key=lambda g: order[g.kind])
    groups.append(MilestoneGroup("No milestone", "none", None, tuple(by_title.get("", ()))))
    return groups


def _number(info: MilestoneInfo | None) -> int:
    return info.number if info else 0


@dataclass(frozen=True)
class TicketFlow:
    stream: str
    records: tuple[TicketRunMetric, ...]
    runs: tuple[Run, ...]
    cost: float | None  # None: no step reports a cost
    seconds: float
    tokens: int
    run_count: int
    share: float = 0.0  # of the largest ticket, by tokens or cost, whichever is higher
    driver_role: str = ""
    driver_model: str = ""
    driver_share: float = 0.0
    last: datetime | None = None
    rework: int = 0
    handoffs: tuple[tuple[str, int], ...] = field(default_factory=tuple)

    @property
    def level(self) -> int:
        """Heat 0 (no activity) to 4: below 10%, 10 to 35%, 35 to 70%, above 70%."""
        if self.tokens <= 0 and not self.cost:
            return 0
        return 1 + (self.share >= 0.10) + (self.share >= 0.35) + (self.share >= 0.70)

    @property
    def driver_text(self) -> str:
        if not self.driver_role:
            return ""
        who = f"{self.driver_role} {self.driver_model}".strip()
        return f"{who}, {self.driver_share * 100:.0f}% of tokens"


def _tokens(record: TicketRunMetric) -> int:
    if record.steps:
        return sum(s.input_tokens + s.cached_input_tokens + s.output_tokens for s in record.steps)
    return record.input_tokens + record.cached_input_tokens + record.output_tokens


def _handoffs(runs: list[Run]) -> tuple[tuple[str, int], ...]:
    chain: list[tuple[str, int]] = []
    for run in sorted(runs, key=lambda r: (r.start, r.end)):
        if chain and chain[-1][0] == run.role:
            chain[-1] = (run.role, chain[-1][1] + 1)
        else:
            chain.append((run.role, 1))
    return tuple(chain)


def _flow(stream: str, records: list[TicketRunMetric]) -> TicketFlow:
    runs = timed_runs(records)
    by_driver: Counter[tuple[str, str]] = Counter()
    efforts = latest_efforts(records)
    for record in records:
        for step in record.steps:
            label = modelspec.legacy_label(
                step.adapter, step.model, efforts.get((step.adapter, step.model), "")
            )
            by_driver[step.role, label] += (
                step.input_tokens + step.cached_input_tokens + step.output_tokens
            )
    total = sum(by_driver.values())
    top = by_driver.most_common(1)
    cost = sum(r.cost_usd for r in records)
    rework = sum(1 for a, b in pairwise(runs) if (a.role, b.role) == ("reviewer", "implementer"))
    stamps = [r.end for r in runs]
    return TicketFlow(
        stream=stream,
        records=tuple(records),
        runs=tuple(runs),
        cost=cost if cost > 0 else None,
        seconds=sum(
            sum(s.elapsed_seconds for s in r.steps) if r.steps else r.elapsed_seconds
            for r in records
        ),
        tokens=sum(_tokens(r) for r in records),
        run_count=sum(max(1, len(r.steps)) for r in records),
        driver_role=top[0][0][0] if top else "",
        driver_model=top[0][0][1] if top else "",
        driver_share=top[0][1] / total if top and total else 0.0,
        last=max(stamps) if stamps else None,
        rework=rework,
        handoffs=_handoffs(runs),
    )


def ticket_flows(records: tuple[TicketRunMetric, ...]) -> dict[str, TicketFlow]:
    """Flow numbers per issue number; role runs outside any ticket are under PROJECT_STREAM."""
    grouped: dict[str, list[TicketRunMetric]] = {}
    for record in records:
        grouped.setdefault(stream_of(record), []).append(record)
    flows = {stream: _flow(stream, items) for stream, items in grouped.items()}
    ticket_flows_ = [f for s, f in flows.items() if s != PROJECT_STREAM]
    max_tokens = max((f.tokens for f in ticket_flows_), default=0)
    max_cost = max((f.cost or 0.0 for f in ticket_flows_), default=0.0)
    for stream, flow in list(flows.items()):
        if stream == PROJECT_STREAM:
            continue
        share = max(
            flow.tokens / max_tokens if max_tokens else 0.0,
            (flow.cost or 0.0) / max_cost if max_cost else 0.0,
        )
        flows[stream] = TicketFlow(**{**flow.__dict__, "share": share})
    return flows


def sum_flows(group: MilestoneGroup, flows: dict[str, TicketFlow]) -> tuple[float, float, int]:
    mine = [flows[i.number] for i in group.items if i.number in flows]
    return (
        sum(f.cost or 0.0 for f in mine),
        sum(f.seconds for f in mine),
        sum(f.tokens for f in mine),
    )


def local_now(snap: ProjectSnapshot, now: datetime | None) -> datetime:
    return now or datetime.now(UTC).astimezone()
