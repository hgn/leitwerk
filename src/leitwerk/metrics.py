from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

FACTORY_METRICS_DIR = Path.home() / ".local/share/leitwerk/metrics"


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

    def to_dict(self) -> dict[str, Any]:
        return {
            "timestamp": self.timestamp,
            "issue_number": self.issue_number,
            "issue_title": self.issue_title,
            "outcome": self.outcome,
            "attempts": self.attempts,
            "first_pass": self.first_pass,
            "elapsed_seconds": round(self.elapsed_seconds, 2),
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cost_usd": round(self.cost_usd, 6),
            "pr_url": self.pr_url,
            "steps": [
                {
                    "role": s.role,
                    "adapter": s.adapter,
                    "model": s.model,
                    "status": s.status,
                    "elapsed_seconds": round(s.elapsed_seconds, 2),
                    "input_tokens": s.input_tokens,
                    "output_tokens": s.output_tokens,
                    "cost_usd": round(s.cost_usd, 6),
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
                adapter=str(item.get("adapter", "")),
                model=str(item.get("model", "")),
                status=str(item.get("status", "")),
                elapsed_seconds=float(item.get("elapsed_seconds", 0.0)),
                input_tokens=int(item.get("input_tokens", 0)),
                output_tokens=int(item.get("output_tokens", 0)),
                cost_usd=float(item.get("cost_usd", 0.0)),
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
        )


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


def metrics_file_for_repo(repo_root: Path, metrics_dir: Path | None = None) -> Path:
    base = metrics_dir or FACTORY_METRICS_DIR
    slug = "".join(ch if ch.isalnum() or ch in "-_" else "-" for ch in repo_root.resolve().name)
    return base / f"{slug or 'factory'}.jsonl"


def record_ticket_metric(
    repo_root: Path,
    metric: TicketRunMetric,
    *,
    metrics_dir: Path | None = None,
) -> Path:
    path = metrics_file_for_repo(repo_root, metrics_dir=metrics_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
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
) -> TicketRunMetric:
    return TicketRunMetric(
        timestamp=datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        issue_number=issue_number,
        issue_title=issue_title,
        outcome=outcome,
        attempts=attempts,
        first_pass=(outcome == "approved" and attempts == 1),
        elapsed_seconds=elapsed_seconds,
        input_tokens=sum(s.input_tokens for s in steps),
        output_tokens=sum(s.output_tokens for s in steps),
        cost_usd=sum(s.cost_usd for s in steps),
        pr_url=pr_url,
        steps=tuple(steps),
    )


def format_kpi_dashboard(repo_name: str, metrics: list[TicketRunMetric]) -> str:
    if not metrics:
        return (
            f"# Factory KPI Dashboard ({repo_name})\n\n"
            "> [!NOTE]\n"
            "> No ticket runs recorded yet. Run `factory ticket --issue <nr>` to collect KPIs.\n"
        )

    total = len(metrics)
    approved = sum(1 for m in metrics if m.outcome == "approved")
    first_pass = sum(1 for m in metrics if m.first_pass)
    halted = sum(1 for m in metrics if m.outcome == "halt")
    avg_attempts = sum(m.attempts for m in metrics) / total
    avg_elapsed = sum(m.elapsed_seconds for m in metrics) / total
    total_in = sum(m.input_tokens for m in metrics)
    total_out = sum(m.output_tokens for m in metrics)
    total_cost = sum(m.cost_usd for m in metrics)
    fpy_pct = (first_pass / total) * 100.0
    halt_pct = (halted / total) * 100.0

    by_role: dict[tuple[str, str], list[StepMetric]] = {}
    for run in metrics:
        for step in run.steps:
            by_role.setdefault((step.role, step.model), []).append(step)

    role_rows = "\n".join(
        f"| `{role}` | `{model}` | {len(items)} "
        f"| {format_duration(sum(s.elapsed_seconds for s in items))} "
        f"| {format_tokens(sum(s.input_tokens for s in items))} / "
        f"{format_tokens(sum(s.output_tokens for s in items))} "
        f"| {format_cost(sum(s.cost_usd for s in items))} |"
        for (role, model), items in sorted(by_role.items())
    )

    recent_rows = "\n".join(
        f"| #{m.issue_number} | {m.outcome} | {m.attempts} "
        f"| {'yes' if m.first_pass else 'no'} "
        f"| {format_duration(m.elapsed_seconds)} "
        f"| {format_tokens(m.input_tokens)} / {format_tokens(m.output_tokens)} "
        f"| {format_cost(m.cost_usd)} "
        f"| {f'[PR]({m.pr_url})' if m.pr_url else '-'} |"
        for m in reversed(metrics[-20:])
    )

    updated = metrics[-1].timestamp or datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    return (
        f"# Factory KPI Dashboard ({repo_name})\n\n"
        f"> [!NOTE]\n"
        f"> Automatically tracked outside Git (`~/.local/share/leitwerk/metrics/`). "
        f"Last updated: `{updated}`.\n\n"
        "## Key Metrics\n\n"
        "| Ticket Runs | Approved | First-Pass Yield | HALT Rate | Avg Attempts "
        "| Avg Duration | Total Tokens (in / out) | Tracked Cost |\n"
        "| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |\n"
        f"| {total} | {approved} | {fpy_pct:.0f}% | {halt_pct:.0f}% | {avg_attempts:.1f} "
        f"| {format_duration(avg_elapsed)} "
        f"| {format_tokens(total_in)} / {format_tokens(total_out)} "
        f"| {format_cost(total_cost)} |\n\n"
        "## Breakdown by Role and Model\n\n"
        "| Role | Model | Calls | Total Time | Tokens (in / out) | Tracked Cost |\n"
        "| --- | --- | ---: | ---: | ---: | ---: |\n"
        f"{role_rows or '| - | - | 0 | 0s | 0 / 0 | - |'}\n\n"
        "## Recent Ticket Runs\n\n"
        "| Issue | Outcome | Attempts | First-Pass | Duration | Tokens (in / out) "
        "| Cost | PR |\n"
        "| --- | --- | ---: | --- | ---: | ---: | ---: | --- |\n"
        f"{recent_rows}\n"
    )
