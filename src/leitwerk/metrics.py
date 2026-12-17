from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from leitwerk import modelspec

FACTORY_METRICS_DIR = Path.home() / ".local/share/leitwerk"


def utc_stamp() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _step_model(item: dict[str, Any]) -> tuple[str, str, str]:
    """(harness, model, effort) of a stored step, in canonical form.

    Lines written before 0.19 carry `adapter`, an alias or suffixed model name and no effort.
    """
    harness = str(item.get("harness") or item.get("adapter") or "")
    return modelspec.normalize_record(
        harness, str(item.get("model", "")), str(item.get("effort", ""))
    )


@dataclass(frozen=True)
class StepMetric:
    role: str
    adapter: str
    model: str
    status: str
    elapsed_seconds: float
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    cached_input_tokens: int = 0
    cache_creation_tokens: int = 0
    # False for lines written before cache tracking existed; their cache counts are unknown.
    cache_tracked: bool = True
    # UTC end of the step; the start is this minus elapsed_seconds. Empty for older lines.
    ended_at: str = ""
    # Empty when unknown: lines written before 0.19 did not store the effort.
    effort: str = ""
    # Where the step led on GitHub: the commit it pushed and, for a reviewer, its review URL.
    # Empty for lines written before 0.19.5.
    sha: str = ""
    url: str = ""
    usage_available: bool = True

    def __post_init__(self) -> None:
        """Map aliases and Gemini effort suffixes, so old and new steps group together."""
        _, model, effort = modelspec.normalize_record(self.adapter, self.model, self.effort)
        object.__setattr__(self, "model", model)
        object.__setattr__(self, "effort", effort)

    @property
    def spec(self) -> str:
        """Canonical model spec; an unknown effort shows as `?`."""
        return modelspec.legacy_label(self.adapter, self.model, self.effort)

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.cached_input_tokens + self.output_tokens

    @property
    def cache_hit_rate(self) -> float | None:
        return aggregate_cache_hit_rate([self])


