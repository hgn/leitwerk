from __future__ import annotations

from datetime import UTC, datetime, tzinfo
from pathlib import Path

from leitwerk import __version__
from leitwerk.dashbase import STATUS_STYLE, esc, status_label
from leitwerk.dashcharts import MAX_TASK_ROWS, ModelBars, TaskBars, role_model_chart, task_chart
from leitwerk.dashflow import agent_flow, providers_in_use
from leitwerk.dashflow import legend as flow_legend
from leitwerk.dashlanes import legend as lanes_legend
from leitwerk.dashlanes import ticket_details, ticket_rows
from leitwerk.dashtrace import trace_graph
from leitwerk.flowdata import timed_runs
from leitwerk.metrics import (
    RoleModelUsage,
    TicketRunMetric,
    UsageTotals,
    format_cache_hit,
    is_gated,
    metric_local_time,
    split_by_age,
    summarize_runs,
    usage_by_period,
    usage_by_role,
    usage_by_role_model,
)
from leitwerk.models import strip_ticket_prefix
from leitwerk.status import ProjectSnapshot, TicketStatus

FACTORY_DASHBOARDS_DIR = Path.home() / ".local/share/leitwerk"

BOARD_ORDER = ("open", "in-progress", "in-review", "done", "halted")

TERMS: tuple[tuple[str, str], ...] = (
    ("HLR", "High-level requirement: a business or product need written in specs/hlr.yaml."),
    ("REQ", "Requirement derived from exactly one HLR, with a stated way of verifying it."),
    (
        "Feature Slice",
        "One ticket (GitHub issue) that delivers a small feature end to end through all layers, "
        "so it can be tested and merged on its own.",
    ),
    (
        "Covered",
        "A REQ is covered when all Feature Slices linked to it are done; an HLR when all its "
        "REQs are covered.",
    ),
    ("Run", "One recorded execution of the agent workflow: a ticket, a task, or a single role."),
    ("Agent call", "One invocation of an AI model by a role (planner, implementer, reviewer...)."),
    ("First-pass yield", "Share of ticket and task runs approved on the first attempt."),
    ("HALT", "A run stopped by a gate or by exhausted retries; a human has to intervene."),
    ("Cached input", "Input tokens served from the provider's prompt cache, counted separately."),
    (
        "Cache hit rate",
        "Cached input divided by all input (uncached plus cached); n/a when no run "
        "recorded cache usage.",
    ),
)


def _hit(rate: float | None) -> str:
    return format_cache_hit(rate)


def _n(value: int) -> str:
    return f"{value:,}"


def _pct(share: float | None) -> str:
    return "-" if share is None else f"{share * 100:.0f}%"


def _duration(seconds: float) -> str:
    total = max(0, round(seconds))
    hours, rest = divmod(total, 3600)
    mins, secs = divmod(rest, 60)
    if hours:
        return f"{hours}h {mins:02d}m {secs:02d}s"
    if mins:
        return f"{mins}m {secs:02d}s"
    return f"{secs}s"


def _cost(cost_usd: float) -> str:
    if cost_usd <= 0.0:
        return "n/a"
    return f"${cost_usd:,.4f}" if cost_usd < 0.01 else f"${cost_usd:,.2f}"


def _num_cells(*values: str) -> str:
    return "".join(f'<td class="num">{v}</td>' for v in values)


def _day(value: datetime | None) -> str:
    return value.strftime("%Y-%m-%d %H:%M") if value else "-"


def _badge(status: str) -> str:
    _, border, text, tint = STATUS_STYLE.get(status, STATUS_STYLE["open"])
    return (
        f'<span class="badge" style="background:{tint};color:{text};border-color:{border}">'
        f"{esc(status_label(status))}</span>"
    )


def _ticket_title(ticket: TicketStatus) -> str:
    return strip_ticket_prefix(ticket.title)


def _table(headers: list[tuple[str, bool]], body: str, css_class: str = "") -> str:
    """headers: (label, right_aligned) pairs; body is pre-rendered <tr> rows."""
    cells = "".join(
        f'<th class="num">{esc(h)}</th>' if r else f"<th>{esc(h)}</th>" for h, r in headers
    )
    return (
        f'<div class="table-wrap"><table class="{css_class}"><thead><tr>{cells}</tr></thead>'
        f"<tbody>{body}</tbody></table></div>"
    )


def _collapsed(summary: str, content: str) -> str:
    """A long table behind a native <details> element: closed by default, no script needed."""
    return f'<details class="fold"><summary>{esc(summary)}</summary>{content}</details>'


def _section(section_id: str, heading: str, lead: str, body: str) -> str:
    return (
        f'<section id="{section_id}"><h2>{esc(heading)}</h2>'
        f'<p class="lead">{esc(lead)}</p>{body}</section>'
    )


def _tile(label: str, value: str, note: str = "") -> str:
    note_html = f'<div class="tile-note">{esc(note)}</div>' if note else ""
    return (
        f'<div class="tile"><div class="tile-label">{esc(label)}</div>'
        f'<div class="tile-value">{esc(value)}</div>{note_html}</div>'
    )


def _plural(count: int, singular: str, plural: str) -> str:
    return f"{count} {singular if count == 1 else plural}"


