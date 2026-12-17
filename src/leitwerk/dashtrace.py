"""Traceability tab: one collapsible SVG block per HLR, HLR to REQ to work items.

Every block is its own SVG, so a project with hundreds of requirements never builds one giant
graph. Hover paths, filters and the hover card are driven by data attributes and a little script.
"""

from __future__ import annotations

import json
import re
from collections import Counter

from leitwerk.dashbase import esc, truncate
from leitwerk.dashlinks import svg_icon
from leitwerk.dashmodel import STATES, all_items, state_key, state_of
from leitwerk.dashparts import Ctx, chev, kind_pill, pbar, title_of
from leitwerk.status import HlrStatus, ProjectSnapshot, ReqStatus, TicketStatus

HLR_X, HLR_W = 0, 250
REQ_X, REQ_W = 400, 370
WI_X, WI_W = 880, 360
REQ_TOP, REQ_H, REQ_PITCH = 34, 24, 30
WI_H, WI_PITCH = 36, 42
WI_INDENT = 26
PR_CHAR_W = 6.2  # generous: the icon must never touch the text
WIDTH = 1240
KIND_PILL = {
    "slice": "SLICE",
    "defect": "DEFECT",
    "task": "TASK",
    "clarification": "OTHER",
    "other": "OTHER",
    "internal": "OTHER",
}
_TAG_RE = re.compile(r"^(?:\[[^\]]+\]\s*)+")


def link_work_items(
    snap: ProjectSnapshot,
) -> tuple[list[TicketStatus], dict[str, list[TicketStatus]], list[TicketStatus]]:
    """Split work into main entries (slices and REQ-linked items), follow-ups per slice, rest."""
    known = {r.req_id for r in snap.reqs}
    slices = {t.number for t in snap.tickets}
    children: dict[str, list[TicketStatus]] = {}
    main = list(snap.tickets)
    other: list[TicketStatus] = []
    for item in snap.work_items:
        if item.parent in slices:
            children.setdefault(item.parent, []).append(item)
        elif any(r in known for r in item.req_ids):
            main.append(item)
        else:
            other.append(item)
    return main, children, other


def _plain_title(item: TicketStatus) -> str:
    return _TAG_RE.sub("", title_of(item))


def _quality_mark(req: ReqStatus, y: float) -> str:
    """Check mark (quality pass) or open circle at the right end of a built REQ."""
    if not req.quality:
        return ""
    mark, label = ("\u2713", "quality pass") if req.quality == "pass" else ("\u25cb", "no pass yet")
    return (
        f'<text x="{REQ_X + REQ_W - 14}" y="{y + 16:.1f}" class="nt sm"><title>{label}</title>'
        f"{mark}</text>"
    )


def _effective_reqs(snap: ProjectSnapshot, item: TicketStatus) -> tuple[str, ...]:
    """A follow-up without requirement ids inherits those of its slice."""
    if item.req_ids or not item.parent:
        return item.req_ids
    parent = next((t for t in snap.tickets if t.number == item.parent), None)
    return parent.req_ids if parent else ()


def _curve(x1: float, y1: float, x2: float, y2: float) -> str:
    mid = (x1 + x2) / 2
    return f"M{x1:.0f} {y1:.1f} C{mid:.0f} {y1:.1f} {mid:.0f} {y2:.1f} {x2:.0f} {y2:.1f}"


def _edge(a: str, b: str, d: str) -> str:
    return f'<path class="eg" data-a="{esc(a)}" data-b="{esc(b)}" d="{d}"/>'


def _info(
    node_id: str, title: str, state: str, ms: str, kind: str, links: list[tuple[str, str]], prs: str
) -> str:
    return esc(
        json.dumps(
            {
                "id": node_id,
                "title": title,
                "state": state,
                "ms": ms,
                "kind": kind,
                "prs": prs,
                "links": [list(x) for x in links if x[1]],
            }
        )
    )


def _group(
    node_id: str,
    state: str,
    text: str,
    ms_key: str,
    info: str,
    body: str,
    extra: str = "",
) -> str:
    return (
        f'<g class="nd s-{state}{extra}" data-id="{esc(node_id)}" data-info="{info}" '
        f'data-q="{esc(text.lower())}" data-state="{state}" data-ms="{esc(ms_key)}">{body}</g>'
    )