@dataclass(frozen=True)
class TicketRunMetric:
    timestamp: str
    issue_number: str
    issue_title: str
    outcome: str
    attempts: int
    first_pass: bool
    elapsed_seconds: float
    input_tokens: int
    output_tokens: int
    cost_usd: float
    pr_url: str = ""
    steps: tuple[StepMetric, ...] = field(default_factory=tuple)
    kind: str = "ticket"
    cached_input_tokens: int = 0
    cache_creation_tokens: int = 0
    cache_tracked: bool = True
    model_profile: str = ""
    decision: str = ""  # "fix" or "defer" when the run follows an operator gate decision
    paused_role: str = ""  # role that hit the quota, set when outcome is "paused"
    phase: str = ""  # phase the ticket was reviewed in, empty for runs before 0.23.0

    @property
    def cache_hit_rate(self) -> float | None:
        return aggregate_cache_hit_rate([self])

    def to_dict(self) -> dict[str, Any]:
        return {
            "timestamp": self.timestamp,
            "kind": self.kind,
            "issue_number": self.issue_number,
            "issue_title": self.issue_title,
            "outcome": self.outcome,
            "attempts": self.attempts,
            "first_pass": self.first_pass,
            "elapsed_seconds": round(self.elapsed_seconds, 2),
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cached_input_tokens": self.cached_input_tokens,
            "cache_creation_tokens": self.cache_creation_tokens,
            "cost_usd": round(self.cost_usd, 6),
            "pr_url": self.pr_url,
            "model_profile": self.model_profile,
            "decision": self.decision,
            "paused_role": self.paused_role,
            "phase": self.phase,
            "steps": [
                {
                    "role": s.role,
                    "spec": s.spec,
                    "maker": modelspec.MAKER_OF_HARNESS.get(s.adapter, ""),
                    "harness": s.adapter,
                    "model": s.model,
                    "effort": s.effort,
                    "status": s.status,
                    "elapsed_seconds": round(s.elapsed_seconds, 2),
                    "input_tokens": s.input_tokens,
                    "output_tokens": s.output_tokens,
                    "cached_input_tokens": s.cached_input_tokens,
                    "cache_creation_tokens": s.cache_creation_tokens,
                    "cost_usd": round(s.cost_usd, 6),
                    "usage_available": s.usage_available,
                    "ended_at": s.ended_at,
                    "sha": s.sha,
                    "url": s.url,
                }
                for s in self.steps
            ],
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> TicketRunMetric:
        raw_steps = raw.get("steps", [])
        steps = tuple(
            StepMetric(
                role=str(item.get("role", "")),
                adapter=_step_model(item)[0],
                model=_step_model(item)[1],
                effort=_step_model(item)[2],
                status=str(item.get("status", "")),
                elapsed_seconds=float(item.get("elapsed_seconds", 0.0)),
                input_tokens=int(item.get("input_tokens", 0)),
                output_tokens=int(item.get("output_tokens", 0)),
                cost_usd=float(item.get("cost_usd", 0.0)),
                cached_input_tokens=int(item.get("cached_input_tokens", 0)),
                cache_creation_tokens=int(item.get("cache_creation_tokens", 0)),
                cache_tracked="cached_input_tokens" in item and item.get("usage_available", True),
                ended_at=str(item.get("ended_at", "")),
                sha=str(item.get("sha", "")),
                url=str(item.get("url", "")),
                usage_available=bool(item.get("usage_available", True)),
            )
            for item in raw_steps
            if isinstance(item, dict)
        )
        return cls(
            timestamp=str(raw.get("timestamp", "")),
            issue_number=str(raw.get("issue_number", "")),
            issue_title=str(raw.get("issue_title", "")),
            outcome=str(raw.get("outcome", "unknown")),
            attempts=int(raw.get("attempts", 0)),
            first_pass=bool(raw.get("first_pass", False)),
            elapsed_seconds=float(raw.get("elapsed_seconds", 0.0)),
            input_tokens=int(raw.get("input_tokens", 0)),
            output_tokens=int(raw.get("output_tokens", 0)),
            cost_usd=float(raw.get("cost_usd", 0.0)),
            pr_url=str(raw.get("pr_url", "")),
            steps=steps,
            kind=str(raw.get("kind", "ticket") or "ticket"),
            cached_input_tokens=int(raw.get("cached_input_tokens", 0)),
            cache_creation_tokens=int(raw.get("cache_creation_tokens", 0)),
            cache_tracked="cached_input_tokens" in raw
            and (not steps or any(s.usage_available for s in steps)),
            model_profile=str(raw.get("model_profile", "")),
            decision=str(raw.get("decision", "")),
            paused_role=str(raw.get("paused_role", "")),
            phase=str(raw.get("phase", "")),
        )


def cache_hit_rate(uncached_input: int, cached_input: int) -> float | None:
    """Share of input tokens served from the prompt cache; None when there was no input."""
    total = uncached_input + cached_input
    return cached_input / total if total > 0 else None


def aggregate_cache_hit_rate(items: Iterable[StepMetric | TicketRunMetric]) -> float | None:
    """Hit rate over the records that track the cache; None if none of them does."""
    tracked = [i for i in items if i.cache_tracked]
    return cache_hit_rate(
        sum(i.input_tokens for i in tracked), sum(i.cached_input_tokens for i in tracked)
    )


def format_cache_hit(rate: float | None) -> str:
    return "n/a" if rate is None else f"{rate * 100:.1f}%"


def format_duration(seconds: float) -> str:
    total = max(0, round(seconds))
    mins, secs = divmod(total, 60)
    if mins == 0:
        return f"{seconds:.1f}s"
    hours, mins = divmod(mins, 60)
    if hours > 0:
        return f"{hours}h {mins}m {secs}s"
    return f"{mins}m {secs}s"


def format_tokens(count: int) -> str:
    if count >= 1_000_000:
        return f"{count / 1_000_000:.2f}M"
    if count >= 1_000:
        return f"{count / 1_000:.1f}k"
    return str(count)


def format_cost(cost_usd: float) -> str:
    if cost_usd <= 0.0:
        return "-"
    if cost_usd < 0.01:
        return f"${cost_usd:.4f}"
    return f"${cost_usd:.2f}"


def _repo_slug(repo_root: Path) -> str:
    slug = "".join(ch if ch.isalnum() or ch in "-_" else "-" for ch in repo_root.resolve().name)
    return slug or "factory"


def metrics_file_for_repo(repo_root: Path, metrics_dir: Path | None = None) -> Path:
    base = metrics_dir or FACTORY_METRICS_DIR
    return base / _repo_slug(repo_root) / "metrics.jsonl"


def _legacy_metrics_file(repo_root: Path, metrics_dir: Path | None = None) -> Path:
    base = metrics_dir or FACTORY_METRICS_DIR
    return base / "metrics" / f"{_repo_slug(repo_root)}.jsonl"


def record_ticket_metric(
    repo_root: Path,
    metric: TicketRunMetric,
    *,
    metrics_dir: Path | None = None,
) -> Path:
    path = metrics_file_for_repo(repo_root, metrics_dir=metrics_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    legacy = _legacy_metrics_file(repo_root, metrics_dir=metrics_dir)
    if not path.is_file() and legacy.is_file():
        path.write_text(legacy.read_text(encoding="utf-8"), encoding="utf-8")
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(metric.to_dict(), sort_keys=True) + "\n")
    return path


def load_ticket_metrics(
    repo_root: Path,
    *,
    metrics_dir: Path | None = None,
) -> list[TicketRunMetric]:
    path = metrics_file_for_repo(repo_root, metrics_dir=metrics_dir)
    if not path.is_file():
        legacy = _legacy_metrics_file(repo_root, metrics_dir=metrics_dir)
        if legacy.is_file():
            path = legacy
        else:
            return []
    items: list[TicketRunMetric] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        text = line.strip()
        if not text:
            continue
        try:
            raw = json.loads(text)
        except json.JSONDecodeError:
            continue
        if isinstance(raw, dict):
            items.append(TicketRunMetric.from_dict(raw))
    return items


def build_ticket_metric(
    *,
    issue_number: str,
    issue_title: str,
    outcome: str,
    attempts: int,
    elapsed_seconds: float,
    pr_url: str,
    steps: list[StepMetric],
    kind: str = "ticket",
    model_profile: str = "",
    decision: str = "",
    paused_role: str = "",
    phase: str = "",
) -> TicketRunMetric:
    return TicketRunMetric(
        timestamp=utc_stamp(),
        issue_number=issue_number,
        issue_title=issue_title,
        outcome=outcome,
        attempts=attempts,
        first_pass=(kind != "run" and outcome == "approved" and attempts == 1),
        elapsed_seconds=elapsed_seconds,
        input_tokens=sum(s.input_tokens for s in steps),
        output_tokens=sum(s.output_tokens for s in steps),
        cost_usd=sum(s.cost_usd for s in steps),
        pr_url=pr_url,
        steps=tuple(steps),
        kind=kind,
        cached_input_tokens=sum(s.cached_input_tokens for s in steps),
        cache_creation_tokens=sum(s.cache_creation_tokens for s in steps),
        cache_tracked=any(s.cache_tracked for s in steps),
        model_profile=model_profile,
        decision=decision,
        paused_role=paused_role,
        phase=phase,
    )


def metric_local_time(ts: str, local_tz: Any) -> datetime | None:
    """Parse a stored UTC timestamp and convert it to local_tz; None if missing or malformed."""
    text = ts.strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(local_tz)


def _metric_local_date(ts: str, local_tz: Any) -> date | None:
    local = metric_local_time(ts, local_tz)
    return local.date() if local else None


def agent_calls(run: TicketRunMetric) -> int:
    """Old lines carry no steps; they still count as one agent call."""
    return max(1, len(run.steps))


@dataclass(frozen=True)
class UsageTotals:
    runs: int = 0
    calls: int = 0
    seconds: float = 0.0
    input_tokens: int = 0
    cached_input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    gated_runs: int = 0  # ticket and task runs; standalone role runs have no yield or HALT
    first_pass_runs: int = 0
    halted_runs: int = 0
    cache_hit_rate: float | None = None  # None: no run tracked the cache

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.cached_input_tokens + self.output_tokens

    @property
    def first_pass_yield(self) -> float | None:
        return self.first_pass_runs / self.gated_runs if self.gated_runs else None

    @property
    def halt_rate(self) -> float | None:
        return self.halted_runs / self.gated_runs if self.gated_runs else None


def is_gated(run: TicketRunMetric) -> bool:
    """Ticket and task runs that ended; a quota pause is not an outcome, the run continues."""
    return run.kind != "run" and run.outcome != "paused"


def summarize_runs(runs: list[TicketRunMetric]) -> UsageTotals:
    gated = [m for m in runs if is_gated(m)]
    return UsageTotals(
        runs=len(runs),
        calls=sum(agent_calls(m) for m in runs),
        seconds=sum(m.elapsed_seconds for m in runs),
        input_tokens=sum(m.input_tokens for m in runs),
        cached_input_tokens=sum(m.cached_input_tokens for m in runs),
        output_tokens=sum(m.output_tokens for m in runs),
        cost_usd=sum(m.cost_usd for m in runs),
        gated_runs=len(gated),
        first_pass_runs=sum(1 for m in gated if m.first_pass),
        halted_runs=sum(1 for m in gated if m.outcome == "halt"),
        cache_hit_rate=aggregate_cache_hit_rate(runs),
    )


@dataclass(frozen=True)
class PeriodUsage:
    recent: list[tuple[str, UsageTotals]]
    weeks: list[tuple[str, UsageTotals]]
    months: list[tuple[str, UsageTotals]]
    all_time: UsageTotals


def usage_by_period(metrics: list[TicketRunMetric], now: datetime) -> PeriodUsage:
    """Group runs by local calendar day, ISO week and month; newest period first."""
    local_tz = now.tzinfo or UTC
    today = now.date()
    week_start = today - timedelta(days=6)
    dated = [(m, _metric_local_date(m.timestamp, local_tz)) for m in metrics]
    by_week: dict[tuple[int, int], list[TicketRunMetric]] = {}
    by_month: dict[tuple[int, int], list[TicketRunMetric]] = {}
    for m, d in dated:
        if d is None:
            continue
        iso = d.isocalendar()
        by_week.setdefault((iso.year, iso.week), []).append(m)
        by_month.setdefault((d.year, d.month), []).append(m)
    recent = [
        (f"Today ({today.isoformat()})", summarize_runs([m for m, d in dated if d == today])),
        (
            f"Last 7 days ({week_start.isoformat()} to {today.isoformat()})",
            summarize_runs([m for m, d in dated if d and week_start <= d <= today]),
        ),
    ]
    weeks = [
        (
            f"{year}-W{week:02d} (from {date.fromisocalendar(year, week, 1).isoformat()})",
            summarize_runs(items),
        )
        for (year, week), items in sorted(by_week.items(), reverse=True)
    ]
    months = [
        (f"{year}-{month:02d}", summarize_runs(items))
        for (year, month), items in sorted(by_month.items(), reverse=True)
    ]
    return PeriodUsage(recent, weeks, months, summarize_runs(metrics))


def split_by_age(
    metrics: list[TicketRunMetric], now: datetime, days: int
) -> tuple[list[TicketRunMetric], list[TicketRunMetric], date]:
    """Runs inside the last `days` local days (today included), the older rest, the first day.

    A run whose timestamp cannot be read counts as older, since it cannot be placed in time.
    """
    local_tz = now.tzinfo or UTC
    first_day = now.date() - timedelta(days=days - 1)
    recent: list[TicketRunMetric] = []
    older: list[TicketRunMetric] = []
    for m in metrics:
        day = _metric_local_date(m.timestamp, local_tz)
        (recent if day is not None and day >= first_day else older).append(m)
    return recent, older, first_day


@dataclass(frozen=True)
class RoleModelUsage:
    role: str
    adapter: str
    model: str
    calls: int
    seconds: float
    input_tokens: int
    cached_input_tokens: int
    output_tokens: int
    cost_usd: float
    first_used: datetime | None
    last_used: datetime | None
    cache_hit_rate: float | None = None
    effort: str = ""  # effort of the latest step that recorded one; empty when none did

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.cached_input_tokens + self.output_tokens

    @property
    def spec(self) -> str:
        """Canonical model spec of the group; empty for the all-models subtotal of a role."""
        if not self.adapter and not self.model:
            return ""
        return modelspec.legacy_label(self.adapter, self.model, self.effort)


def _usage_row(
    role: str,
    adapter: str,
    model: str,
    items: list[tuple[StepMetric, datetime | None]],
) -> RoleModelUsage:
    times = [t for _, t in items if t is not None]
    steps = [s for s, _ in items]
    return RoleModelUsage(
        role=role,
        adapter=adapter,
        model=model,
        calls=len(steps),
        seconds=sum(s.elapsed_seconds for s in steps),
        input_tokens=sum(s.input_tokens for s in steps),
        cached_input_tokens=sum(s.cached_input_tokens for s in steps),
        output_tokens=sum(s.output_tokens for s in steps),
        cost_usd=sum(s.cost_usd for s in steps),
        first_used=min(times) if times else None,
        last_used=max(times) if times else None,
        cache_hit_rate=aggregate_cache_hit_rate(steps),
        effort=next((s.effort for s in reversed(steps) if s.effort), ""),
    )


def _latest_effort(steps: list[StepMetric]) -> str:
    return next((s.effort for s in reversed(steps) if s.effort), "")


def _timed_steps(
    metrics: list[TicketRunMetric], local_tz: Any
) -> list[tuple[StepMetric, datetime | None]]:
    return [
        (step, metric_local_time(run.timestamp, local_tz)) for run in metrics for step in run.steps
    ]


def usage_by_role_model(metrics: list[TicketRunMetric], local_tz: Any) -> list[RoleModelUsage]:
    """One row per role, adapter and model; ordered by role, then first use."""
    groups: dict[tuple[str, str, str], list[tuple[StepMetric, datetime | None]]] = {}
    for item in _timed_steps(metrics, local_tz):
        step = item[0]
        groups.setdefault((step.role, step.adapter, step.model), []).append(item)
    rows = [
        _usage_row(role, adapter, model, items) for (role, adapter, model), items in groups.items()
    ]
    rows.sort(
        key=lambda r: (r.role, r.first_used or datetime.max.replace(tzinfo=UTC), r.adapter, r.model)
    )
    return rows


def usage_by_role(metrics: list[TicketRunMetric], local_tz: Any) -> dict[str, RoleModelUsage]:
    """Subtotal per role over all its models (adapter and model are left empty)."""
    groups: dict[str, list[tuple[StepMetric, datetime | None]]] = {}
    for item in _timed_steps(metrics, local_tz):
        groups.setdefault(item[0].role, []).append(item)
    return {role: _usage_row(role, "", "", items) for role, items in sorted(groups.items())}


def format_kpi_dashboard(
    repo_name: str,
    metrics: list[TicketRunMetric],
    *,
    now: datetime | None = None,
) -> str:
    if not metrics:
        return (
            f"# Factory KPI Dashboard ({repo_name})\n\n"
            "> [!NOTE]\n"
            "> No runs recorded yet. Run `leitwerk ticket --issue <nr>`, `leitwerk task`, "
            "or `leitwerk run <role>` to collect KPIs.\n"
        )

    ticket_runs = [m for m in metrics if is_gated(m)]
    ticket_total = len(ticket_runs)
    approved = sum(1 for m in ticket_runs if m.outcome == "approved")
    first_pass = sum(1 for m in ticket_runs if m.first_pass)
    halted = sum(1 for m in ticket_runs if m.outcome == "halt")
    avg_attempts = (sum(m.attempts for m in ticket_runs) / ticket_total) if ticket_total else 0.0
    avg_elapsed = (
        sum(m.elapsed_seconds for m in ticket_runs) / ticket_total if ticket_total else 0.0
    )
    fpy_pct = (first_pass / ticket_total) * 100.0 if ticket_total else 0.0
    halt_pct = (halted / ticket_total) * 100.0 if ticket_total else 0.0

    total_in = sum(m.input_tokens for m in metrics)
    total_out = sum(m.output_tokens for m in metrics)
    total_cached = sum(m.cached_input_tokens for m in metrics)
    total_hit = format_cache_hit(aggregate_cache_hit_rate(metrics))
    total_cost = sum(m.cost_usd for m in metrics)
    total_calls = sum(max(1, len(m.steps)) for m in metrics)

    ref_now = now or datetime.now().astimezone()
    local_tz = ref_now.tzinfo or UTC
    today_date = ref_now.date()
    yesterday_date = today_date - timedelta(days=1)
    week_start = today_date - timedelta(days=6)

    def _period_row(label: str, subset: list[TicketRunMetric]) -> str:
        calls = sum(max(1, len(m.steps)) for m in subset)
        p_in = sum(m.input_tokens for m in subset)
        p_out = sum(m.output_tokens for m in subset)
        p_cached = sum(m.cached_input_tokens for m in subset)
        p_hit = format_cache_hit(aggregate_cache_hit_rate(subset))
        p_cost = sum(m.cost_usd for m in subset)
        p_time = sum(m.elapsed_seconds for m in subset)
        return (
            f"| {label} | {len(subset)} | {calls} | {format_duration(p_time)} "
            f"| {format_tokens(p_in)} / {format_tokens(p_out)} | {format_tokens(p_cached)} "
            f"| {p_hit} | {format_tokens(p_in + p_cached + p_out)} | {format_cost(p_cost)} |"
        )

    dated = [(m, _metric_local_date(m.timestamp, local_tz)) for m in metrics]
    today_runs = [m for m, d in dated if d == today_date]
    yesterday_runs = [m for m, d in dated if d == yesterday_date]
    week_runs = [m for m, d in dated if d is not None and week_start <= d <= today_date]
    period_rows = "\n".join(
        [
            _period_row(f"Today ({today_date.isoformat()})", today_runs),
            _period_row(f"Yesterday ({yesterday_date.isoformat()})", yesterday_runs),
            _period_row("Last 7 Days", week_runs),
            _period_row("All Time", metrics),
        ]
    )

    by_role: dict[tuple[str, str, str], list[StepMetric]] = {}
    for run in metrics:
        for step in run.steps:
            by_role.setdefault((step.role, step.model, step.adapter), []).append(step)

    sorted_roles = sorted(
        by_role.items(),
        key=lambda item: (
            -(sum(s.total_tokens for s in item[1])),
            item[0][0],
            item[0][1],
        ),
    )
    role_rows = "\n".join(
        f"| `{role}` | `{modelspec.legacy_label(adapter, model, _latest_effort(items))}` "
        f"| {len(items)} "
        f"| {format_duration(sum(s.elapsed_seconds for s in items))} "
        f"| {format_tokens(sum(s.input_tokens for s in items))} / "
        f"{format_tokens(sum(s.output_tokens for s in items))} "
        f"| {format_tokens(sum(s.cached_input_tokens for s in items))} "
        f"| {format_cache_hit(aggregate_cache_hit_rate(items))} "
        f"| {format_tokens(sum(s.total_tokens for s in items))} "
        f"| {format_cost(sum(s.cost_usd for s in items))} |"
        for (role, model, adapter), items in sorted_roles
    )

    def _run_label(m: TicketRunMetric) -> str:
        if m.kind == "run":
            return f"`{m.issue_title or m.issue_number}`"
        if m.kind == "task":
            return f"task:{m.issue_number}"
        return f"#{m.issue_number}"

    recent_rows = "\n".join(
        f"| {m.timestamp[:16].replace('T', ' ')} | {_run_label(m)} | {m.outcome} | {m.attempts} "
        f"| {'-' if m.kind == 'run' else ('yes' if m.first_pass else 'no')} "
        f"| {format_duration(m.elapsed_seconds)} "
        f"| {format_tokens(m.input_tokens)} / {format_tokens(m.output_tokens)} "
        f"| {format_tokens(m.cached_input_tokens)} "
        f"| {format_cache_hit(m.cache_hit_rate)} "
        f"| {format_cost(m.cost_usd)} "
        f"| {f'[PR]({m.pr_url})' if m.pr_url else '-'} |"
        for m in reversed(metrics[-20:])
    )

    updated = metrics[-1].timestamp or datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    ticket_fpy = f"{fpy_pct:.0f}%" if ticket_total else "-"
    ticket_halt = f"{halt_pct:.0f}%" if ticket_total else "-"
    ticket_att = f"{avg_attempts:.1f}" if ticket_total else "-"
    ticket_dur = format_duration(avg_elapsed) if ticket_total else "-"
    return (
        f"# Factory KPI Dashboard ({repo_name})\n\n"
        f"> [!NOTE]\n"
        f"> Automatically tracked outside Git "
        f"(`~/.local/share/leitwerk/{repo_name}/metrics.jsonl`). "
        f"Last updated: `{updated}`.\n\n"
        "## Key Metrics\n\n"
        "| Ticket/Task Runs | Approved | First-Pass Yield | HALT Rate | Avg Attempts "
        "| Avg Duration | Total Agent Calls | Total Tokens (in / out) | Cached Tokens "
        "| Cache Hit | Tracked Cost |\n"
        "| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |\n"
        f"| {ticket_total} | {approved} | {ticket_fpy} | {ticket_halt} | {ticket_att} "
        f"| {ticket_dur} | {total_calls} "
        f"| {format_tokens(total_in)} / {format_tokens(total_out)} "
        f"| {format_tokens(total_cached)} | {total_hit} | {format_cost(total_cost)} |\n\n"
        "## Usage by Period\n\n"
        "| Period | Runs | Agent Calls | Total Time | Tokens (in / out) | Cached "
        "| Cache Hit | Total Tokens | Tracked Cost |\n"
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |\n"
        f"{period_rows}\n\n"
        "## Breakdown by Role and Model\n\n"
        "| Role | Model | Calls | Total Time | Tokens (in / out) | Cached "
        "| Cache Hit | Total Tokens | Tracked Cost |\n"
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |\n"
        f"{role_rows or '| - | - | 0 | 0s | 0 / 0 | 0 | n/a | 0 | - |'}\n\n"
        "## Recent Runs\n\n"
        "| Timestamp (UTC) | Run | Outcome | Attempts | First-Pass | Duration "
        "| Tokens (in / out) | Cached | Cache Hit | Cost | PR |\n"
        "| --- | --- | --- | ---: | --- | ---: | ---: | ---: | ---: | ---: | --- |\n"
        f"{recent_rows}\n"
    )


def latest_efforts(records: Iterable[TicketRunMetric]) -> dict[tuple[str, str], str]:
    """Newest recorded effort per (harness, model). Older records carry none, so a model that
    ran before and after 0.19 shows as one spec with the effort of its newest run."""
    found: dict[tuple[str, str], str] = {}
    for record in records:
        for step in record.steps:
            if step.effort:
                found[step.adapter, step.model] = step.effort
    return found
