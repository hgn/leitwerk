"""The Overview and Project tabs."""

from __future__ import annotations

import re
from collections import Counter

from leitwerk.dashbars import bar_chart
from leitwerk.dashbase import esc, slug
from leitwerk.dashlinks import icon
from leitwerk.dashmodel import (
    STATES,
    all_items,
    count_states,
    state_key,
    state_of,
    sum_flows,
)
from leitwerk.dashparts import (
    Ctx,
    count_pills,
    heat,
    issue_icon,
    metrics_text,
    money,
    pbar,
    short_time,
    tile,
    title_of,
    tokens,
)
from leitwerk.flowdata import PROJECT_STREAM
from leitwerk.metrics import metric_local_time, summarize_runs
from leitwerk.status import JournalEntry

TERMS: tuple[tuple[str, str], ...] = (
    ("HLR", "High-level requirement written in specs/hlr.yaml."),
    ("REQ", "Requirement derived from exactly one HLR, with a stated verification."),
    ("Feature slice", "One ticket that delivers a small feature through all layers."),
    ("Blocked", "An issue with status:blocked or gate:halt. The label wins over a closed issue."),
    ("Heat", "Share of the most expensive ticket by tokens or cost, whichever is higher."),
    ("Cache hit", "Cached input divided by all input."),
    ("First pass", "Ticket runs approved at the first review."),
)


def _mode_note(phase: str) -> str:
    if phase == "concept":
        return (
            "Concept: design the product. Ticket, fly and task stop. "
            "Switch with <code>leitwerk phase develop</code>."
        )
    if phase == "develop":
        return (
            "Develop: normal user flow first, corner cases are deferred. Maintain needs the "
            "quality check: <code>leitwerk phase maintain</code>."
        )
    if phase == "maintain":
        return "Maintain: changes follow the regular flow, develop shortcuts no longer apply."
    return "No phase set in this checkout: run <code>leitwerk phase &lt;name&gt;</code>."


_PHASE_CLASS = {"concept": "phase concept", "develop": "phase", "maintain": "phase maint"}


def _phase_tile(phase: str) -> str:
    """Active phase in large type, the two others small below as a memory aid."""
    others = " / ".join(p for p in ("concept", "develop", "maintain") if p != phase)
    return (
        f'<div class="mf {_PHASE_CLASS.get(phase, "")}"><small>Phase</small>'
        f'<b>{esc(phase.upper())}</b><span class="ph-others">{esc(others)}</span></div>'
    )


def mode_banner(ctx: Ctx) -> str:
    s, ln = ctx.snap, ctx.links
    base = icon(ln.file(s.baseline_file), "baseline.lock.json") if s.baseline_file else ""
    profile_icon = icon(ln.file(".leitwerk/config/model-profiles.toml"), "model-profiles.toml")
    fields = [
        _phase_tile(s.project_phase),
        f'<div class="mf"><small>Baseline</small>'
        f"<b>{esc(s.baseline_name or 'not frozen')}{base}</b></div>",
        f'<div class="mf"><small>Model profile</small><b>{esc(s.model_profile or "none")}'
        f"{profile_icon}</b></div>",
        f'<div class="mf flight"><small>Flight level</small><b>{esc(s.flight_level)}</b></div>',
        '<div class="mf"><small>Auto-merge</small>'
        f'<b class="{"on" if s.auto_merge else ""}">{"on" if s.auto_merge else "off"}</b></div>',
        f'<div class="mf"><small>Max parallel</small><b>{s.flight_max_parallel}</b></div>',
        f'<div class="mf"><small>Runtime</small><b>{esc(s.runtime_backend)}</b></div>',
        f'<div class="mf"><small>Work mode</small><b>{esc(s.work_mode)}</b></div>',
    ]
    return (
        '<div class="mode"><div class="mode-in"><span class="mode-t">Current working mode</span>'
        + "".join(fields)
        + f'<span class="mode-n">{_mode_note(s.project_phase)}</span></div></div>'
    )


def _number_icon(ctx: Ctx, text: str) -> str:
    match = re.search(r"(PR|Issue) #(\d+)", text)
    if not match:
        return ""
    kind, number = match.groups()
    url = ctx.links.pull(number) if kind == "PR" else ctx.links.issue(number)
    return icon(url, f"{kind} #{number} on GitHub")