def _overview(snap: ProjectSnapshot) -> str:
    tickets = snap.tickets
    total = len(tickets)
    by_status = {s: sum(1 for t in tickets if t.status == s) for s in STATUS_STYLE}
    done = by_status["done"]
    pct = round(done / total * 100) if total else 0
    reqs_done = sum(1 for r in snap.reqs if r.status == "done")
    reqs_unsliced = sum(1 for r in snap.reqs if not r.tickets)
    hlrs_done = sum(1 for h in snap.hlrs if h.status == "done")
    open_prs = sorted({t.pr_number for t in tickets if t.pr_number})
    done_numbers = [int(t.number) for t in tickets if t.status == "done" and t.number.isdigit()]
    latest = None
    if done_numbers:
        latest = next(t for t in tickets if t.number == str(max(done_numbers)))

    slice_word = _plural(total, "Feature Slice", "Feature Slices")
    req_word = _plural(len(snap.reqs), "requirement", "requirements")
    hlr_word = _plural(len(snap.hlrs), "high-level requirement", "high-level requirements")
    unsliced = (
        f"{reqs_unsliced} {'has' if reqs_unsliced == 1 else 'have'} no Feature Slice yet"
        if reqs_unsliced
        else "every requirement is linked to a Feature Slice"
    )
    sentences = [
        f"{done} of {slice_word} {'is' if done == 1 else 'are'} done ({pct}%); "
        f"{by_status['in-review']} in review, {by_status['in-progress']} in progress, "
        f"{by_status['open']} open, {by_status['halted']} blocked.",
        f"{reqs_done} of {req_word} {'is' if reqs_done == 1 else 'are'} covered by completed "
        f"Feature Slices; {unsliced}. "
        f"{hlrs_done} of {hlr_word} {'is' if hlrs_done == 1 else 'are'} fully covered.",
    ]
    if not snap.github_connected:
        sentences.append(
            "GitHub could not be queried (offline run or gh not configured), so Feature Slice, "
            "pull request and coverage figures are empty."
        )
    sentence_html = "".join(f"<p>{esc(s)}</p>" for s in sentences)

    tiles = "".join(
        [
            _tile("Feature Slices done", f"{done} / {total}", f"{pct}% of all Feature Slices"),
            _tile(
                "In progress or review",
                str(by_status["in-progress"] + by_status["in-review"]),
                "Feature Slices",
            ),
            _tile("Open", str(by_status["open"]), "Feature Slices not started"),
            _tile("Blocked", str(by_status["halted"]), "Feature Slices halted or labelled blocked"),
            _tile(
                "Requirements covered",
                f"{reqs_done} / {len(snap.reqs)}",
                "REQs with all Feature Slices done",
            ),
            _tile(
                "HLRs fully covered", f"{hlrs_done} / {len(snap.hlrs)}", "all derived REQs covered"
            ),
            _tile("Open pull requests", str(len(open_prs)), "linked to a Feature Slice"),
            _tile(
                "Latest completed Feature Slice",
                f"#{latest.number}" if latest else "-",
                _ticket_title(latest) if latest else "no Feature Slice done yet",
            ),
        ]
    )
    bar = (
        f'<div class="bar" role="img" aria-label="{pct}% of Feature Slices done">'
        f'<span style="width:{pct}%"></span></div>'
        f'<div class="bar-caption">{done} of {total} Feature Slices done ({pct}%)</div>'
    )
    return _section(
        "overview",
        "1. Overview",
        "Where the project stands and what has been delivered so far.",
        f'<div class="tiles">{tiles}</div>{bar}<div class="prose">{sentence_html}</div>',
    )


def _gated(runs: list[TicketRunMetric]) -> list[TicketRunMetric]:
    return [m for m in runs if is_gated(m)]


def _cost_note(runs: list[TicketRunMetric]) -> str:
    cost_by_adapter: dict[str, float] = {}
    for run in runs:
        for step in run.steps:
            cost_by_adapter[step.adapter] = cost_by_adapter.get(step.adapter, 0.0) + step.cost_usd
    reported = sorted(a for a, c in cost_by_adapter.items() if c > 0)
    silent = sorted(a for a, c in cost_by_adapter.items() if c <= 0)
    text = (
        "Cost is only tracked for adapters that report it. Calls through other adapters "
        "(Codex reports none) show n/a and are not part of any cost figure, so the tracked "
        "cost understates the real spend."
    )
    if cost_by_adapter:
        text += (
            f" In this data, cost is reported by: {', '.join(reported) or 'none'}; "
            f"not reported by: {', '.join(silent) or 'none'}."
        )
    return f'<p class="callout">{esc(text)}</p>'


def _key_tiles(metrics: list[TicketRunMetric]) -> str:
    total = summarize_runs(metrics)
    gated = _gated(metrics)
    approved = sum(1 for m in gated if m.outcome == "approved")
    avg_attempts = f"{sum(m.attempts for m in gated) / len(gated):.1f}" if gated else "-"
    avg_duration = _duration(sum(m.elapsed_seconds for m in gated) / len(gated)) if gated else "-"
    return "".join(
        [
            _tile(
                "Runs",
                _n(total.runs),
                f"{len(gated)} ticket or task, {total.runs - len(gated)} single role",
            ),
            _tile("Approved", _n(approved), f"of {len(gated)} ticket and task runs"),
            _tile(
                "First-pass yield",
                _pct(total.first_pass_yield),
                f"{total.first_pass_runs} of {total.gated_runs} approved on attempt 1",
            ),
            _tile(
                "HALT rate",
                _pct(total.halt_rate),
                f"{total.halted_runs} of {total.gated_runs} ended in HALT",
            ),
            _tile("Average attempts", avg_attempts, "per ticket or task run"),
            _tile("Average duration", avg_duration, "per ticket or task run"),
            _tile("Agent calls", _n(total.calls), "model invocations in total"),
            _tile(
                "Total tokens",
                _n(total.total_tokens),
                f"{_n(total.input_tokens)} in, {_n(total.cached_input_tokens)} cached, "
                f"{_n(total.output_tokens)} out",
            ),
            _tile(
                "Cache hit rate",
                _hit(total.cache_hit_rate),
                "cached share of all input tokens",
            ),
            _tile("Tracked cost", _cost(total.cost_usd), "adapters that report cost only"),
        ]
    )


