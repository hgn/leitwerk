"""The Milestones (delivery board) and Ticket flow tabs."""

from __future__ import annotations

from collections import Counter

from leitwerk import modelspec
from leitwerk.dashbase import esc, slug
from leitwerk.dashlanes import legend as lanes_legend
from leitwerk.dashlanes import ticket_svg
from leitwerk.dashlinks import icon
from leitwerk.dashmodel import (
    KINDS,
    STATE_LABEL,
    STATES,
    MilestoneGroup,
    TicketFlow,
    count_states,
    state_of,
    sum_flows,
)
from leitwerk.dashparts import (
    Ctx,
    chev,
    count_pills,
    heat,
    issue_icon,
    kind_pill,
    metrics_text,
    money,
    mx,
    pbar,
    role_color,
    short_time,
    state_badge,
    title_of,
    tokens,
)
from leitwerk.flowdata import PROJECT_STREAM
from leitwerk.metrics import format_cache_hit, latest_efforts, usage_by_role_model
from leitwerk.status import TicketStatus

UNFINISHED = ("current", "open")
_PR_TEXT = {"merged": "merged", "open": "open", "closed": "closed"}


def _ms_icon(ctx: Ctx, g: MilestoneGroup) -> str:
    if g.info:
        return icon(ctx.links.milestone(g.info.number), f"Milestone {g.title} on GitHub")
    if g.kind == "none":
        return icon(ctx.links.query("issues", "no:milestone"), "Issues without a milestone")
    return ""


def _tag(g: MilestoneGroup) -> str:
    cls = {"current": " cur", "finished": " fin"}.get(g.kind, "")
    return f'<span class="tag{cls}">{esc(g.tag)}</span>'


def _req_chips(ctx: Ctx, item: TicketStatus) -> str:
    chips = [
        f'<span class="chip">{esc(r)}{icon(ctx.links.file("specs/requirements.yaml", r), r)}</span>'
        for r in item.req_ids[:3]
    ]
    if len(item.req_ids) > 3:
        chips.append(f'<span class="chip">+{len(item.req_ids) - 3}</span>')
    return "".join(chips)


def _pr_chips(ctx: Ctx, item: TicketStatus) -> str:
    return "".join(
        f'<span class="lab pr">PR #{esc(p.number)} {_PR_TEXT.get(p.state, p.state)}'
        f"{icon(p.url or ctx.links.pull(p.number), f'PR #{p.number} on GitHub')}</span>"
        for p in item.prs
    )


def _card(ctx: Ctx, item: TicketStatus, state: str) -> str:
    flow = ctx.flows.get(item.number)
    chip_closed = (
        '<span class="chip closed">closed on GitHub</span>'
        if (state == "blocked" and item.closed)
        else ""
    )
    warn = "".join(
        f'<span class="lab warn">unknown {esc(lbl)}</span>' for lbl in item.unknown_status_labels
    )
    labels = "".join(
        f'<span class="lab">{esc(lbl)}</span>'
        for lbl in item.labels
        if lbl in {"status:blocked", "gate:halt", "gate:decision", "deferred"}
    )
    metrics = (
        f'<div class="card-mx">{mx(money(flow.cost), "cost")}'
        f"{mx(short_time(flow.seconds), 'active')}"
        f"{mx(tokens(flow.tokens), 'tokens')}{heat(flow)}</div>"
        if flow and flow.run_count
        else ""
    )
    return (
        f'<details class="card s-{state}" data-kind="{esc(item.kind)}"><summary>'
        f'<div class="card-top">{chev()}<span class="num">#{esc(item.number)}</span>'
        f"{issue_icon(ctx.links, item)}{kind_pill(item.kind)}{chip_closed}"
        f'<span class="grow"></span></div><div class="card-title">{esc(title_of(item))}</div>'
        f'</summary><div class="card-more"><div class="card-chips">{_req_chips(ctx, item)}'
        f"{_pr_chips(ctx, item)}{labels}{warn}</div>{metrics}</div></details>"
    )


def _board(ctx: Ctx, g: MilestoneGroup) -> str:
    cols = []
    for state in STATES:
        members = [i for i in g.items if state_of(i) == state]
        cards = "".join(_card(ctx, i, state) for i in members) or '<div class="empty">None</div>'
        cols.append(
            f'<div class="col"><h4 class="s-{state}"><span class="dot"></span>'
            f"{STATE_LABEL[state]}<em>{len(members)}</em></h4>{cards}</div>"
        )
    return f'<div class="board">{"".join(cols)}</div>'