def _block_svg(
    ctx: Ctx,
    hlr: HlrStatus | None,
    reqs: list[ReqStatus],
    items: list[TicketStatus],
    kids: dict[str, list[TicketStatus]] | None = None,
) -> tuple[str, int, int]:
    """The SVG of one HLR; also the REQ to work item link count and REQs without a work item.

    `kids` are follow-ups per parent slice number. They sit indented below their slice with a
    connector and get no requirement edges of their own.
    """
    kids = kids or {}
    snap, ln = ctx.snap, ctx.links
    item_reqs = {
        i.number: [r for r in _effective_reqs(snap, i) if any(r == q.req_id for q in reqs)]
        for i in items
    }
    req_y = {r.req_id: REQ_TOP + n * REQ_PITCH + REQ_H / 2 for n, r in enumerate(reqs)}
    want = []
    for item in items:
        linked = [req_y[r] for r in item_reqs.get(item.number, [])]
        want.append((sum(linked) / len(linked) if linked else float(REQ_TOP), item))
    want.sort(key=lambda p: (p[0], int(p[1].number)))
    wi_y: dict[str, float] = {}
    cursor = float(REQ_TOP)
    for center, item in want:
        top = max(center - WI_H / 2, cursor)
        wi_y[item.number] = top
        cursor = top + WI_PITCH
        for kid in kids.get(item.number, []):
            wi_y[kid.number] = cursor
            cursor += WI_PITCH
    req_end = REQ_TOP + len(reqs) * REQ_PITCH
    height = int(max(req_end, cursor, 100) + 10)
    hlr_center: float = (REQ_TOP + req_end - (REQ_PITCH - REQ_H)) / 2 if reqs else 60.0
    ms_of: dict[str, set[str]] = {r.req_id: set() for r in reqs}
    for item in items:
        for rid in item_reqs.get(item.number, []):
            ms_of[rid].add(item.milestone or "No milestone")

    edges: list[str] = []
    nodes: list[str] = []
    hid = hlr.hlr_id if hlr else ""
    links = 0
    without = 0
    if hlr is not None:
        for r in reqs:
            edges.append(
                _edge(hid, r.req_id, _curve(HLR_X + HLR_W, hlr_center, REQ_X, req_y[r.req_id]))
            )
        h_state = state_key(hlr.status)
        url = ln.file("specs/hlr.yaml", hid)
        title = hlr.title
        nodes.append(
            _group(
                hid,
                h_state,
                f"{hid} {title}",
                "all",
                _info(
                    hid,
                    title,
                    h_state,
                    "",
                    "HLR",
                    [
                        (f"{hid} in hlr.yaml", url),
                        ("specs/requirements.yaml", ln.file("specs/requirements.yaml")),
                    ],
                    "",
                ),
                f'<rect class="bx" x="{HLR_X}" y="{hlr_center - 35:.0f}"'
                f' width="{HLR_W}" height="70" rx="9"/>'
                f'<rect class="sbar" x="{HLR_X}" y="{hlr_center - 31:.0f}" width="5" height="62"/>'
                f'<text x="12" y="{hlr_center - 13:.0f}" class="nid">{esc(hid)}</text>'
                f"{svg_icon(url, 12 + 8 * 8.2 + 4, hlr_center - 25, hid)}"
                f'<text x="12" y="{hlr_center + 6:.0f}" class="nt">'
                f"{esc(truncate(title, 226, 12.5, False))}</text>"
                f'<text x="12" y="{hlr_center + 22:.0f}" class="nt2">{len(reqs)} requirements, '
                f"{len(items) + sum(len(v) for v in kids.values())} work items</text>",
                " c-hlr",
            )
        )
    for r in reqs:
        y = req_y[r.req_id] - REQ_H / 2
        r_state = state_key(r.status)
        url = ln.file("specs/requirements.yaml", r.req_id)
        mine = [i for i in items if r.req_id in item_reqs[i.number]]
        for i in mine:
            edges.append(
                _edge(
                    r.req_id,
                    f"WI-{i.number}",
                    _curve(REQ_X + REQ_W, req_y[r.req_id], WI_X, wi_y[i.number] + WI_H / 2),
                )
            )
            links += 1
        if not mine:
            without += 1
        ms = sorted(ms_of[r.req_id])
        link_list = [(f"{r.req_id} in requirements.yaml", url)]
        if hlr:
            link_list.append((f"parent {hid}", ln.file("specs/hlr.yaml", hid)))
        link_list += [(f"#{i.number}", i.url or ln.issue(i.number)) for i in mine]
        q = f"{r.req_id} {r.title} {hid} {hlr.title if hlr else ''}"
        nodes.append(
            _group(
                r.req_id,
                r_state,
                q,
                "|".join(ms),
                _info(r.req_id, r.title, r_state, ", ".join(ms), "REQ", link_list, ""),
                f'<rect class="bx" x="{REQ_X}" y="{y:.1f}" width="{REQ_W}" height="{REQ_H}" rx="6"'
                f"{'' if mine else ' stroke-dasharray="5 3"'}/>"
                f'<rect class="sbar" x="{REQ_X}" y="{y + 3:.1f}" width="4" height="{REQ_H - 6}"/>'
                f'<text x="{REQ_X + 9}" y="{y + 16:.1f}" class="nid sm">{esc(r.req_id)}</text>'
                f"{svg_icon(url, REQ_X + 66, y + 5, r.req_id)}"
                f'<text x="{REQ_X + 86}" y="{y + 16:.1f}" class="nt sm">'
                f"{esc(truncate(r.title, REQ_W - 96 - (16 if r.quality else 0), 11.5, False))}"
                f"</text>{_quality_mark(r, y)}",
                " c-req" if mine else " c-req nowork",
            )
        )
    ordered: list[tuple[TicketStatus, str]] = []
    for _, item in want:
        ordered.append((item, ""))
        ordered += [(kid, item.number) for kid in kids.get(item.number, [])]
    for item, parent in ordered:
        y = wi_y[item.number]
        wx = WI_X + (WI_INDENT if parent else 0)
        ww = WI_W - (WI_INDENT if parent else 0)
        if parent:
            edges.append(
                _edge(
                    f"WI-{parent}",
                    f"WI-{item.number}",
                    f"M{WI_X + 12} {wi_y[parent] + WI_H:.1f} V{y + WI_H / 2:.1f} H{wx}",
                )
            )
        state = state_of(item)
        url = item.url or ln.issue(item.number)
        pill = KIND_PILL.get(item.kind, "OTHER")
        prs = item.prs[:3]
        pr_line = ""
        px = float(wx + 9)
        for p in prs:
            text = f"PR #{p.number} {p.state}"
            pr_icon = svg_icon(
                p.url or ln.pull(p.number),
                px + len(text) * PR_CHAR_W + 6,
                y + 21,
                f"PR #{p.number}",
            )
            pr_line += (
                f'<text x="{px:.1f}" y="{y + 30:.1f}" class="nt2">{esc(text)}</text>{pr_icon}'
            )
            px += len(text) * PR_CHAR_W + 30
        if len(item.prs) > 3:
            pr_line += (
                f'<text x="{px:.1f}" y="{y + 30:.1f}" class="nt2">+{len(item.prs) - 3}</text>'
            )
        ms_name = item.milestone or "No milestone"
        info_links: list[tuple[str, str]] = [(f"Issue #{item.number}", url)]
        info_links += [
            (f"PR #{p.number} ({p.state})", p.url or ln.pull(p.number)) for p in item.prs
        ]
        info_links += [
            (r, ln.file("specs/requirements.yaml", r)) for r in item_reqs.get(item.number, [])
        ]
        title = f"#{item.number} {_plain_title(item)}"
        nodes.append(
            _group(
                f"WI-{item.number}",
                state,
                f"{item.number} {_plain_title(item)} {' '.join(item_reqs.get(item.number, []))}",
                ms_name,
                _info(
                    f"WI-{item.number}",
                    title,
                    state,
                    ms_name,
                    pill,
                    info_links,
                    ", ".join(f"#{p.number} {p.state}" for p in item.prs),
                ),
                f'<rect class="bx" x="{wx}" y="{y:.1f}" width="{ww}" height="{WI_H}" rx="7"/>'
                f'<rect class="sbar" x="{wx}" y="{y + 3:.1f}" width="4" height="{WI_H - 6}"/>'
                f'<text x="{wx + 9}" y="{y + 15:.1f}" class="nid sm">#{esc(item.number)}</text>'
                f"{svg_icon(url, wx + 45, y + 4, f'Issue #{item.number}')}"
                f'<rect class="kp k-{esc(item.kind)}"'
                f' x="{wx + 64}" y="{y + 4.5:.1f}" width="42" height="15" rx="4"/>'
                f'<text x="{wx + 69}" y="{y + 15.5:.1f}" class="kpt">{pill}</text>'
                f'<text x="{wx + 112}" y="{y + 15:.1f}" class="nt sm">'
                f"{esc(truncate(_plain_title(item), ww - 120, 11.5, False))}</text>{pr_line}",
                f" c-wi wk-{esc(item.kind)}",
            )
        )
    heads = (
        f'<text x="0" y="16" class="colhead">HIGH-LEVEL REQUIREMENT</text>'
        f'<text x="{REQ_X}" y="16" class="colhead">REQUIREMENTS</text>'
        f'<text x="{WI_X}" y="16" class="colhead">WORK ITEMS: SLICES, FOLLOW-UPS, OTHER</text>'
    )
    svg = (
        f'<svg class="tg" viewBox="0 0 {WIDTH} {height}" data-hlr="{esc(hid)}">'
        f"{heads}{''.join(edges)}{''.join(nodes)}</svg>"
    )
    return svg, links, without