def _attention(ctx: Ctx) -> str:
    rows: list[str] = []
    for item in all_items(ctx.snap):
        state = state_of(item)
        ms = _milestone_label(ctx, item.milestone)
        if state == "blocked":
            labels = [lbl for lbl in item.labels if lbl in ("status:blocked", "gate:halt")]
            why = f"{', '.join(labels)}" + (", issue is closed" if item.closed else "")
            rows.append(_att("blocked", item, esc(why), ms, ctx))
        elif state == "review" and item.pr_number:
            pr = icon(item.pr_url or ctx.links.pull(item.pr_number), f"PR #{item.pr_number}")
            rows.append(
                _att("review", item, f"PR #{item.pr_number} open{pr}, waiting for review", ms, ctx)
            )
        elif "gate:decision" in item.labels and not item.closed:
            rows.append(_att("progress", item, "gate:decision, operator must choose", ms, ctx))
        for label in item.unknown_status_labels:
            rows.append(_att("progress", item, f"unknown label {esc(label)}", ms, ctx))
    for stream, flow in sorted(ctx.flows.items()):
        last = max(flow.records, key=lambda r: r.timestamp, default=None)
        if stream != PROJECT_STREAM and last is not None and last.outcome == "paused":
            rows.append(
                '<div class="att"><span class="dot s-progress"></span>'
                f'<span class="num">#{esc(stream)}</span>'
                f'<span class="ttl">paused run (quota, role {esc(last.paused_role)}), resume '
                'after reset</span><span class="why">from metrics</span></div>'
            )
    body = "".join(rows) or '<div class="nodata">Nothing needs attention.</div>'
    return f'<div class="card-p"><div class="eyebrow">Needs attention</div>{body}</div>'


def _milestone_label(ctx: Ctx, title: str) -> str:
    if not title:
        return ""
    info = next((m for m in ctx.snap.milestones if m.title == title), None)
    return f'<span class="mslabel">{esc(title)}</span>' + (
        icon(ctx.links.milestone(info.number), f"Milestone {title}") if info else ""
    )


def _att(state: str, item: object, why: str, ms: str, ctx: Ctx) -> str:
    from leitwerk.status import TicketStatus

    assert isinstance(item, TicketStatus)
    return (
        f'<div class="att"><span class="dot s-{state}"></span>'
        f'<span class="num">#{item.number}</span>'
        f'{issue_icon(ctx.links, item)}<span class="ttl">{esc(title_of(item))}</span>'
        f'<span class="why">{why}</span>{ms}</div>'
    )


def _milestone_strip(ctx: Ctx) -> str:
    rows = []
    for g in ctx.groups:
        if not g.items and g.kind == "none":
            continue
        counts = count_states(list(g.items))
        done = counts["done"]
        info = g.info
        if info:
            link = icon(ctx.links.milestone(info.number), f"Milestone {g.title} on GitHub")
        else:
            link = icon(ctx.links.query("issues", "no:milestone"), "Issues without milestone")
        cost, seconds, count = sum_flows(g, ctx.flows)
        tag_cls = {"current": "cur", "finished": "fin"}.get(g.kind, "")
        rows.append(
            f'<div class="msrow {"cur" if g.kind == "current" else ""}" role="link" tabindex="0" '
            f'data-go="milestones/{slug(g.title)}"><div class="msname">'
            f'<b>{esc(g.title)}</b>{link}<span class="tag {tag_cls}">{esc(g.tag)}</span></div>'
            f'{pbar(counts)}<div class="msnum"><b>{done}</b>/{len(g.items)}</div>'
            f'<div class="mspills">{count_pills(counts)}</div>'
            f'<div class="msmx">{metrics_text(cost, seconds, count)}</div></div>'
        )
    return f'<div class="card-p strip">{"".join(rows)}</div>'


def _day_tokens(ctx: Ctx) -> list[tuple[str, float, str]]:
    per_day: Counter[str] = Counter()
    for record in ctx.snap.metrics:
        moment = metric_local_time(record.timestamp, ctx.now.tzinfo)
        if moment:
            per_day[moment.date().isoformat()] += (
                record.input_tokens + record.cached_input_tokens + record.output_tokens
            )
    days = sorted(per_day)[-14:]
    return [(d, float(per_day[d]), tokens(per_day[d])) for d in days]