def _totals_cells(t: UsageTotals) -> str:
    return _num_cells(
        _n(t.runs),
        _n(t.calls),
        _duration(t.seconds),
        _n(t.input_tokens),
        _n(t.cached_input_tokens),
        _hit(t.cache_hit_rate),
        _n(t.output_tokens),
        _n(t.total_tokens),
        _cost(t.cost_usd),
        _pct(t.first_pass_yield),
        _pct(t.halt_rate),
    )


def _period_table(metrics: list[TicketRunMetric], now: datetime) -> str:
    usage = usage_by_period(metrics, now)
    groups = (
        ("Recent", usage.recent),
        ("Calendar weeks (ISO 8601, Monday to Sunday)", usage.weeks),
        ("Calendar months", usage.months),
        ("All time", [("All recorded runs", usage.all_time)]),
    )
    body = ""
    for title, rows in groups:
        body += f'<tr class="group"><th colspan="12">{esc(title)}</th></tr>'
        body += "".join(f"<tr><th>{esc(label)}</th>{_totals_cells(t)}</tr>" for label, t in rows)
    headers = [("Period", False)] + [
        (h, True)
        for h in (
            "Runs",
            "Agent calls",
            "Wall time",
            "Input (uncached)",
            "Input (cached)",
            "Cache hit",
            "Output",
            "Total tokens",
            "Tracked cost",
            "First-pass yield",
            "HALT rate",
        )
    ]
    return (
        "<h3>Usage by period</h3>"
        '<p class="explain">How much work was done and what it consumed, per day range, week '
        "and month. Wall time is the sum of run durations. First-pass yield and HALT rate count "
        "ticket and task runs only; a dash means no such run in the period. "
        "Cached input reads 0 for runs recorded before cache tracking existed. Cache hit is "
        "cached input divided by all input (uncached plus cached); it is n/a when no run in the "
        "row recorded cache usage, and runs from before cache tracking are left out of it.</p>"
        + _table(headers, body)
    )


def _role_cells(r: RoleModelUsage) -> str:
    return _num_cells(
        _n(r.calls),
        _duration(r.seconds),
        _n(r.input_tokens),
        _n(r.cached_input_tokens),
        _hit(r.cache_hit_rate),
        _n(r.output_tokens),
        _n(r.total_tokens),
        _cost(r.cost_usd),
    ) + (f'<td class="nw">{_day(r.first_used)}</td><td class="nw">{_day(r.last_used)}</td>')


def _role_groups(
    rows: list[RoleModelUsage], subtotals: dict[str, RoleModelUsage]
) -> list[tuple[RoleModelUsage, list[RoleModelUsage]]]:
    by_role: dict[str, list[RoleModelUsage]] = {}
    for row in rows:
        by_role.setdefault(row.role, []).append(row)
    return [(subtotals[role], models) for role, models in sorted(by_role.items())]


def _model_labels(models: list[RoleModelUsage]) -> list[str]:
    """Model names, with the adapter added only where one model name appears twice."""
    names = [m.model for m in models]
    return [
        f"{m.model} ({m.adapter})" if names.count(m.model) > 1 else m.model or "unknown"
        for m in models
    ]


def _role_model_table(groups: list[tuple[RoleModelUsage, list[RoleModelUsage]]]) -> str:
    body = ""
    for total, models in groups:
        if len(models) == 1:
            only = models[0]
            body += (
                f'<tr class="role-row"><td><strong>{esc(total.role)}</strong> '
                f'<span class="muted">{esc(only.model)}</span></td>'
                f"<td>{esc(only.adapter)}</td>{_role_cells(only)}</tr>"
            )
            continue
        body += (
            f'<tr class="role-row"><td><strong>{esc(total.role)}</strong> '
            f'<span class="muted">all {len(models)} models</span></td><td></td>'
            f"{_role_cells(total)}</tr>"
        )
        for model, label in zip(models, _model_labels(models), strict=True):
            body += (
                f'<tr class="model-row"><td class="indent">{esc(label)}</td>'
                f"<td>{esc(model.adapter)}</td>{_role_cells(model)}</tr>"
            )
    headers = (
        [("Role and model", False), ("Adapter", False)]
        + [
            (h, True)
            for h in (
                "Calls",
                "Time",
                "Input (uncached)",
                "Input (cached)",
                "Cache hit",
                "Output",
                "Total tokens",
                "Tracked cost",
            )
        ]
        + [("First used", False), ("Last used", False)]
    )
    return _table(
        headers,
        body or '<tr><td colspan="12" class="muted">No agent calls recorded.</td></tr>',
        "compact",
    )


