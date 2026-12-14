"""What the dashboard's flow views draw: timed role runs and how often one followed another.

Everything comes from the recorded run metrics. Steps written before `ended_at` existed have no
real start; their position is estimated by stacking them back to back up to the run's timestamp,
and the run is flagged so the views can say so.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta

from leitwerk import modelspec
from leitwerk.metrics import TicketRunMetric, metric_local_time

PROJECT_STREAM = "project"  # role runs that belong to no ticket (slicing, test authoring)
HALT_OUTCOMES = frozenset({"halt", "error"})


@dataclass(frozen=True)
class Run:
    """One role invocation placed in time."""

    stream: str
    role: str
    adapter: str
    model: str
    status: str
    start: datetime
    end: datetime
    input_tokens: int  # cached input included
    output_tokens: int
    round: int  # how often this role ran before in the same stream, plus one
    estimated: bool  # start and end derived from the record timestamp, not recorded
    effort: str = ""  # empty for records written before 0.19
    sha: str = ""  # commit the step pushed
    url: str = ""  # most specific recorded GitHub URL, for example a review
    pr_url: str = ""  # pull request of the ticket run

    @property
    def spec(self) -> str:
        return modelspec.legacy_label(self.adapter, self.model, self.effort)

    @property
    def seconds(self) -> float:
        return (self.end - self.start).total_seconds()


@dataclass(frozen=True)
class Transitions:
    counts: dict[tuple[str, str], int]
    rework_rounds: int  # reviewer -> implementer handoffs
    rework_max: int  # most of them within one ticket


def stream_of(record: TicketRunMetric) -> str:
    number = record.issue_number
    return PROJECT_STREAM if not number or number.startswith("run:") else number


def _record_runs(index: int, record: TicketRunMetric) -> list[tuple[datetime, int, Run]]:
    stamp = metric_local_time(record.timestamp, UTC)
    if stamp is None:
        return []
    stream = stream_of(record)
    placed: list[tuple[datetime, datetime, bool]] = []
    cursor = stamp
    for step in reversed(record.steps):
        recorded = metric_local_time(step.ended_at, UTC)
        end = recorded or cursor
        placed.append((end - timedelta(seconds=step.elapsed_seconds), end, recorded is None))
        cursor = placed[-1][0]
    placed.reverse()
    return [
        (
            end,
            index * 1000 + number,
            Run(
                stream,
                step.role,
                step.adapter,
                step.model,
                step.status,
                start,
                end,
                step.input_tokens + step.cached_input_tokens,
                step.output_tokens,
                0,
                estimated,
                step.effort,
                step.sha,
                step.url,
                record.pr_url,
            ),
        )
        for number, (step, (start, end, estimated)) in enumerate(
            zip(record.steps, placed, strict=True)
        )
    ]


def timed_runs(records: list[TicketRunMetric]) -> list[Run]:
    """Every step of the records in time order, with its round number within its stream."""
    keyed = [item for i, record in enumerate(records) for item in _record_runs(i, record)]
    keyed.sort(key=lambda item: (item[0], item[1]))
    seen: Counter[tuple[str, str]] = Counter()
    runs: list[Run] = []
    for _, _, run in keyed:
        seen[run.stream, run.role] += 1
        runs.append(replace(run, round=seen[run.stream, run.role]))
    return runs


def count_transitions(runs: list[Run], known: set[tuple[str, str]]) -> Transitions:
    """Count handoffs between roles that are an edge in `known`.

    Within a stream, a run follows the run before it. The first run of a ticket has none, so it
    follows the latest earlier project-level run that has an edge to it (the slicer before the
    planner, a test author before the implementer).
    """
    counts: Counter[tuple[str, str]] = Counter()
    previous: dict[str, str] = {}
    project_history: list[str] = []
    rework: Counter[str] = Counter()
    for run in runs:
        before = previous.get(run.stream)
        if before is None and run.stream != PROJECT_STREAM:
            before = next((r for r in reversed(project_history) if (r, run.role) in known), None)
        if before is not None and (before, run.role) in known:
            counts[before, run.role] += 1
            if (before, run.role) == ("reviewer", "implementer"):
                rework[run.stream] += 1
        previous[run.stream] = run.role
        if run.stream == PROJECT_STREAM:
            project_history.append(run.role)
    return Transitions(dict(counts), sum(rework.values()), max(rework.values(), default=0))


def halts_by_role(records: list[TicketRunMetric]) -> Counter[str]:
    """Runs that ended in HALT or error, charged to the role of their last step."""
    return Counter(r.steps[-1].role for r in records if r.outcome in HALT_OUTCOMES and r.steps)


def pauses_by_role(records: list[TicketRunMetric]) -> Counter[str]:
    return Counter(r.paused_role for r in records if r.outcome == "paused" and r.paused_role)