def _biggest(ctx: Ctx) -> str:
    items = {i.number: i for i in all_items(ctx.snap)}
    ranked = sorted(
        (f for s, f in ctx.flows.items() if s != PROJECT_STREAM and s in items),
        key=lambda f: (-f.share, f.stream),
    )[:4]
    rows = "".join(
        f'<div class="toprow"><span class="num">#{f.stream}</span>'
        f"{issue_icon(ctx.links, items[f.stream])}"
        f'<span class="ttl">{esc(title_of(items[f.stream]))}</span>{heat(f)}'
        f'<span class="tk-val"><b>{tokens(f.tokens)} tokens</b>'
        + (f'<small class="muted">{money(f.cost)}</small>' if f.cost else "")
        + "</span></div>"
        for f in ranked
    )
    return rows or '<div class="nodata">No ticket has recorded runs.</div>'


def _journal_rows(ctx: Ctx, entries: tuple[JournalEntry, ...], full: bool) -> str:
    link = icon(ctx.links.file(".leitwerk/orchestrator.jsonl"), "orchestrator.jsonl")
    rows = []
    for e in reversed(entries):
        moment = metric_local_time(e.timestamp, ctx.now.tzinfo)
        stamp = (
            moment.strftime("%Y-%m-%d %H:%M" if full else "%m-%d %H:%M") if moment else "undated"
        )
        if full:
            refs = ""
            if e.branch:
                refs += f"<code>{esc(e.branch)}</code>" + icon(ctx.links.branch(e.branch), e.branch)
            if e.revision:
                refs += f" <code>{esc(e.revision[:7])}</code>" + icon(
                    ctx.links.commit(e.revision), e.revision[:7]
                )
            rows.append(
                f'<div class="jr full"><span><time>{stamp}</time>{link}</span>'
                f"<span>{esc(e.goal)}</span><span>{refs}</span>"
                f'<span class="tag">{esc(e.flight_level)}</span></div>'
            )
        else:
            rows.append(
                f'<div class="jr"><span><time>{stamp}</time>{link}</span>'
                f"<span>{esc(e.goal)}</span></div>"
            )
    return "".join(rows) or '<div class="nodata">The journal has no entries.</div>'


def _discovery(ctx: Ctx) -> str:
    """The Discovery tiles; nothing for a project without a discovery directory."""
    d = ctx.snap.discovery
    if not d.present:
        return ""
    if d.proposals_read:
        routes = ", ".join(f"{r} {n}" for r, n in d.open_by_route) or "none open"
        affected = f"{len(d.parked_affected)} affected by model changes"
        proposals = [
            tile("Open proposals", str(sum(n for _r, n in d.open_by_route)), esc(routes)),
            tile("Parked proposals", str(d.parked), affected, "bad" if d.parked_affected else ""),
            tile("Retro proposals", str(d.retro), "changes recorded after the fact"),
        ]
    else:
        proposals = [tile("Proposals", "n/a", "GitHub was not read")]
    tiles = "".join(
        [
            *proposals,
            tile("Open hotspots", str(d.open_hotspots), "in discovery/events.yaml"),
            tile("[OPEN] markers", str(d.open_markers), "left in the vision"),
            tile("HLRs without origin", str(d.hlrs_without_source), "no source field"),
            tile("Expired research", str(d.expired_research), "in discovery/research"),
        ]
    )
    return f'<h2 class="sec">Discovery</h2><div class="tiles">{tiles}</div>'