def _role_model_section(metrics: list[TicketRunMetric], local_tz: tzinfo) -> str:
    rows = usage_by_role_model(metrics, local_tz)
    groups = _role_groups(rows, usage_by_role(metrics, local_tz))
    days = sorted(d for d in (r.first_used for r in rows) if d) + sorted(
        d for d in (r.last_used for r in rows) if d
    )
    covers = (
        f"All recorded runs, {days[0].date().isoformat()} to {days[-1].date().isoformat()}."
        if days
        else "All recorded runs."
    )
    chart = role_model_chart(
        [
            (
                total.role,
                [
                    ModelBars(
                        label,
                        m.input_tokens,
                        m.cached_input_tokens,
                        m.output_tokens,
                        m.cost_usd,
                    )
                    for m, label in zip(models, _model_labels(models), strict=True)
                ],
            )
            for total, models in groups
        ]
    )
    return (
        "<h3>Usage by role and model</h3>"
        f'<p class="explain">Which model served which role. A role with several models switched '
        f"model; compare first and last use (local time) to see when. Period: {esc(covers)}</p>"
        + (f'<div class="chart-wrap">{chart}</div>' if chart else "")
        + _role_model_table(groups)
    )


def _task_label(run: TicketRunMetric) -> str:
    title = strip_ticket_prefix(run.issue_title)
    if run.kind == "run":
        return title or run.issue_number
    prefix = f"#{run.issue_number}" if run.kind == "ticket" else f"task {run.issue_number}"
    return f"{prefix} {title}".strip()


def _kind_label(kind: str) -> str:
    return {"ticket": "Ticket", "task": "Task", "run": "Role run"}.get(kind, kind)


def _roles_cell(run: TicketRunMetric) -> str:
    counts: dict[str, int] = {}
    for step in run.steps:
        key = f"{step.role}: {step.model}"
        counts[key] = counts.get(key, 0) + 1
    if not counts:
        return '<span class="muted">not recorded</span>'
    return "<br>".join(esc(key) + (f" x{n}" if n > 1 else "") for key, n in counts.items())


def _outcome_badge(run: TicketRunMetric) -> str:
    if run.outcome == "approved":
        status = "done"
    elif run.outcome in {"halt", "error"}:
        status = "halted"
    else:
        status = "open"
    suffix = " (first pass)" if run.first_pass else ""
    _, border, text, tint = STATUS_STYLE[status]
    return (
        f'<span class="badge" style="background:{tint};color:{text};border-color:{border}">'
        f"{esc(run.outcome + suffix)}</span>"
    )


def _task_table(
    recent: list[TicketRunMetric], older: list[TicketRunMetric], local_tz: tzinfo
) -> str:
    ordered = sorted(enumerate(recent), key=lambda p: (p[1].timestamp, p[0]), reverse=True)
    rows = ""
    for _, run in ordered:
        when = metric_local_time(run.timestamp, local_tz)
        when_text = when.strftime("%Y-%m-%d %H:%M") if when else "-"
        pr = (
            f' <a href="{esc(run.pr_url)}" target="_blank" rel="noopener">PR</a>'
            if run.pr_url
            else ""
        )
        rows += (
            f'<tr><td class="nw">{esc(when_text)}</td>'
            f"<td>{esc(_task_label(run))}{pr}</td><td>{_outcome_badge(run)}</td>"
            f"<td>{esc(run.model_profile) or '-'}</td>"
            f'<td class="num">{run.attempts}</td>'
            f'<td class="num">{_duration(run.elapsed_seconds)}</td>'
            f'<td class="num">{_n(run.input_tokens)}</td>'
            f'<td class="num">{_n(run.cached_input_tokens)}</td>'
            f'<td class="num">{_hit(run.cache_hit_rate)}</td>'
            f'<td class="num">{_n(run.output_tokens)}</td>'
            f'<td class="num">{_cost(run.cost_usd)}</td>'
            f'<td class="roles">{_roles_cell(run)}</td></tr>'
        )
    if older:
        total = summarize_runs(older)
        rows += (
            f'<tr class="role-row"><td></td><td><strong>Older '
            f"({_plural(len(older), 'task', 'tasks')})</strong> "
            f'<span class="muted">summed</span></td><td></td><td></td><td></td>'
            + _num_cells(
                _duration(total.seconds),
                _n(total.input_tokens),
                _n(total.cached_input_tokens),
                _hit(total.cache_hit_rate),
                _n(total.output_tokens),
                _cost(total.cost_usd),
            )
            + "<td></td></tr>"
        )
    headers = (
        [("Started", False), ("Task", False), ("Outcome", False), ("Model profile", False)]
        + [
            (h, True)
            for h in (
                "Attempts",
                "Duration",
                "Input (uncached)",
                "Input (cached)",
                "Cache hit",
                "Output",
                "Cost",
            )
        ]
        + [("Roles and models", False)]
    )
    return _table(
        headers,
        rows or '<tr><td colspan="12" class="muted">No runs recorded.</td></tr>',
        "compact",
    )


def _task_chart_rows(recent: list[TicketRunMetric]) -> list[TaskBars]:
    """One bar group per task label, newest first; repeated single role runs are summed."""
    groups: dict[str, list[TicketRunMetric]] = {}
    for run in sorted(recent, key=lambda m: m.timestamp, reverse=True):
        groups.setdefault(_task_label(run), []).append(run)
    return [
        TaskBars(
            _truncate_label(label + (f"  x{len(runs)}" if len(runs) > 1 else "")),
            sum(r.input_tokens for r in runs),
            sum(r.cached_input_tokens for r in runs),
            sum(r.output_tokens for r in runs),
            sum(r.cost_usd for r in runs),
            sum(r.elapsed_seconds for r in runs),
        )
        for label, runs in list(groups.items())[:MAX_TASK_ROWS]
    ]


