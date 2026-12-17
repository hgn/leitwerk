"""The Usage and Agents tabs."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta

from leitwerk import modelspec
from leitwerk.dashbars import bar_chart
from leitwerk.dashbase import esc
from leitwerk.dashflow import agent_flow, providers_in_use
from leitwerk.dashflow import legend as flow_legend
from leitwerk.dashlinks import icon
from leitwerk.dashparts import Ctx, money, role_color, short_time, tokens
from leitwerk.flowdata import Run, timed_runs
from leitwerk.metrics import (
    TicketRunMetric,
    agent_calls,
    format_cache_hit,
    latest_efforts,
    metric_local_time,
    summarize_runs,
    usage_by_role,
    usage_by_role_model,
)

METRICS: tuple[tuple[str, str], ...] = (
    ("tokens", "Tokens"),
    ("cost", "Cost"),
    ("time", "Active time"),
    ("runs", "Runs"),
)
SHOWN = {"days": 30, "weeks": 26, "months": 24}


def _value(metric: str, records: list[TicketRunMetric]) -> float:
    t = summarize_runs(records)
    return {
        "tokens": float(t.input_tokens + t.cached_input_tokens + t.output_tokens),
        "cost": t.cost_usd,
        "time": t.seconds,
        "runs": float(sum(agent_calls(r) for r in records)),
    }[metric]


def _text(metric: str, value: float) -> str:
    return {
        "tokens": tokens(int(value)),
        "cost": money(value) if value else "$0",
        "time": short_time(value),
        "runs": str(int(value)),
    }[metric]


def _grouped(ctx: Ctx, key: Callable[[object], str]) -> dict[str, list[TicketRunMetric]]:
    groups: dict[str, list[TicketRunMetric]] = {}
    for record in ctx.snap.metrics:
        moment = metric_local_time(record.timestamp, ctx.now.tzinfo)
        if moment:
            groups.setdefault(key(moment), []).append(record)
    return groups


def _period_cards(ctx: Ctx, metric: str, title: str) -> str:
    specs = (
        ("days", "Per day", lambda m: m.date().isoformat()),
        ("weeks", "Per week", lambda m: f"{m.isocalendar().year}-W{m.isocalendar().week:02d}"),
        ("months", "Per month", lambda m: f"{m.year}-{m.month:02d}"),
    )
    cards = []
    for name, label, key in specs:
        groups = _grouped(ctx, key)
        labels = sorted(groups)
        hidden = max(0, len(labels) - SHOWN[name])
        keep = labels[-SHOWN[name] :]
        items = [
            (k, _value(metric, groups[k]), _text(metric, _value(metric, groups[k]))) for k in keep
        ]
        peak = max(items, key=lambda i: i[1], default=None)
        peak_runs = sum(agent_calls(r) for r in groups[peak[0]]) if peak else 0
        note = (
            f"Peak {esc(peak[0])}: {esc(peak[2])} {esc(title.lower())} (accent), {peak_runs} runs."
            if peak and peak[1] > 0
            else "No activity."
        )
        if hidden:
            note += f" {hidden} earlier {name[:-1]}s are not drawn; the totals above include them."
        cards.append(
            f'<div class="card-p"><div class="eyebrow">{label}, {esc(title.lower())}</div>'
            f'{bar_chart(items)}<div class="muted tiny">{note}</div></div>'
        )
    return "".join(cards)


def _role_cards(ctx: Ctx) -> str:
    totals = usage_by_role(list(ctx.snap.metrics), ctx.now.tzinfo)
    rows = usage_by_role_model(list(ctx.snap.metrics), ctx.now.tzinfo)
    cards = []
    for role, total in sorted(totals.items(), key=lambda kv: -kv[1].total_tokens):
        mine = sorted((r for r in rows if r.role == role), key=lambda r: -r.total_tokens)
        denom = sum(r.total_tokens for r in mine) or 1
        stack = "".join(
            f'<i style="width:{r.total_tokens / denom * 100:.1f}%;background:{role_color(role)};'
            f'opacity:{max(0.12, 1 - n * 0.22):.2f}" title="{esc(r.spec)}"></i>'
            for n, r in enumerate(mine)
        )
        lines = "".join(
            f'<div class="mline"><code>{esc(r.spec)}</code><span class="grow"></span>'
            f"<span>{r.calls} calls</span><span>{short_time(r.seconds)}</span>"
            f"<b>{tokens(r.total_tokens)}</b><span>{r.total_tokens / denom * 100:.0f}%</span></div>"
            for r in mine
        )
        cards.append(
            f'<div class="card-p rmc"><div class="rc-h"><span class="rdot big" '
            f'style="background:{role_color(role)}"></span><b>{esc(role)}</b><span class="grow">'
            f'</span><span class="muted tiny">{tokens(total.total_tokens)} tokens &middot; '
            f"{short_time(total.seconds)} "
            f"&middot; {money(total.cost_usd if total.cost_usd else None)}"
            f'</span></div><div class="stack">{stack}</div>{lines}</div>'
        )
    return f'<div class="rmgrid">{"".join(cards)}</div>'


def _role_table(ctx: Ctx) -> str:
    rows = usage_by_role_model(list(ctx.snap.metrics), ctx.now.tzinfo)
    body = "".join(
        f'<tr><td><span class="rdot" style="background:{role_color(r.role)}"></span>{esc(r.role)}'
        f"</td><td><code>{esc(r.spec)}</code></td>"
        f'<td class="num">{r.calls}</td><td class="num">{short_time(r.seconds)}</td>'
        f'<td class="num">{tokens(r.input_tokens)}</td>'
        f'<td class="num">{tokens(r.cached_input_tokens)}</td>'
        f'<td class="num">{format_cache_hit(r.cache_hit_rate)}</td>'
        f'<td class="num">{tokens(r.output_tokens)}</td>'
        f'<td class="num">{money(r.cost_usd if r.cost_usd > 0 else None)}</td>'
        f"<td>{r.first_used.date().isoformat() if r.first_used else 'undated'}</td></tr>"
        for r in sorted(rows, key=lambda r: -r.total_tokens)
    )
    head = (
        "<tr><th>Role</th><th>Model</th>"
        + "".join(
            f'<th class="num">{h}</th>'
            for h in ("Calls", "Active", "Input", "Cached", "Cache hit", "Output", "Cost")
        )
        + "<th>First used</th></tr>"
    )
    return (
        '<h3 class="sub2">All roles and models</h3><div class="tablewrap">'
        f'<table class="t sticky"><thead>{head}</thead><tbody>{body}</tbody></table></div>'
    )


def usage(ctx: Ctx) -> str:
    records = list(ctx.snap.metrics)
    t = summarize_runs(records)
    c = ctx.snap.completeness
    hit = format_cache_hit(t.cache_hit_rate)
    total_tokens = t.input_tokens + t.cached_input_tokens + t.output_tokens
    tiles = "".join(
        [
            f'<div class="tile"><div class="tl">Runs</div><div class="tv">{t.calls}</div>'
            f'<div class="ts">{len(records)} records</div></div>',
            f'<div class="tile"><div class="tl">Active time</div><div class="tv">'
            f'{short_time(t.seconds)}</div><div class="ts">sum of step durations</div></div>',
            f'<div class="tile"><div class="tl">Tokens</div><div class="tv">{tokens(total_tokens)}'
            f'</div><div class="ts">{tokens(t.input_tokens + t.cached_input_tokens)} input, '
            f"{tokens(t.output_tokens)} output</div></div>",
            f'<div class="tile"><div class="tl">Cost</div><div class="tv">{money(t.cost_usd)}'
            '</div><div class="ts">only harnesses that report cost</div></div>',
            f'<div class="tile"><div class="tl">Cache hit</div><div class="tv">{hit}</div>'
            '<div class="ts">cached share of all input</div></div>',
        ]
    )
    where = icon(ctx.links.disk(c.metrics_base) if c.metrics_base else "", "metrics directory")
    missing_usage = sum(not step.usage_available for record in records for step in record.steps)
    usage_note = (
        f" Token and cost data are unavailable for {missing_usage} calls." if missing_usage else ""
    )
    note = (
        '<div class="note">Cost is only tracked for harnesses that report it. Runs of other '
        f"harnesses show n/a, so the total understates real spend. Source: {len(c.metric_files)} "
        f"metric files{where}, merged from the main directory and its worktrees.{usage_note}</div>"
    )
    switch = "".join(
        f'<button data-act="metric" data-v="{k}"{" class=on" if k == "tokens" else ""}>{v}</button>'
        for k, v in METRICS
    )
    sets = "".join(
        f'<div class="mset{" on" if k == "tokens" else ""}" data-metric="{k}">'
        f"{_period_cards(ctx, k, v)}</div>"
        for k, v in METRICS
    )
    undated = (
        f'<div class="muted tiny pad">{c.metric_undated} records have no readable timestamp. '
        "They are in every total but on no date chart.</div>"
        if c.metric_undated
        else ""
    )
    return (
        f'<div class="tiles t5">{tiles}</div>{note}<h2 class="sec">By period</h2>'
        f'<div class="metric-switch seg">{switch}</div><div class="grid3">{sets}</div>{undated}'
        f'<h2 class="sec">By role and model</h2>{_role_cards(ctx)}{_role_table(ctx)}'
        '<div class="muted tiny pad">Usage by task is in the expanded rows of the Ticket flow '
        "tab.</div>" + ctx.footer(f"{len(records)} of {len(records)} records")
    )


def _in_range(ctx: Ctx, days: int | None) -> list[TicketRunMetric]:
    if days is None:
        return list(ctx.snap.metrics)
    first = ctx.now - timedelta(days=days)
    return [
        r
        for r in ctx.snap.metrics
        if (m := metric_local_time(r.timestamp, ctx.now.tzinfo)) is not None and m >= first
    ]


def _kpi(label: str, value: str, share: float, color: str, cls: str = "") -> str:
    return (
        f'<div class="kpi {cls}"><b>{value}</b><span class="l">{label}</span>'
        f'<span class="rb"><i style="width:{share * 100:.0f}%;background:{color}"></i></span></div>'
    )


@dataclass(frozen=True)
class _Load:
    runs: list[Run]
    seconds: float
    tokens: int
    cost: float
    halts: int


def _role_loads(
    names: list[str], records: list[TicketRunMetric], runs: list[Run]
) -> dict[str, _Load]:
    halts = Counter(r.steps[-1].role for r in records if r.outcome in {"halt", "error"} and r.steps)
    loads = {}
    for name in names:
        mine = [r for r in runs if r.role == name]
        loads[name] = _Load(
            mine,
            sum(r.seconds for r in mine),
            sum(r.input_tokens + r.output_tokens for r in mine),
            sum(s.cost_usd for rec in records for s in rec.steps if s.role == name),
            halts[name],
        )
    return loads


def _role_card(
    ctx: Ctx,
    name: str,
    load: _Load,
    peak: tuple[int, float, int, float],
    records: list[TicketRunMetric],
) -> str:
    color = role_color(name)
    efforts = latest_efforts(records)
    models = Counter(
        modelspec.legacy_label(r.adapter, r.model, efforts.get((r.adapter, r.model), ""))
        for r in load.runs
    )
    last = max((r.end for r in load.runs), default=None)
    configured = next((r for r in ctx.snap.roles if r.name == name), None)
    cfg = configured.spec if configured and configured.adapter else "none"
    role_link = icon(ctx.links.file(f".agents/roles/{name}.md"), f"{name}.md")
    last_text = (
        f"last run {last.astimezone(ctx.now.tzinfo).strftime('%m-%d %H:%M')}"
        if last
        else "never ran"
    )
    chips = "".join(f"<code>{esc(m)} x{n}</code>" for m, n in models.most_common())
    kpis = (
        _kpi("runs", str(len(load.runs)), len(load.runs) / peak[0], color)
        + _kpi("active", short_time(load.seconds), load.seconds / peak[1], color)
        + _kpi("tokens", tokens(load.tokens), load.tokens / peak[2], color)
        + _kpi("cost", money(load.cost or None), load.cost / peak[3], color)
        + (
            f'<div class="kpi halt {"bad" if load.halts >= 3 else "warn" if load.halts else ""}">'
            f'<b>{load.halts}</b><span class="l">halts</span></div>'
        )
    )
    return (
        f'<div class="card-p rc{" hot" if load.halts else ""}"><div class="rc-h">'
        f'<span class="rdot big" style="background:{color}"></span><b>{esc(name)}</b>'
        f'{role_link}<span class="muted tiny grow right">{last_text}</span></div>'
        f'<div class="kpis">{kpis}</div>'
        f'<div class="muted tiny">configured: <code>{esc(cfg)}</code></div>'
        f'<div class="rc-m">{chips}</div></div>'
    )


def _role_cards_agents(ctx: Ctx, records: list[TicketRunMetric]) -> str:
    runs = timed_runs(records)
    names = [r.name for r in ctx.snap.roles]
    names += sorted({r.role for r in runs} - set(names))
    loads = _role_loads(names, records, runs)
    ranked = sorted(names, key=lambda n: (-loads[n].tokens, -len(loads[n].runs), n))
    active = [n for n in ranked if loads[n].runs or loads[n].halts]
    idle = [n for n in ranked if n not in active]
    peak = (
        max((len(v.runs) for v in loads.values()), default=0) or 1,
        max((v.seconds for v in loads.values()), default=0.0) or 1.0,
        max((v.tokens for v in loads.values()), default=0) or 1,
        max((v.cost for v in loads.values()), default=0.0) or 1.0,
    )
    cards = "".join(_role_card(ctx, n, loads[n], peak, records) for n in active)
    info = {r.name: r for r in ctx.snap.roles}
    idle_cards = "".join(
        f'<div class="card-p rc idle"><span class="rdot" style="background:{role_color(n)}">'
        f'</span><b>{esc(n)}</b><span class="muted tiny grow right">never ran, '
        f"<code>{esc(info[n].spec or 'none') if n in info else 'none'}</code></span></div>"
        for n in idle
    )
    return f'<div class="rcgrid">{cards}</div>' + (
        f'<div class="idle-row">{idle_cards}</div>' if idle_cards else ""
    )


def agents(ctx: Ctx) -> str:
    c = ctx.snap.completeness
    ranges = (("all", "All time", None), ("30", "30 days", 30), ("7", "7 days", 7))
    buttons = "".join(
        f'<button data-act="range" data-v="{k}"{" class=on" if k == "all" else ""}>{label}</button>'
        for k, label, _ in ranges
    )
    newest = metric_local_time(c.metric_newest, ctx.now.tzinfo)
    fresh = (
        f"{len(ctx.snap.metrics)} records from {len(c.metric_files)} metric files, newest "
        f"{newest.strftime('%Y-%m-%d %H:%M') if newest else 'none'}. Each tile shows its own "
        "last run."
    )
    panes = []
    for key, label, days in ranges:
        records = _in_range(ctx, days)
        runs = timed_runs(records)
        panes.append(
            f'<div class="rng{" on" if key == "all" else ""}" data-range="{key}">'
            f'<div class="muted tiny pad">{esc(label)}: '
            f"{len(records)} records, {len(runs)} role runs."
            "</div>"
            + flow_legend(providers_in_use(ctx.snap.roles, runs))
            + agent_flow(ctx.snap.roles, records, runs, ctx.tz, ctx.snap.discovery)
            + '<h2 class="sec">Role cards</h2>'
            + _role_cards_agents(ctx, records)
            + "</div>"
        )
    return (
        f'<div class="toolbar"><span class="seg">{buttons}</span>'
        f'<span class="fresh-line"><span class="dot s-done"></span> {esc(fresh)}</span></div>'
        + "".join(panes)
        + '<div class="muted tiny pad">Arrow width and number: how often one role ran right after '
        "another within a ticket. Role colour is the same on every tab.</div>"
        + ctx.footer(f"all time, {len(ctx.snap.metrics)} records")
    )