def overview(ctx: Ctx) -> str:
    s = ctx.snap
    items = all_items(s)
    slices = list(s.tickets)
    slice_done = sum(1 for t in slices if state_of(t) == "done")
    blocked = [i for i in items if state_of(i) == "blocked"]
    current = next((g for g in ctx.groups if g.kind == "current"), None)
    left = sum(
        1 for t in slices if state_of(t) != "done" and current and t.milestone == current.title
    )
    totals = summarize_runs(list(s.metrics))
    ran = {step.role for r in s.metrics for step in r.steps}
    c = s.completeness
    next_icon = _number_icon(ctx, s.next_action)
    tiles = "".join(
        [
            tile(
                "Slices done",
                f"{slice_done}<small>/{len(slices)}</small>",
                f"{left} left in {esc(current.title)}" if current else "no open milestone",
                "good",
            ),
            tile(
                "Blocked",
                str(len(blocked)),
                "carry blocked or halt labels",
                "bad" if blocked else "",
            ),
            tile("Pull requests", str(c.prs), f"{c.prs_merged} merged, {c.prs_open} open"),
            tile(
                "Requirements covered",
                f"{sum(1 for r in s.reqs if r.status == 'done')}<small>/{len(s.reqs)}</small>",
                f"{len(s.hlrs)} HLRs",
            ),
            tile(
                "Quality pass",
                f"{s.quality_passed}<small>/{s.quality_built} REQs</small>",
                "built REQs with a valid quality pass",
            ),
            tile("Total cost", money(totals.cost_usd), "API-billed runs only"),
            tile("Active time", short_time(totals.seconds), f"{len(s.metrics)} records"),
            tile(
                "Tokens",
                tokens(totals.input_tokens + totals.cached_input_tokens + totals.output_tokens),
                "input, cached, output",
            ),
            tile(
                "First pass",
                f"{totals.first_pass_runs}<small>/{totals.gated_runs}</small>",
                "ticket runs approved at first review",
            ),
        ]
    )
    hlr_rows = []
    reqs_by_hlr: dict[str, list[str]] = {}
    for r in s.reqs:
        reqs_by_hlr.setdefault(r.parent_id, []).append(state_key(r.status))
    for h in s.hlrs:
        states = Counter(reqs_by_hlr.get(h.hlr_id, []))
        counts = {k: states[k] for k in STATES}
        total = sum(counts.values())
        hlr_rows.append(
            f'<div class="hlrow">'
            f'<span class="hid">{esc(h.hlr_id.removeprefix("HLR-").lstrip("0") or "0")}</span>'
            f'<span class="ttl">{esc(h.title)}</span>'
            f"{pbar(counts, ' thin')}<b>{counts['done']}/{total}</b></div>"
        )
    chart = bar_chart(_day_tokens(ctx), 144)
    offline = ""
    if not c.github:
        offline = (
            '<div class="err">GitHub was not read (offline mode). Issues, pull requests and '
            "milestones are missing from every tab.</div>"
        )
    shown = f"{len(items)} of {c.issues_open + c.issues_closed} issues counted"
    return (
        offline
        + '<div class="grid2"><div class="card-p next"><div class="eyebrow">Next action</div>'
        f'<h3>{esc(s.next_action)}{next_icon}</h3><code class="cmd">{esc(s.next_command)}</code>'
        f'<div class="muted">Progress {s.phase_index} of 5, {esc(s.phase_name)}. Flight level '
        f"{esc(s.flight_level)}, auto-merge {'on' if s.auto_merge else 'off'}, work mode "
        f'{esc(s.work_mode)}.</div></div><div class="card-p"><div class="eyebrow">Project</div>'
        f'<div class="kv"><span>Baseline</span><b>{esc(s.baseline_name or "not frozen")}</b>'
        f"<span>Phase</span><b>{esc(s.project_phase)}</b><span>Model profile</span>"
        f"<b>{esc(s.model_profile or 'none')}</b><span>Roles</span>"
        f"<b>{len(s.roles)} with cards, {len(ran)} ran</b></div></div></div>"
        f'<div class="tiles">{tiles}</div>{_discovery(ctx)}'
        f'<h2 class="sec">Milestones</h2>{_milestone_strip(ctx)}'
        f'<div class="grid3">{_attention(ctx)}'
        f'<div class="card-p"><div class="eyebrow">Tokens per day</div>{chart}'
        '<div class="muted tiny">Last 14 days with recorded runs.</div></div>'
        f'<div class="card-p"><div class="eyebrow">Biggest tickets</div>{_biggest(ctx)}'
        f'<div class="eyebrow gap">Operator journal</div>'
        f"{_journal_rows(ctx, s.journal[-3:], False)}"
        "</div></div>"
        f'<h2 class="sec">Requirement coverage by HLR</h2>'
        f'<div class="card-p hlgrid">{"".join(hlr_rows)}</div>' + ctx.footer(shown)
    )