def _truncate_label(text: str, limit: int = 56) -> str:
    return text if len(text) <= limit else text[: limit - 3].rstrip() + "..."


def _task_section(metrics: list[TicketRunMetric], now: datetime, days: int) -> str:
    local_tz = now.tzinfo or UTC
    recent, older, first_day = split_by_age(metrics, now, days)
    period = f"Last {days} days ({first_day.isoformat()} to {now.date().isoformat()})"
    tail = (
        f" {_plural(len(older), 'older task', 'older tasks')} are summed in one row."
        if older
        else ""
    )
    chart_rows = _task_chart_rows(recent)
    chart_note = " The chart sums runs with the same name, newest first." + (
        f" It shows the newest {MAX_TASK_ROWS} of its groups."
        if len(set(map(_task_label, recent))) > MAX_TASK_ROWS
        else ""
    )
    chart = task_chart(chart_rows)
    return (
        "<h3>Usage by task</h3>"
        f'<p class="explain">Period: {esc(period)}; {_plural(len(recent), "task", "tasks")}.{tail} '
        "One row per recorded run, newest first: tickets and tasks that went through the full "
        "plan, implement and review loop, and single role runs such as slicing or test "
        f"authoring. Times are local. The window is the [usage] days setting in "
        f"budgets.toml.{chart_note}</p>"
        + (f'<div class="chart-wrap">{chart}</div>' if chart else "")
        + _collapsed(
            f"Show all {_plural(len(recent), 'task', 'tasks')} of the last {days} days",
            _task_table(recent, older, local_tz),
        )
    )


def _metrics_section(snap: ProjectSnapshot, now: datetime) -> str:
    metrics = list(snap.metrics)
    tz_name = now.strftime("%Z") or "UTC"
    if not metrics:
        body = (
            '<p class="callout">No runs have been recorded for this repository yet. Metrics '
            "appear after the first ticket, task or role run.</p>"
        )
    else:
        body = (
            f'<div class="tiles tiles-5">{_key_tiles(metrics)}</div>'
            + _cost_note(metrics)
            + _period_table(metrics, now)
            + _role_model_section(metrics, now.tzinfo or UTC)
            + _task_section(metrics, now, snap.usage_days)
        )
    return _section(
        "metrics",
        "6. Agent usage and quality metrics",
        f"What the agent workflow produced and consumed. Days, weeks and months use local time "
        f"({tz_name}). The key figures and the period table cover all recorded runs.",
        body,
    )


def _board(snap: ProjectSnapshot) -> str:
    columns = ""
    for status in BOARD_ORDER:
        _, border, text, tint = STATUS_STYLE[status]
        items = [t for t in snap.tickets if t.status == status]
        cards = ""
        for t in items:
            reqs = "".join(f'<span class="chip">{esc(r)}</span>' for r in t.req_ids)
            pr = (
                f'<a href="{esc(t.pr_url)}" target="_blank" rel="noopener">PR #{esc(t.pr_number)}'
                "</a>"
                if t.pr_url and t.pr_number
                else ""
            )
            cards += (
                f'<div class="card" style="border-left-color:{border}">'
                f'<div class="card-head"><a href="{esc(t.url)}" target="_blank" '
                f'rel="noopener">#{esc(t.number)}</a>{pr}</div>'
                f'<div class="card-title">{esc(_ticket_title(t))}</div>'
                f'<div class="card-meta">{reqs or "<span class=muted>no REQ linked</span>"}</div>'
                "</div>"
            )
        cards = cards or '<div class="empty">None</div>'
        columns += (
            f'<div class="col" style="border-top-color:{border}">'
            f'<h3 style="background:{tint};color:{text}">{esc(status_label(status))}'
            f'<span class="count">{len(items)}</span></h3>{cards}</div>'
        )
    return _section(
        "board",
        "2. Delivery board",
        "Every Feature Slice ticket by its current state, derived from GitHub labels, issue "
        "state and open pull requests.",
        f'<div class="board">{columns}</div>',
    )


def _traceability(snap: ProjectSnapshot) -> str:
    return _section(
        "traceability",
        "3. Requirements traceability",
        "How each high-level requirement (HLR) breaks down into requirements (REQ) and which "
        "work implements them: Feature Slices with their pull requests and follow-ups, plus "
        "other issues that name a requirement.",
        trace_graph(snap),
    )


def _agent_flow_section(snap: ProjectSnapshot, now: datetime) -> str:
    recent, _, first_day = split_by_age(list(snap.metrics), now, snap.usage_days)
    profile = f"Active model profile: {snap.model_profile}. " if snap.model_profile else ""
    runs = timed_runs(recent)
    return _section(
        "agent-flow",
        "4. Agent flow",
        f"Every role of the project with its model and what it did since {first_day.isoformat()} "
        f"(the [usage] days setting, {snap.usage_days} days). {profile}Arrows follow the order "
        "of the ticket loop; their width and number count how often that handoff really "
        "happened in the recorded runs.",
        flow_legend(providers_in_use(snap.roles, runs))
        + agent_flow(snap.roles, recent, runs)
        + '<p class="hint">Side branches show the loop roles only; halts of other roles count '
        "in their own box.</p>",
    )


