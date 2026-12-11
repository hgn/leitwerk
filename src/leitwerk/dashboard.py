from __future__ import annotations

import html
from datetime import UTC, datetime, tzinfo
from pathlib import Path

from leitwerk import __version__
from leitwerk.metrics import (
    RoleModelUsage,
    TicketRunMetric,
    UsageTotals,
    format_cache_hit,
    metric_local_time,
    summarize_runs,
    usage_by_period,
    usage_by_role_model,
)
from leitwerk.models import strip_ticket_prefix
from leitwerk.status import ProjectSnapshot, ReqStatus, TicketStatus

FACTORY_DASHBOARDS_DIR = Path.home() / ".local/share/leitwerk"

# Okabe-Ito based, so the five states stay apart for the common colour-vision deficiencies.
# Text labels always accompany the colour; blocked is additionally dashed in the graph.
STATUS_STYLE: dict[str, tuple[str, str, str, str]] = {
    # status: (label, border, text, tint)
    "open": ("Open", "#6B7280", "#374151", "#F0F1F3"),
    "in-progress": ("In progress", "#2B8CC4", "#14587F", "#E3F1FA"),
    "in-review": ("In review", "#B0568B", "#78325C", "#F6E8F0"),
    "done": ("Done", "#009E73", "#00573F", "#E1F3EC"),
    "halted": ("Blocked", "#D55E00", "#8A3A00", "#FBE8DB"),
}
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


def _esc(value: object) -> str:
    return html.escape(str(value), quote=True)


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


def _status_label(status: str) -> str:
    return STATUS_STYLE.get(status, STATUS_STYLE["open"])[0]


def _badge(status: str) -> str:
    _, border, text, tint = STATUS_STYLE.get(status, STATUS_STYLE["open"])
    return (
        f'<span class="badge" style="background:{tint};color:{text};border-color:{border}">'
        f"{_esc(_status_label(status))}</span>"
    )


def _ticket_title(ticket: TicketStatus) -> str:
    return strip_ticket_prefix(ticket.title)


def _truncate(text: str, width_px: int, font_px: float, bold: bool) -> str:
    limit = max(4, int(width_px / (font_px * (0.57 if bold else 0.52))))
    return text if len(text) <= limit else text[: limit - 3].rstrip() + "..."


def _table(headers: list[tuple[str, bool]], body: str, css_class: str = "") -> str:
    """headers: (label, right_aligned) pairs; body is pre-rendered <tr> rows."""
    cells = "".join(
        f'<th class="num">{_esc(h)}</th>' if r else f"<th>{_esc(h)}</th>" for h, r in headers
    )
    return (
        f'<div class="table-wrap"><table class="{css_class}"><thead><tr>{cells}</tr></thead>'
        f"<tbody>{body}</tbody></table></div>"
    )


def _section(section_id: str, heading: str, lead: str, body: str) -> str:
    return (
        f'<section id="{section_id}"><h2>{_esc(heading)}</h2>'
        f'<p class="lead">{_esc(lead)}</p>{body}</section>'
    )