def _completeness_table(ctx: Ctx) -> str:
    s, c, ln = ctx.snap, ctx.snap.completeness, ctx.links
    rows = []

    def row(source: str, url: str, query: str, fetched: str, shown: str, status: str) -> str:
        return (
            f"<tr><td>{esc(source)}{icon(url)}</td><td><code>{esc(query)}</code></td>"
            f'<td class="num">{esc(fetched)}</td><td class="num">{esc(shown)}</td>'
            f'<td><span class="ok2">{esc(status)}</span></td></tr>'
        )

    if c.github:
        rows.append(
            row(
                "Issues",
                ln.gh("issues"),
                "gh api issues?state=all, every page",
                str(c.issues_expected),
                str(c.issues),
                "complete",
            )
        )
        rows.append(
            row(
                "Pull requests",
                ln.gh("pulls"),
                "gh api pulls?state=all, every page",
                str(c.prs_expected),
                str(c.prs),
                "complete",
            )
        )
        rows.append(
            row(
                "Milestones",
                ln.gh("milestones?state=all"),
                "gh api milestones?state=all",
                str(c.milestones),
                f"{c.milestones} + 1 virtual",
                "complete",
            )
        )
    rows.append(
        row(
            "Metrics",
            ln.disk(c.metrics_base) if c.metrics_base else "",
            f"{len(c.metric_files)} files under {c.metrics_base or 'the metrics directory'}",
            str(c.metric_records + c.metric_duplicates),
            str(c.metric_records),
            f"complete, {c.metric_duplicates} duplicates, {c.metric_undated} undated",
        )
    )
    rows.append(
        row(
            "Journal",
            ln.file(".leitwerk/orchestrator.jsonl"),
            ".leitwerk/orchestrator.jsonl",
            str(c.journal_entries),
            str(c.journal_entries),
            "complete",
        )
    )
    rows.append(
        row(
            "Specs",
            ln.file("specs/hlr.yaml"),
            "hlr.yaml, requirements.yaml",
            f"{len(s.hlrs)} + {len(s.reqs)}",
            f"{len(s.hlrs)} + {len(s.reqs)}",
            "complete",
        )
    )
    head = (
        '<thead><tr><th>Source</th><th>Query</th><th class="num">Fetched</th>'
        '<th class="num">Shown</th><th>Status</th></tr></thead>'
    )
    return (
        f'<div class="card-p"><table class="t">{head}<tbody>{"".join(rows)}</tbody></table></div>'
    )


def project(ctx: Ctx) -> str:
    s, ln = ctx.snap, ctx.links
    configs = ", ".join(
        f"{esc(name)}{icon(ln.file(rel), name)}"
        for name, rel in (
            ("budgets.toml", ".leitwerk/config/budgets.toml"),
            ("roles.toml", ".leitwerk/config/roles.toml"),
            ("baseline.lock.json", "specs/baseline.lock.json"),
            ("ADRs", "specs/adr"),
        )
        if ln.file(rel)
    )
    gate_card = (
        '<div class="card-p"><div class="eyebrow">Quality check</div><ul class="plain">'
        f"<li>Quality pass: {s.quality_passed}/{s.quality_built} built REQs.</li>"
        "<li>Run <code>leitwerk phase maintain</code> to run the quality check.</li>"
        f"<li>Config: {configs}</li></ul></div>"
        if s.project_phase == "develop"
        else f'<div class="card-p"><div class="eyebrow">Configuration</div>{configs}</div>'
    )
    if s.shortcuts:
        rows = "".join(
            f"<tr><td><code>{esc(x.path)}:{x.line}</code></td><td>{esc(x.ceiling)}</td>"
            f"<td>{esc(x.upgrade) if x.has_trigger else '<b>no-trigger</b>'}</td></tr>"
            for x in s.shortcuts
        )
        ledger = (
            f'<table class="t"><thead><tr><th>Location</th><th>Ceiling</th><th>Upgrade when</th>'
            f"</tr></thead><tbody>{rows}</tbody></table>"
        )
    else:
        ledger = (
            '<div class="muted">0 deliberate shortcuts found. Markers are comments that start '
            "with <code>shortcut:</code>.</div>"
        )
    terms = "".join(
        f"<dt>{esc(k)}{icon(ln.file('specs/glossary.yaml'), 'glossary.yaml')}</dt><dd>{esc(v)}</dd>"
        for k, v in TERMS
    )
    return (
        f'<div class="grid2">{gate_card}'
        f'<div class="card-p"><div class="eyebrow">Shortcut ledger</div>'
        f"{ledger}</div></div>"
        f'<h2 class="sec">Operator journal</h2>'
        f'<div class="card-p">{_journal_rows(ctx, s.journal, True)}</div>'
        f'<h2 class="sec">Completeness details</h2>{_completeness_table(ctx)}'
        f'<h2 class="sec">Terms</h2><div class="card-p"><dl>{terms}</dl></div>'
        + ctx.footer(f"all {s.completeness.journal_entries} journal entries")
    )