def _unlinked_prs(ctx: Ctx, g: MilestoneGroup) -> str:
    known = {i.number for i in ctx.snap.tickets + ctx.snap.work_items + ctx.snap.internal_items}
    title = "" if g.kind == "none" else g.title
    loose = [
        p for p in ctx.snap.pull_requests if p.milestone == title and not (set(p.issues) & known)
    ]
    if not loose:
        return ""
    chips = "".join(
        f'<span class="lab pr">PR #{esc(p.number)} {esc(p.state)}: {esc(p.title)}'
        f"{icon(p.url, f'PR #{p.number} on GitHub')}</span>"
        for p in loose
    )
    return f'<div class="ms-sub">Unlinked pull requests</div><div class="card-chips">{chips}</div>'


def _group_head(ctx: Ctx, g: MilestoneGroup, middle: str, end: str) -> str:
    return (
        f'<summary>{chev()}<span class="msn">{esc(g.title)}</span>{_ms_icon(ctx, g)}'
        f"{_tag(g)}{middle}{end}</summary>"
    )


def milestones(ctx: Ctx) -> str:
    chips = "".join(
        f'<label><input type="checkbox" checked data-kind="{k}"> {k}</label>' for k in KINDS
    )
    total = sum(len(g.items) for g in ctx.groups)
    blocks = []
    for g in ctx.groups:
        counts = count_states(list(g.items))
        cost, seconds, count = sum_flows(g, ctx.flows)
        kinds = Counter(i.kind for i in g.items)
        sub = ", ".join(f"{n} {k}" for k, n in kinds.most_common()) or "no issues"
        hint = (
            '<div class="hint">All issues of this milestone are closed, but the milestone is '
            "still open on GitHub.</div>"
            if g.finished_on_open
            else ""
        )
        middle = (
            f'{pbar(counts)}<span class="msnum"><b>{counts["done"]}</b>/{len(g.items)}</span>'
            f'<span class="mspills">{count_pills(counts)}</span>'
        )
        end = f'<span class="msmx">{metrics_text(cost, seconds, count)}</span>'
        opened = " open" if g.kind in UNFINISHED else ""  # #milestones/<slug> opens any
        blocks.append(
            f'<details class="ms" id="ms-{slug(g.title)}"{opened}>'
            f'{_group_head(ctx, g, middle, end)}<div class="ms-body">'
            f'{hint}<div class="ms-sub">{len(g.items)} issues: {esc(sub)}. Cards show every issue '
            f"of the milestone.</div>{_board(ctx, g)}{_unlinked_prs(ctx, g)}</div></details>"
        )
    toolbar = (
        '<div class="toolbar"><span class="seg"><button data-act="cards-compact" class="on">'
        'Compact cards</button><button data-act="cards-full">Full cards</button></span>'
        '<span class="seg"><button data-act="ms-open">Expand all</button>'
        '<button data-act="ms-close">Collapse all</button></span>'
        f'<span class="chips">{chips}</span><span class="muted" id="kind-n">{total} of {total} '
        "cards shown</span></div>"
    )
    return toolbar + "".join(blocks) + ctx.footer(f"{total} of {total} issues on cards")


def _heat_legend() -> str:
    def cells(level: int) -> str:
        return "".join(f'<i class="on h{level}"></i>' if n < level else "<i></i>" for n in range(4))

    parts = [("under 10%", 1), ("10 to 35%", 2), ("35 to 70%", 3), ("over 70%", 4)]
    return (
        '<div class="legend">'
        + "".join(f'<span><span class="heat">{cells(lv)}</span> {t}</span>' for t, lv in parts)
        + '<span class="muted">Heat: share of the ticket with the most tokens (input + output '
        "tokens, cached reads excluded).</span></div>"
    )


def _handoff_strip(flow: TicketFlow) -> str:
    pills = []
    for role, count in flow.handoffs:
        text = f"{esc(role)} x{count}" if count > 1 else esc(role)
        pills.append(f'<span class="hp" style="--c:{role_color(role)}">{text}</span>')
    strip = '<span class="arrow">&rarr;</span>'.join(pills)
    models: dict[str, list[str]] = {}
    efforts = latest_efforts(flow.records)
    for run in flow.runs:
        names = models.setdefault(run.role, [])
        label = modelspec.legacy_label(
            run.adapter, run.model, efforts.get((run.adapter, run.model), "")
        )
        if label not in names:
            names.append(label)
    who = "".join(
        f'<span class="who"><i style="background:{role_color(role)}"></i>{esc(role)} '
        + " ".join(f"<code>{esc(m)}</code>" for m in names)
        + "</span>"
        for role, names in models.items()
    )
    rounds = f"{flow.rework} rework round{'s' if flow.rework != 1 else ''}"
    return (
        f'<div class="sub">Handoffs</div><div class="handoff">{strip}</div>'
        f'<div class="whos">{who}<span class="who muted">{rounds}</span></div>'
    )