def _tile(label: str, value: str, note: str = "") -> str:
    note_html = f'<div class="tile-note">{_esc(note)}</div>' if note else ""
    return (
        f'<div class="tile"><div class="tile-label">{_esc(label)}</div>'
        f'<div class="tile-value">{_esc(value)}</div>{note_html}</div>'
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
    sentence_html = "".join(f"<p>{_esc(s)}</p>" for s in sentences)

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
    return [m for m in runs if m.kind != "run"]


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
    return f'<p class="callout">{_esc(text)}</p>'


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
        body += f'<tr class="group"><th colspan="12">{_esc(title)}</th></tr>'
        body += "".join(f"<tr><th>{_esc(label)}</th>{_totals_cells(t)}</tr>" for label, t in rows)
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


def _role_model_table(rows: list[RoleModelUsage]) -> str:
    body = (
        "".join(
            f"<tr><td>{_esc(r.role)}</td><td>{_esc(r.model)}</td><td>{_esc(r.adapter)}</td>"
            + _num_cells(
                _n(r.calls),
                _duration(r.seconds),
                _n(r.input_tokens),
                _n(r.cached_input_tokens),
                _hit(r.cache_hit_rate),
                _n(r.output_tokens),
                _n(r.total_tokens),
                _cost(r.cost_usd),
            )
            + f'<td class="nw">{_day(r.first_used)}</td>'
            + f'<td class="nw">{_day(r.last_used)}</td></tr>'
            for r in rows
        )
        or '<tr><td colspan="13" class="muted">No agent calls recorded.</td></tr>'
    )
    headers = (
        [("Role", False), ("Model", False), ("Adapter", False)]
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
    return (
        "<h3>Usage by role and model</h3>"
        '<p class="explain">Which model served which role, and when. A role with several rows '
        "switched model; compare first and last use (local time) to see when.</p>"
        + _table(headers, body)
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
    return "<br>".join(_esc(key) + (f" x{n}" if n > 1 else "") for key, n in counts.items())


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
        f"{_esc(run.outcome + suffix)}</span>"
    )


def _task_table(metrics: list[TicketRunMetric], local_tz: tzinfo) -> str:
    ordered = sorted(enumerate(metrics), key=lambda p: (p[1].timestamp, p[0]), reverse=True)
    rows = ""
    for _, run in ordered:
        when = metric_local_time(run.timestamp, local_tz)
        when_text = when.strftime("%Y-%m-%d %H:%M") if when else "-"
        pr = (
            f' <a href="{_esc(run.pr_url)}" target="_blank" rel="noopener">PR</a>'
            if run.pr_url
            else ""
        )
        rows += (
            f'<tr><td class="nw">{_esc(when_text)}</td>'
            f'<td class="nw">{_esc(_kind_label(run.kind))}</td>'
            f"<td>{_esc(_task_label(run))}{pr}</td><td>{_outcome_badge(run)}</td>"
            f'<td class="num">{run.attempts}</td>'
            f'<td class="num">{_duration(run.elapsed_seconds)}</td>'
            f'<td class="num">{_n(run.input_tokens)}</td>'
            f'<td class="num">{_n(run.cached_input_tokens)}</td>'
            f'<td class="num">{_hit(run.cache_hit_rate)}</td>'
            f'<td class="num">{_n(run.output_tokens)}</td>'
            f'<td class="num">{_cost(run.cost_usd)}</td><td>{_roles_cell(run)}</td></tr>'
        )
    headers = (
        [("Started", False), ("Kind", False), ("Task", False), ("Outcome", False)]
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
    return (
        "<h3>Usage by task</h3>"
        '<p class="explain">One row per recorded run, newest first: tickets and tasks that went '
        "through the full plan, implement and review loop, and single role runs such as slicing "
        "or test authoring. Times are local.</p>"
        + _table(headers, rows or '<tr><td colspan="12" class="muted">No runs recorded.</td></tr>')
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
            + _role_model_table(usage_by_role_model(metrics, now.tzinfo or UTC))
            + _task_table(metrics, now.tzinfo or UTC)
        )
    return _section(
        "metrics",
        "4. Agent usage and quality metrics",
        f"What the agent workflow produced and consumed. Days, weeks and months use local time "
        f"({tz_name}).",
        body,
    )


def _board(snap: ProjectSnapshot) -> str:
    columns = ""
    for status in BOARD_ORDER:
        _, border, text, tint = STATUS_STYLE[status]
        items = [t for t in snap.tickets if t.status == status]
        cards = ""
        for t in items:
            reqs = "".join(f'<span class="chip">{_esc(r)}</span>' for r in t.req_ids)
            pr = (
                f'<a href="{_esc(t.pr_url)}" target="_blank" rel="noopener">PR #{_esc(t.pr_number)}'
                "</a>"
                if t.pr_url and t.pr_number
                else ""
            )
            cards += (
                f'<div class="card" style="border-left-color:{border}">'
                f'<div class="card-head"><a href="{_esc(t.url)}" target="_blank" '
                f'rel="noopener">#{_esc(t.number)}</a>{pr}</div>'
                f'<div class="card-title">{_esc(_ticket_title(t))}</div>'
                f'<div class="card-meta">{reqs or "<span class=muted>no REQ linked</span>"}</div>'
                "</div>"
            )
        cards = cards or '<div class="empty">None</div>'
        columns += (
            f'<div class="col" style="border-top-color:{border}">'
            f'<h3 style="background:{tint};color:{text}">{_esc(_status_label(status))}'
            f'<span class="count">{len(items)}</span></h3>{cards}</div>'
        )
    return _section(
        "board",
        "2. Delivery board",
        "Every Feature Slice ticket by its current state, derived from GitHub labels, issue "
        "state and open pull requests.",
        f'<div class="board">{columns}</div>',
    )


def _legend() -> str:
    items = "".join(
        f'<span class="legend-item"><span class="swatch" style="background:{tint};'
        f'border-color:{border}{";border-style:dashed" if status == "halted" else ""}"></span>'
        f"{_esc(label)}</span>"
        for status, (label, border, _, tint) in STATUS_STYLE.items()
    )
    return f'<div class="legend">{items}</div>'


NODE_X = {"h": 0, "r": 380, "s": 930}
NODE_W = {"h": 310, "r": 490, "s": 310}
REQ_H, REQ_PITCH, SLICE_H, SLICE_PITCH, GROUP_GAP, TOP = 24, 30, 36, 44, 14, 40


def _svg_node(
    kind: str, node_id: str, y: float, height: int, status: str, lines: list[str], tooltip: str
) -> str:
    _, border, text, tint = STATUS_STYLE.get(status, STATUS_STYLE["open"])
    x, w = NODE_X[kind], NODE_W[kind]
    dash = ' stroke-dasharray="5 3"' if status == "halted" else ""
    fill = "#FFFFFF" if status == "open" else tint
    out = [
        f'<g class="node" data-id="{_esc(node_id)}"><title>{_esc(tooltip)}</title>',
        f'<rect x="{x}" y="{y:.1f}" width="{w}" height="{height}" rx="4" fill="{fill}" '
        f'stroke="{border}" stroke-width="1.2"{dash}/>',
        f'<rect x="{x}" y="{y:.1f}" width="5" height="{height}" rx="2" fill="{border}"/>',
    ]
    line_h = height / len(lines)
    for i, line in enumerate(lines):
        size = 11.5 if i == 0 else 10
        label = _esc(_truncate(line, w - 22, size, i == 0))
        weight = "600" if i == 0 else "400"
        out.append(
            f'<text x="{x + 14}" y="{y + line_h * (i + 0.5) + 4:.1f}" font-size="{size}" '
            f'font-weight="{weight}" fill="{text}">{label}</text>'
        )
    out.append("</g>")
    return "".join(out)


def _trace_graph(snap: ProjectSnapshot) -> str:
    if not (snap.hlrs or snap.reqs or snap.tickets):
        return '<p class="muted">No requirements or Feature Slices exist yet.</p>'

    req_by_id = {r.req_id: r for r in snap.reqs}
    groups: list[tuple[str | None, list[str]]] = []
    placed: set[str] = set()
    for h in snap.hlrs:
        ids = [r.req_id for r in snap.reqs if r.parent_id == h.hlr_id]
        placed.update(ids)
        groups.append((h.hlr_id, ids))
    orphans = [r.req_id for r in snap.reqs if r.req_id not in placed]
    if orphans:
        groups.append((None, orphans))

    nodes: list[str] = []
    edges: list[str] = []
    req_center: dict[str, float] = {}
    hlr_center: dict[str, float] = {}
    y = float(TOP)
    for hlr_id, ids in groups:
        block = max(len(ids) * REQ_PITCH, 48)
        offset = (block - len(ids) * REQ_PITCH) / 2
        for i, rid in enumerate(ids):
            top = y + offset + i * REQ_PITCH
            req = req_by_id[rid]
            req_center[rid] = top + REQ_H / 2
            nodes.append(
                _svg_node(
                    "r",
                    f"r:{rid}",
                    top,
                    REQ_H,
                    req.status,
                    [f"{rid}  {req.title}"],
                    f"{rid}: {req.title} ({_status_label(req.status)})",
                )
            )
        if hlr_id is not None:
            hlr = next(h for h in snap.hlrs if h.hlr_id == hlr_id)
            hlr_center[hlr_id] = y + block / 2
            nodes.append(
                _svg_node(
                    "h",
                    f"h:{hlr_id}",
                    y + block / 2 - 22,
                    44,
                    hlr.status,
                    [hlr_id, hlr.title],
                    f"{hlr_id}: {hlr.title} ({_status_label(hlr.status)})",
                )
            )
            for rid in ids:
                edges.append(
                    _edge(
                        f"h:{hlr_id}",
                        NODE_X["h"] + NODE_W["h"],
                        hlr_center[hlr_id],
                        f"r:{rid}",
                        NODE_X["r"],
                        req_center[rid],
                    )
                )
        y += block + GROUP_GAP

    desired: list[tuple[float, TicketStatus]] = []
    for t in snap.tickets:
        linked = [req_center[r] for r in t.req_ids if r in req_center]
        desired.append((sum(linked) / len(linked) if linked else float(y), t))
    desired.sort(key=lambda p: (p[0], int(p[1].number) if p[1].number.isdigit() else 0))
    cursor = float(TOP)
    for want, t in desired:
        center = max(want, cursor + SLICE_H / 2)
        cursor = center + SLICE_PITCH - SLICE_H / 2
        pr = f" - PR #{t.pr_number}" if t.pr_number else ""
        nodes.append(
            _svg_node(
                "s",
                f"s:{t.number}",
                center - SLICE_H / 2,
                SLICE_H,
                t.status,
                [f"#{t.number}  {_ticket_title(t)}", f"{_status_label(t.status)}{pr}"],
                f"#{t.number}: {_ticket_title(t)} ({_status_label(t.status)})",
            )
        )
        for rid in t.req_ids:
            if rid in req_center:
                edges.append(
                    _edge(
                        f"r:{rid}",
                        NODE_X["r"] + NODE_W["r"],
                        req_center[rid],
                        f"s:{t.number}",
                        NODE_X["s"],
                        center,
                    )
                )

    width = NODE_X["s"] + NODE_W["s"] + 2
    height = int(max(y, cursor) + 8)
    heads = "".join(
        f'<text x="{NODE_X[k]}" y="18" class="colhead">{_esc(label)}</text>'
        for k, label in (
            ("h", "HIGH-LEVEL REQUIREMENTS"),
            ("r", "REQUIREMENTS"),
            ("s", "FEATURE SLICES"),
        )
    )
    return (
        _legend() + f'<svg id="trace-svg" viewBox="0 0 {width} {height}" role="img" '
        'aria-label="Traceability from high-level requirements to requirements to Feature Slices" '
        f">{heads}{''.join(edges)}{''.join(nodes)}</svg>"
        '<p class="hint">Hover a box to highlight everything connected to it. '
        "The table below lists the same links in full.</p>"
    )


def _edge(id_a: str, x1: float, y1: float, id_b: str, x2: float, y2: float) -> str:
    mid = (x1 + x2) / 2
    return (
        f'<path class="edge" data-a="{_esc(id_a)}" data-b="{_esc(id_b)}" '
        f'd="M{x1} {y1:.1f} C{mid:.1f} {y1:.1f} {mid:.1f} {y2:.1f} {x2} {y2:.1f}"/>'
    )


def _req_row(req: ReqStatus) -> str:
    linked = " ".join(req.tickets) or "no Feature Slice"
    return (
        f'<div class="req-row">{_badge(req.status)} <code>{_esc(req.req_id)}</code> '
        f'{_esc(req.title)} <span class="muted">{_esc(linked)}</span></div>'
    )


def _trace_table(snap: ProjectSnapshot) -> str:
    body = ""
    for h in snap.hlrs:
        children = [r for r in snap.reqs if r.parent_id == h.hlr_id]
        reqs = (
            "".join(_req_row(r) for r in children)
            or '<span class="muted">No derived requirements yet</span>'
        )
        body += (
            f"<tr><td><strong>{_esc(h.hlr_id)}</strong><br>"
            f'<span class="muted">{_esc(h.title)}</span></td><td>{_badge(h.status)}</td>'
            f"<td>{reqs}</td></tr>"
        )
    if not body:
        body = '<tr><td colspan="3" class="muted">No HLRs in specs/hlr.yaml yet.</td></tr>'
    headers = [
        ("High-level requirement", False),
        ("Status", False),
        ("Derived requirements and linked Feature Slices", False),
    ]
    return "<h3>Reference table</h3>" + _table(headers, body, "trace")


def _traceability(snap: ProjectSnapshot) -> str:
    return _section(
        "traceability",
        "3. Requirements traceability",
        "How each high-level requirement (HLR) breaks down into requirements (REQ) and which "
        "Feature Slice tickets implement them.",
        _trace_graph(snap) + _trace_table(snap),
    )


def _terms() -> str:
    items = "".join(f"<dt>{_esc(k)}</dt><dd>{_esc(v)}</dd>" for k, v in TERMS)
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
.swatch { width:16px; height:12px; border:1.5px solid; border-radius:2px; }
svg#trace-svg { width:100%; height:auto; background:var(--card); border:1px solid var(--line);
  border-radius:4px; font-family:inherit; }
svg .colhead { font-size:11px; letter-spacing:0.06em; fill:var(--muted); font-weight:600; }
svg .edge { fill:none; stroke:#9AA5B1; stroke-width:1.1; opacity:0.55; }
svg .node { cursor:default; }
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
    phase = _esc(snap.project_phase)
    return f'<span class="phase phase-{phase}" title="Project phase">Phase: {phase}</span>'


def _pilot_gate_callout(snap: ProjectSnapshot) -> str:
    if snap.project_phase != "pilot":
        return ""
    lines = snap.pilot_exit_lines or ["Not available without GitHub."]
    items = "".join(f"<li>{_esc(line)}</li>" for line in lines)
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
            _metrics_section(snap, ref_now),
            _terms(),
        ]
    )
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{_esc(snap.repo_name)}: Project Status</title>
<style>{CSS}</style>
</head>
<body>
<div class="wrap">
<header>
<h1>{_esc(snap.repo_name)}: Project Status{_phase_badge(snap)}</h1>
<div class="subtitle">{_esc(subtitle)}</div>
{_pilot_gate_callout(snap)}
<p class="about">{_esc(about)}</p>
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