def _summary(
    ctx: Ctx,
    hlr: HlrStatus | None,
    reqs: list[ReqStatus],
    items: list[TicketStatus],
    links: int,
    label: str,
) -> str:
    req_counts = Counter(state_key(r.status) for r in reqs)
    wi_counts = Counter(state_of(i) for i in items)
    kinds = Counter(i.kind for i in items)
    state = state_key(hlr.status) if hlr else "open"
    hid = hlr.hlr_id if hlr else label
    url = ctx.links.file("specs/hlr.yaml", hid) if hlr else ""
    from leitwerk.dashlinks import icon

    stroke = 1.2 + min(5.5, links**0.5)
    bundle = (
        f'<svg class="bundle" viewBox="0 0 120 24" width="120" height="24">'
        f'<path d="M2 12 L106 12" stroke-width="{stroke:.1f}"/>'
        '<path d="M104 5 L116 12 L104 19z" class="bh"/>'
        f'<text x="56" y="9" text-anchor="middle" class="bl2">{links} links</text></svg>'
    )
    pills = " ".join(f'<span class="kind k-{k}">{n} {k}</span>' for k, n in kinds.most_common())
    return (
        f"<summary>{chev()}"
        f'<span class="hbox s-{state}"><span class="hid2">{esc(hid)}</span>{icon(url, hid)}</span>'
        f'<span class="ttl">{esc(hlr.title if hlr else label)}</span>'
        f'<span class="reqn"><b>{len(reqs)}</b> REQ</span>'
        f"{pbar({s: req_counts[s] for s in STATES})}"
        f'<b class="cnt2">{req_counts["done"]}/{len(reqs)}</b>{bundle}'
        f'<span class="wisum"><b>{len(items)}</b> work items '
        f"{pbar({s: wi_counts[s] for s in STATES}, ' tiny')}</span>"
        f'<span class="kinds">{pills}</span></summary>'
    )