def _usage_table(ctx: Ctx, flow: TicketFlow) -> str:
    rows = usage_by_role_model(list(flow.records), ctx.now.tzinfo)
    total = sum(r.total_tokens for r in rows) or 1
    body = "".join(
        f'<tr><td><span class="rdot" style="background:{role_color(r.role)}"></span>{esc(r.role)}'
        f'</td><td><code>{esc(r.spec)}</code></td><td class="num">{r.calls}</td>'
        f'<td class="num">{short_time(r.seconds)}</td><td class="num">{tokens(r.input_tokens)}</td>'
        f'<td class="num">{tokens(r.cached_input_tokens)}</td>'
        f'<td class="num">{tokens(r.output_tokens)}</td>'
        f'<td class="num">{money(r.cost_usd if r.cost_usd > 0 else None)}</td>'
        f'<td><div class="share"><i style="width:{r.total_tokens / total * 100:.0f}%;'
        f'background:{role_color(r.role)}"></i></div><small>{r.total_tokens / total * 100:.0f}%'
        "</small></td></tr>"
        for r in rows
    )
    head = (
        '<tr><th>Role</th><th>Model</th><th class="num">Calls</th><th class="num">Active</th>'
        '<th class="num">Input</th><th class="num">Cached</th><th class="num">Output</th>'
        '<th class="num">Cost</th><th>Share of ticket tokens</th></tr>'
    )
    hit = format_cache_hit(
        None
        if not rows
        else sum(r.cached_input_tokens for r in rows)
        / max(1, sum(r.input_tokens + r.cached_input_tokens for r in rows))
    )
    return (
        '<div class="sub">Usage of this ticket</div>'
        f'<table class="t"><thead>{head}</thead><tbody>{body}</tbody></table>'
        f'<div class="muted tiny">Driver: {esc(flow.driver_text)}. Cache hit {hit}.</div>'
    )


def _row_links(ctx: Ctx, item: TicketStatus) -> str:
    parts = [f"<span>Issue #{esc(item.number)}{issue_icon(ctx.links, item)}</span>"]
    for p in item.prs:
        parts.append(
            f"<span>PR #{esc(p.number)} {esc(p.state)}"
            f"{icon(p.url or ctx.links.pull(p.number), f'PR #{p.number} on GitHub')}</span>"
        )
        info = next((x for x in ctx.snap.pull_requests if x.number == p.number), None)
        if info and info.merge_sha:
            parts.append(
                f"<span>commit {esc(info.merge_sha[:7])}"
                f"{icon(ctx.links.commit(info.merge_sha), 'merge commit')}</span>"
            )
    return f'<div class="links">{"".join(parts)}</div>'


def _tk_row(ctx: Ctx, item: TicketStatus, flow: TicketFlow) -> str:
    drv = (
        f'<span class="drv" style="color:{role_color(flow.driver_role)}">{esc(flow.driver_role)}'
        "</span>"
        if flow.driver_role
        else ""
    )
    head = (
        f'<summary>{chev()}<span class="num">#{esc(item.number)}</span>'
        f"{issue_icon(ctx.links, item)}"
        f'<span class="tkt">{esc(title_of(item))}</span><span class="tkm">'
        f"{mx(money(flow.cost), 'cost')}{mx(short_time(flow.seconds), 'active')}"
        f"{mx(tokens(flow.tokens), 'tokens')}{mx(str(flow.run_count), 'runs')}"
        f'<span class="hcol">{heat(flow)}{drv}</span></span>{state_badge(item)}</summary>'
    )
    estimated = any(r.estimated for r in flow.runs)
    note = (
        '<p class="lane-note">Some bars sit at estimated times: those runs were recorded '
        "before step end times existed.</p>"
        if estimated
        else ""
    )
    lanes = ticket_svg(list(flow.runs), ctx.tz, ctx.snap.repo_url) if flow.runs else ""
    return (
        f'<details class="tk">{head}<div class="tkbody">{_handoff_strip(flow)}'
        f'<div class="sub">Lanes <span class="muted">(idle gaps cut)</span></div>{lanes}{note}'
        f"{_usage_table(ctx, flow)}{_row_links(ctx, item)}</div></details>"
    )