def _ticket_flow_section(snap: ProjectSnapshot, now: datetime) -> str:
    recent, _, first_day = split_by_age(list(snap.metrics), now, snap.usage_days)
    known = {t.number: t for t in (*snap.tickets, *snap.work_items)}
    rows = ticket_rows(recent, timed_runs(recent), known)
    tz = now.tzinfo or UTC
    if rows:
        body = lanes_legend() + "".join(ticket_details(row, tz) for row in rows)
    else:
        body = '<p class="callout">No role runs were recorded in this window.</p>'
    return _section(
        "ticket-flow",
        "5. Ticket flow",
        f"What ran for each ticket since {first_day.isoformat()}, one lane per role on a shared "
        "time axis. Open a ticket to see it. Idle gaps over ten minutes are cut and marked, so "
        "bars stay readable; hover a bar for model, duration, tokens and verdict. Times are "
        "local.",
        body,
    )


def _debt_section(snap: ProjectSnapshot) -> str:
    total = len(snap.shortcuts)
    loose = sum(1 for s in snap.shortcuts if not s.has_trigger)
    if not total:
        body = "<p>No shortcut markers found.</p>"
    else:
        rows = "".join(
            f"<tr><td><code>{esc(s.path)}:{s.line}</code></td><td>{esc(s.ceiling)}</td>"
            f"<td>{esc(s.upgrade) if s.has_trigger else '<strong>no-trigger</strong>'}</td></tr>"
            for s in snap.shortcuts
        )
        body = _table([("Location", False), ("Ceiling", False), ("Upgrade when", False)], rows)
    return _section(
        "debt",
        "Shortcut ledger",
        f"{total} deliberate shortcuts, {loose} without an upgrade trigger. "
        "Each one is a code comment that starts with shortcut: and names the limit and "
        "the upgrade trigger.",
        body,
    )


def _terms() -> str:
    items = "".join(f"<dt>{esc(k)}</dt><dd>{esc(v)}</dd>" for k, v in TERMS)
    return _section(
        "terms",
        "Terms used in this report",
        "Short definitions for readers new to the project tooling.",
        f"<dl>{items}</dl>",
    )