def _legend(ctx: Ctx, no_work: int, total_reqs: int) -> str:
    ln = ctx.links
    from leitwerk.dashlinks import icon

    sw = "".join(
        f'<span class="lg"><i class="sw s-{k}"></i>{v}</span>'
        for k, v in (
            ("open", "Open"),
            ("progress", "In progress"),
            ("review", "In review"),
            ("done", "Done"),
            ("blocked", "Blocked"),
        )
    )
    kinds = "".join(kind_pill(k) for k in ("slice", "defect", "task", "other"))
    sources = ", ".join(
        f"{name}{icon(ln.file(rel), name)}"
        for name, rel in (
            ("hlr.yaml", "specs/hlr.yaml"),
            ("requirements.yaml", "specs/requirements.yaml"),
            ("ADRs", "specs/adr"),
        )
        if ln.file(rel)
    )
    return (
        f'<div class="legend2"><span class="lt">State</span>{sw}<span class="lt">Kind</span>{kinds}'
        f'<span class="muted tiny">Hover a box to follow its path. Dashed boxes have no work '
        f"item. Sources: {sources}. {no_work} of {total_reqs} REQs have no work item.</span></div>"
    )


def traceability(ctx: Ctx) -> str:
    snap = ctx.snap
    if not (snap.hlrs or snap.reqs or snap.tickets or snap.work_items):
        return '<p class="muted">No requirements or work items exist yet.</p>' + ctx.footer(
            "nothing to show"
        )
    everything = all_items(snap)
    # Dashboard and audit issues are bookkeeping, not work: they stay in the footer count.
    items = [i for i in everything if i.kind != "internal"]
    slice_numbers = {i.number for i in items if i.kind == "slice"}
    followups = [i for i in items if i.parent in slice_numbers and i.kind != "slice"]
    followup_numbers = {i.number for i in followups}
    items = [i for i in items if i.number not in followup_numbers]
    kids_of: dict[str, list[TicketStatus]] = {}
    for kid in followups:
        kids_of.setdefault(kid.parent, []).append(kid)
    known = {r.req_id for r in snap.reqs}
    placed: set[str] = set()
    blocks: list[str] = []
    no_work = 0
    groups: list[tuple[HlrStatus | None, list[ReqStatus], str]] = []
    for h in snap.hlrs:
        groups.append((h, [r for r in snap.reqs if r.parent_id == h.hlr_id], ""))
    hlr_ids = {h.hlr_id for h in snap.hlrs}
    stray = [r for r in snap.reqs if r.parent_id not in hlr_ids]
    if stray:
        groups.append((None, stray, "Requirements without an HLR"))
    for hlr, reqs, label in groups:
        ids = {r.req_id for r in reqs}
        mine = [i for i in items if set(_effective_reqs(snap, i)) & ids]
        placed.update(i.number for i in mine)
        mine_kids = {i.number: kids_of[i.number] for i in mine if i.number in kids_of}
        shown_kids = [k for ks in mine_kids.values() for k in ks]
        placed.update(k.number for k in shown_kids)
        svg, links, without = _block_svg(ctx, hlr, reqs, mine, mine_kids)
        mine = mine + shown_kids
        no_work += without
        text = (
            " ".join(f"{r.req_id} {r.title}" for r in reqs).lower()
            + " "
            + " ".join(f"{i.number} {title_of(i)}" for i in mine).lower()
        )
        hid = hlr.hlr_id if hlr else "REQ-NONE"
        blocks.append(
            f'<details class="hl" id="hl-{esc(hid)}" data-q="{esc(text)}">'
            f"{_summary(ctx, hlr, reqs, mine, links, label)}"
            f'<div class="hl-body"><div class="tgwrap">{svg}</div></div></details>'
        )
    loose = [i for i in items if i.number not in placed]
    if loose:
        loose_kids = {i.number: kids_of[i.number] for i in loose if i.number in kids_of}
        svg, links, _ = _block_svg(ctx, None, [], loose, loose_kids)
        loose = loose + [k for ks in loose_kids.values() for k in ks]
        text = " ".join(f"{i.number} {title_of(i)}" for i in loose).lower()
        blocks.append(
            f'<details class="hl" id="hl-NONE" data-q="{esc(text)}">'
            f"{_summary(ctx, None, [], loose, 0, 'No requirement link')}"
            f'<div class="hl-body"><div class="tgwrap">{svg}</div></div></details>'
        )
    ms_titles = [g.title for g in ctx.groups if g.kind != "none"]
    options = (
        "".join(f"<option>{esc(t)}</option>" for t in ms_titles) + "<option>No milestone</option>"
    )
    toolbar = (
        '<div class="toolbar tf"><label class="fl">Milestone <select id="f-ms">'
        f'<option value="all">all</option>{options}</select></label>'
        '<label class="fl">State <select id="f-st"><option value="all">all</option>'
        '<option value="notdone">not done</option><option value="blocked">blocked</option>'
        '<option value="open">open</option><option value="progress">in progress</option>'
        '<option value="review">in review</option><option value="done">done</option></select>'
        '</label><input class="search" id="f-q" placeholder="Search ID or title" />'
        f'<span class="muted" id="f-n">{len(blocks)} of {len(blocks)} HLRs shown</span>'
        '<span class="grow"></span><span class="seg"><button data-act="hl-open">Expand all'
        '</button><button data-act="hl-close">Collapse all</button></span></div>'
    )
    shown = f"{len(snap.hlrs)} HLRs, {len(snap.reqs)} REQs, {len(everything)} work items"
    meta = len(everything) - len(items) - len(followups)
    if meta:
        shown += f" ({meta} dashboard or audit issues are not drawn, see the Project tab)"
    unknown = sum(1 for i in items for r in i.req_ids if r not in known)
    if unknown:
        shown += f" ({unknown} requirement ids in issues are not in requirements.yaml)"
    return (
        toolbar
        + _legend(ctx, no_work, len(snap.reqs))
        + "".join(blocks)
        + '<div id="hcard" class="hcard"></div>'
        + ctx.footer(shown)
    )