def _empty_row(ctx: Ctx, item: TicketStatus) -> str:
    return (
        f'<div class="tk empty-tk"><span class="chev-spacer"></span>'
        f'<span class="num">#{esc(item.number)}</span>'
        f'{issue_icon(ctx.links, item)}<span class="tkt">{esc(title_of(item))}</span>'
        f'<span class="norun">no runs recorded</span>{state_badge(item)}</div>'
    )


def _group_rows(ctx: Ctx, g: MilestoneGroup) -> tuple[str, int, int, int]:
    """Rows of one milestone: with runs (newest first), then slices without; the counts."""
    with_runs = [
        (i, ctx.flows[i.number])
        for i in g.items
        if i.number in ctx.flows and ctx.flows[i.number].run_count
    ]
    with_runs.sort(key=lambda p: (p[1].last is None, -(p[1].last.timestamp() if p[1].last else 0)))
    without = [i for i in g.items if i.kind == "slice" and i not in [w[0] for w in with_runs]]
    without.sort(key=lambda i: -int(i.number))
    rows = [_tk_row(ctx, i, f) for i, f in with_runs] + [_empty_row(ctx, i) for i in without]
    return "".join(rows), len(with_runs), len(without), len(g.items)


def ticket_flow(ctx: Ctx) -> str:
    blocks = []
    with_runs = without = 0
    known = {i.number for g in ctx.groups for i in g.items}
    for g in ctx.groups:
        rows, n_runs, n_empty, _ = _group_rows(ctx, g)
        with_runs += n_runs
        without += n_empty
        cost, seconds, count = sum_flows(g, ctx.flows)
        shown_rows = n_runs + n_empty
        if g.kind == "none":
            orphans = [s for s in ctx.flows if s != PROJECT_STREAM and s not in known]
            for stream in sorted(orphans, key=int if all(o.isdigit() for o in orphans) else str):
                rows += _orphan_row(ctx, stream)
                with_runs += 1
                shown_rows += 1
        middle = f'<span class="msnum">{n_runs} of {len(g.items)} issues with runs</span>'
        end = f'<span class="msmx big">{metrics_text(cost, seconds, count)}</span>'
        body = rows or '<div class="nodata">No ticket rows in this milestone.</div>'
        opened = " open" if g.kind in UNFINISHED else ""
        blocks.append(
            f'<details class="ms"{opened}>{_group_head(ctx, g, middle, end)}'
            f'<div class="ms-body">{body}</div></details>'
        )
        del shown_rows
    outside = ctx.flows.get(PROJECT_STREAM)
    if outside:
        blocks.append(_outside_block(ctx, outside))
    toolbar = (
        '<div class="toolbar"><span class="seg"><button data-act="ms-open">Expand all</button>'
        '<button data-act="ms-close">Collapse all</button></span>'
        '<span class="muted">Sort: newest activity. Heat bar: share of the ticket with the most '
        "tokens (input + output, cached reads excluded). The role name at the right of a row is "
        "the one that used most tokens.</span></div>"
    )
    others = sum(
        1 for g in ctx.groups for i in g.items if i.kind != "slice" and i.number not in ctx.flows
    )
    extra = f", {others} other issues without runs are on the Milestones tab" if others else ""
    shown = f"{with_runs} tickets with runs, {without} slices without runs{extra}"
    return toolbar + _heat_legend() + lanes_legend() + "".join(blocks) + ctx.footer(shown)


def _orphan_row(ctx: Ctx, stream: str) -> str:
    flow = ctx.flows[stream]
    title = next((r.issue_title for r in flow.records if r.issue_title), f"Issue #{stream}")
    item = TicketStatus(
        number=stream,
        title=title,
        state="OPEN",
        status="open",
        url="",
        milestone="",
    )
    return _tk_row(ctx, item, flow).replace(
        "</summary>", '<span class="norun">issue not found on GitHub</span></summary>', 1
    )


def _outside_block(ctx: Ctx, flow: TicketFlow) -> str:
    lanes = ticket_svg(list(flow.runs), ctx.tz, ctx.snap.repo_url)
    return (
        f'<details class="ms"><summary>{chev()}<span class="msn">Role runs outside any ticket'
        '</span><span class="tag">slicing, test authoring, audits</span>'
        f'<span class="msnum">{flow.run_count} runs</span><span class="msmx big">'
        f"{metrics_text(flow.cost or 0.0, flow.seconds, flow.tokens)}</span></summary>"
        f'<div class="ms-body"><div class="tkbody">{_handoff_strip(flow)}'
        f'<div class="sub">Lanes</div>{lanes}{_usage_table(ctx, flow)}</div></div></details>'
    )