CSS = """
:root { --ink:#1F2933; --muted:#52606D; --line:#D5DAE1; --bg:#F4F5F7; --card:#FFFFFF;
  --accent:#1F3A5F; --soft:#EEF1F5; }
* { box-sizing:border-box; }
body { margin:0; background:var(--bg); color:var(--ink); font-size:14px; line-height:1.5;
  font-family:system-ui,-apple-system,"Segoe UI",Roboto,"Helvetica Neue",Arial,sans-serif; }
.wrap { max-width:1280px; margin:0 auto; padding:28px 28px 48px; }
header { border-bottom:3px solid var(--accent); padding-bottom:14px; margin-bottom:8px; }
h1 { margin:0; font-size:28px; letter-spacing:-0.01em; color:var(--accent); }
.subtitle { color:var(--muted); margin-top:4px; }
.about { margin:10px 0 0; max-width:900px; }
section { margin-top:36px; }
h2 { margin:0 0 4px; font-size:20px; color:var(--accent); }
h3 { margin:26px 0 4px; font-size:15px; }
.lead, .explain, .hint, .muted, .tile-note, .bar-caption { color:var(--muted); }
.lead { margin:0 0 14px; }
.explain { margin:0 0 8px; max-width:960px; font-size:13px; }
.hint { font-size:12px; margin:6px 0 0; }
.muted { font-size:12px; }
.prose p { margin:6px 0; max-width:960px; }
.tiles { display:grid; grid-template-columns:repeat(4,1fr); gap:12px; }
.tiles-5 { grid-template-columns:repeat(5,1fr); }
.tile { background:var(--card); border:1px solid var(--line); border-top:3px solid var(--accent);
  border-radius:4px; padding:12px 14px; }
.tile-label { font-size:11px; letter-spacing:0.05em; text-transform:uppercase; color:var(--muted); }
.tile-value { font-size:24px; font-weight:650; margin-top:2px; font-variant-numeric:tabular-nums; }
.tile-note { font-size:12px; }
.bar { height:10px; background:#DDE2E8; border-radius:5px; overflow:hidden; margin-top:16px; }
.bar span { display:block; height:100%; background:var(--accent); }
.bar-caption { font-size:12px; margin:4px 0 8px; }
.callout { background:var(--soft); border-left:4px solid var(--accent); padding:10px 14px;
  margin:14px 0 0; max-width:960px; }
.fold > summary { cursor:pointer; margin:10px 0 6px; color:var(--muted, #555); }
.table-wrap { overflow-x:auto; background:var(--card); border:1px solid var(--line);
  border-radius:4px; }
table { width:100%; border-collapse:collapse; }
th, td { padding:7px 8px; border-bottom:1px solid var(--line); text-align:left;
  vertical-align:top; font-size:12.5px; }
thead th { background:var(--soft); font-size:11px; letter-spacing:0.04em;
  text-transform:uppercase; color:var(--muted); vertical-align:bottom; }
tbody tr:last-child td, tbody tr:last-child th { border-bottom:0; }
tbody th { font-weight:600; }
.nw { white-space:nowrap; }
.num { text-align:right; font-variant-numeric:tabular-nums; white-space:nowrap; }
tr.group th { background:#E4E9EF; font-size:11px; letter-spacing:0.05em; text-transform:uppercase;
  color:var(--accent); }
.phase { display:inline-block; margin-left:12px; padding:2px 12px; border-radius:12px;
  font-size:14px; font-weight:700; letter-spacing:0.04em; text-transform:uppercase;
  vertical-align:middle; border:1px solid; }
.phase-pilot { background:#FFF3D6; color:#7A4B00; border-color:#D9A441; }
.phase-profile { background:#E4E9EF; color:#2B3A4A; border-color:#9AA8B6; }
.phase-maintain { background:#DDEFE3; color:#14532D; border-color:#4C9A6A; }
.badge { display:inline-block; padding:1px 8px; border:1px solid; border-radius:10px;
  font-size:11px; font-weight:600; white-space:nowrap; }
.board { display:grid; grid-template-columns:repeat(5,1fr); gap:12px; align-items:start; }
.col { background:#ECEFF3; border:1px solid var(--line); border-top:4px solid; border-radius:4px;
  padding:0 8px 8px; min-height:120px; }
.col h3 { margin:0 -8px 8px; padding:7px 10px; font-size:12px; letter-spacing:0.05em;
  text-transform:uppercase; display:flex; justify-content:space-between; }
.card { background:var(--card); border:1px solid var(--line); border-left:5px solid;
  border-radius:3px; padding:8px 10px; margin-bottom:8px; break-inside:avoid; }
.card-head { display:flex; justify-content:space-between; font-weight:600; font-size:12.5px; }
.card-title { margin:3px 0 6px; font-size:12.5px; }
.card-meta { display:flex; flex-wrap:wrap; gap:4px; }
.chip { background:var(--soft); border:1px solid var(--line); border-radius:3px; padding:0 5px;
  font-family:ui-monospace,Menlo,Consolas,monospace; font-size:10.5px; }
.empty { color:var(--muted); font-size:12px; padding:4px 2px; }
.legend { display:flex; flex-wrap:wrap; gap:16px; margin:4px 0 8px; font-size:12px; }
.legend-item { display:inline-flex; align-items:center; gap:6px; }
.swatch.line { height:0; width:22px; border-width:0 0 3px; border-radius:0; }
.swatch.solid { background:#6B7280; border-color:#6B7280; }
.swatch.hatched { border-color:#6B7280;
  background:repeating-linear-gradient(135deg,#6B7280 0 3px,#fff 3px 6px); }
.swatch.halted { border:2px dashed #D55E00; background:#F4F6F9; }
details.ticket { background:var(--card); border:1px solid var(--line); border-radius:4px;
  margin:6px 0; }
details.ticket > summary { cursor:pointer; padding:8px 12px; display:flex; gap:12px;
  align-items:baseline; }
details.ticket[open] > summary { border-bottom:1px solid var(--line); }
.tk-num { font-weight:700; color:var(--accent); min-width:34px; }
.tk-title { flex:1; font-weight:600; }
.tk-meta { color:var(--muted); font-size:12px; white-space:nowrap; }
details.ticket svg.lanes { display:block; width:100%; height:auto; padding:6px 8px;
  font-family:inherit; }
details.ticket .hint { margin:0 12px 8px; }
svg#flow-svg { width:100%; height:auto; background:var(--card); border:1px solid var(--line);
  border-radius:4px; font-family:inherit; }
.swatch { width:16px; height:12px; border:1.5px solid; border-radius:2px; }
svg#trace-svg { width:100%; height:auto; background:var(--card); border:1px solid var(--line);
  border-radius:4px; font-family:inherit; }
svg .colhead { font-size:11px; letter-spacing:0.06em; fill:var(--muted); font-weight:600; }
svg .edge { fill:none; stroke:#9AA5B1; stroke-width:1.1; opacity:0.55; }
svg .node a { cursor:pointer; }
svg .node a:hover text:first-of-type { text-decoration:underline; }
svg .prs a { text-decoration:underline; }
svg .kind-tag text { font-size:8.5px; font-weight:700; letter-spacing:0.05em; fill:#fff; }
.kind { display:inline-block; padding:0 7px; border-radius:7px; font-size:9.5px; font-weight:700;
  letter-spacing:0.05em; color:#fff; line-height:14px; }
.kind-slice, svg .kind-slice rect { background:#1F3A5F; fill:#1F3A5F; }
.kind-defect, svg .kind-defect rect { background:#6A4C93; fill:#6A4C93; }
.kind-task, svg .kind-task rect { background:#7A6A3A; fill:#7A6A3A; }
.kind-other, svg .kind-other rect { background:#6B7280; fill:#6B7280; }
.chart-wrap { background:var(--card); border:1px solid var(--line); border-radius:4px;
  padding:6px 8px; margin:8px 0 12px; }
svg.chart { display:block; height:auto; font-family:inherit; }
svg.chart * { stroke-linejoin:round; }
table.compact th, table.compact td { padding:4px 7px; font-size:12px; }
tr.role-row td { background:#F4F6F9; font-weight:500; }
table.compact td.indent { padding-left:24px; }
td.roles { font-size:11px; color:var(--muted); }
svg.tracing .node { opacity:0.25; }
svg.tracing .edge { opacity:0.08; }
svg.tracing .node.on { opacity:1; }
svg.tracing .edge.on { opacity:1; stroke:var(--accent); stroke-width:2; }
.req-row { margin-bottom:4px; }
code { font-family:ui-monospace,Menlo,Consolas,monospace; font-size:12px; }
a { color:var(--accent); }
dl { display:grid; grid-template-columns:max-content 1fr; gap:4px 18px; margin:0; max-width:960px; }
dt { font-weight:600; }
dd { margin:0; }
footer { margin-top:36px; color:var(--muted); font-size:12px; border-top:1px solid var(--line);
  padding-top:10px; }
@media (max-width:1100px) { .board { grid-template-columns:repeat(3,1fr); } }
@media (max-width:900px) {
  .wrap { padding:16px; }
  .tiles, .tiles-5 { grid-template-columns:repeat(2,1fr); }
  .board { grid-template-columns:repeat(2,1fr); }
}
@media print {
  body { background:#fff; font-size:11px; -webkit-print-color-adjust:exact;
    print-color-adjust:exact; }
  .wrap { max-width:none; padding:0; }
  * { box-shadow:none !important; }
  section { break-before:page; margin-top:0; }
  section#overview { break-before:auto; margin-top:24px; }
  tr, .card, .tile, svg { break-inside:avoid; }
  .table-wrap { overflow:visible; }
  a { color:inherit; text-decoration:none; }
  .hint { display:none; }
}
"""

JS = """
(function () {
  var svg = document.getElementById('trace-svg');
  if (!svg) { return; }
  var edges = [].slice.call(svg.querySelectorAll('.edge'));
  var nodes = [].slice.call(svg.querySelectorAll('.node'));
  function connected(id) {
    var ids = {}, hot = [];
    ids[id] = true;
    [['a', 'b'], ['b', 'a']].forEach(function (pair) {
      var seen = {}, stack = [id];
      seen[id] = true;
      while (stack.length) {
        var cur = stack.pop();
        edges.forEach(function (e) {
          if (e.dataset[pair[0]] === cur) {
            var next = e.dataset[pair[1]];
            hot.push(e);
            ids[next] = true;
            if (!seen[next]) { seen[next] = true; stack.push(next); }
          }
        });
      }
    });
    return { ids: ids, hot: hot };
  }
  function clear() {
    svg.classList.remove('tracing');
    nodes.concat(edges).forEach(function (el) { el.classList.remove('on'); });
  }
  nodes.forEach(function (node) {
    node.addEventListener('mouseenter', function () {
      var found = connected(node.dataset.id);
      svg.classList.add('tracing');
      nodes.forEach(function (n) { if (found.ids[n.dataset.id]) { n.classList.add('on'); } });
      found.hot.forEach(function (e) { e.classList.add('on'); });
    });
    node.addEventListener('mouseleave', clear);
  });
})();
"""


def _phase_badge(snap: ProjectSnapshot) -> str:
    phase = esc(snap.project_phase)
    badge = f'<span class="phase phase-{phase}" title="Project phase">Phase: {phase}</span>'
    if snap.model_profile:
        name = esc(snap.model_profile)
        badge += (
            f'<span class="phase phase-profile" title="Active model profile">'
            f"Model profile: {name}</span>"
        )
    return badge


def _pilot_gate_callout(snap: ProjectSnapshot) -> str:
    if snap.project_phase != "pilot":
        return ""
    lines = snap.pilot_exit_lines or ["Not available without GitHub."]
    items = "".join(f"<li>{esc(line)}</li>" for line in lines)
    return (
        '<div class="callout"><strong>Pilot exit gate</strong> '
        "(required before phase maintain, run <code>leitwerk gate pilot-exit</code>)"
        f"<ul>{items}</ul></div>"
    )


def render_dashboard_html(snap: ProjectSnapshot, *, now: datetime | None = None) -> str:
    """Render the single-file, offline project status report."""
    ref_now = now or datetime.now().astimezone()
    generated = metric_local_time(snap.generated_at, ref_now.tzinfo or UTC) or ref_now
    subtitle = " | ".join(
        [
            f"Generated {generated.strftime('%Y-%m-%d %H:%M %Z').strip()}",
            f"Baseline: {snap.baseline_name or 'not frozen yet'}",
            f"Language: {snap.language}",
            f"Leitwerk {__version__}",
        ]
    )
    about = (
        f"Delivery progress and agent usage of the {snap.repo_name} project. Leitwerk is the "
        "tooling that slices frozen specifications into tickets and has AI agents plan, "
        "implement and review them."
    )
    sections = "".join(
        [
            _overview(snap),
            _board(snap),
            _traceability(snap),
            _agent_flow_section(snap, ref_now),
            _ticket_flow_section(snap, ref_now),
            _metrics_section(snap, ref_now),
            _debt_section(snap),
            _terms(),
        ]
    )
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{esc(snap.repo_name)}: Project Status</title>
<style>{CSS}</style>
</head>
<body>
<div class="wrap">
<header>
<h1>{esc(snap.repo_name)}: Project Status{_phase_badge(snap)}</h1>
<div class="subtitle">{esc(subtitle)}</div>
{_pilot_gate_callout(snap)}
<p class="about">{esc(about)}</p>
</header>
{sections}
<footer>Static report generated by Leitwerk {__version__} from the repository specs, GitHub
issues and the local run metrics. It contains no scripts beyond hover highlighting and loads
nothing from the network.</footer>
</div>
<script>{JS}</script>
</body>
</html>
"""


def write_dashboard_html(
    repo_root: Path,
    snap: ProjectSnapshot,
    *,
    out_file: Path | None = None,
) -> Path:
    if out_file is None:
        slug = "".join(ch if ch.isalnum() or ch in "-_" else "-" for ch in repo_root.resolve().name)
        target = FACTORY_DASHBOARDS_DIR / (slug or "factory") / "dashboard.html"
    else:
        target = out_file
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(render_dashboard_html(snap), encoding="utf-8")
    return target
