"""Requirements traceability graph: HLR -> REQ -> work items (slices, follow-ups, other work)."""

from __future__ import annotations

import re

from leitwerk.dashbase import STATUS_STYLE, esc, status_label, truncate
from leitwerk.models import strip_ticket_prefix
from leitwerk.status import ProjectSnapshot, PrRef, TicketStatus

NODE_X = {"h": 0, "r": 380, "s": 930}
NODE_W = {"h": 310, "r": 490, "s": 410}
REQ_H, REQ_PITCH, WORK_H, WORK_PITCH, GROUP_GAP, TOP = 24, 30, 36, 42, 14, 40
CHILD_INDENT = 22
MAX_PRS_SHOWN = 3

_TAG_RE = re.compile(r"^(?:\[[^\]]+\]\s*)+")

KIND_LABEL = {"slice": "SLICE", "defect": "DEFECT", "task": "TASK", "other": "OTHER"}
KIND_NAME = {
    "slice": "Feature Slice",
    "defect": "Defect or deferred finding",
    "task": "Task or test",
    "other": "Other issue",
}


def _title(item: TicketStatus) -> str:
    """Title without its leading [TAG]; the kind pill already says what the item is."""
    return _TAG_RE.sub("", strip_ticket_prefix(item.title))


def legend() -> str:
    states = "".join(
        f'<span class="legend-item"><span class="swatch" style="background:{tint};'
        f'border-color:{border}{";border-style:dashed" if status == "halted" else ""}"></span>'
        f"{esc(label)}</span>"
        for status, (label, border, _, tint) in STATUS_STYLE.items()
    )
    kinds = "".join(
        f'<span class="legend-item"><span class="kind kind-{kind}">{label}</span>'
        f"{esc(KIND_NAME[kind])}</span>"
        for kind, label in KIND_LABEL.items()
    )
    return f'<div class="legend">{states}</div><div class="legend">{kinds}</div>'


def _anchor(url: str, inner: str) -> str:
    if not url:
        return inner
    return f'<a href="{esc(url)}" target="_blank" rel="noopener">{inner}</a>'


def _box(x: float, y: float, w: float, h: float, status: str) -> str:
    _, border, _, tint = STATUS_STYLE.get(status, STATUS_STYLE["open"])
    dash = ' stroke-dasharray="5 3"' if status == "halted" else ""
    fill = "#FFFFFF" if status == "open" else tint
    return (
        f'<rect x="{x}" y="{y:.1f}" width="{w}" height="{h}" rx="4" fill="{fill}" '
        f'stroke="{border}" stroke-width="1.2"{dash}/>'
        f'<rect x="{x}" y="{y:.1f}" width="5" height="{h}" rx="2" fill="{border}"/>'
    )


def _spec_node(
    kind: str, node_id: str, y: float, height: int, status: str, lines: list[str], url: str
) -> str:
    """An HLR or REQ box; it links to the spec file that defines it."""
    text = STATUS_STYLE.get(status, STATUS_STYLE["open"])[2]
    x, w = NODE_X[kind], NODE_W[kind]
    tooltip = " | ".join(lines) + f" ({status_label(status)})"
    parts = [_box(x, y, w, height, status)]
    line_h = height / len(lines)
    for i, line in enumerate(lines):
        size = 11.5 if i == 0 else 10
        label = esc(truncate(line, w - 22, size, i == 0))
        parts.append(
            f'<text x="{x + 14}" y="{y + line_h * (i + 0.5) + 4:.1f}" font-size="{size}" '
            f'font-weight="{"600" if i == 0 else "400"}" fill="{text}">{label}</text>'
        )
    return (
        f'<g class="node" data-id="{esc(node_id)}"><title>{esc(tooltip)}</title>'
        f"{_anchor(url, ''.join(parts))}</g>"
    )


def _pr_links(prs: tuple[PrRef, ...]) -> str:
    """Right-aligned PR links on the second line; each is its own link inside one <text>."""
    shown = prs[:MAX_PRS_SHOWN]
    spans = [
        f'<a href="{esc(pr.url)}" target="_blank" rel="noopener">PR #{esc(pr.number)} '
        f"{esc(pr.state)}</a>"
        for pr in shown
    ]
    if len(prs) > len(shown):
        spans.append(f"+{len(prs) - len(shown)} more")
    return " ".join(spans)


def _work_node(item: TicketStatus, x: float, w: float, y: float) -> str:
    _, _, text, _ = STATUS_STYLE.get(item.status, STATUS_STYLE["open"])
    pill = KIND_LABEL.get(item.kind, "OTHER")
    pill_w = len(pill) * 5.8 + 10
    title = truncate(f"#{item.number}  {_title(item)}", w - 22 - pill_w - 8, 11.5, True)
    tooltip = f"#{item.number}: {_title(item)} ({status_label(item.status)}, {item.kind})"
    box = (
        _box(x, y, w, WORK_H, item.status)
        + f'<text x="{x + 14}" y="{y + WORK_H * 0.25 + 4:.1f}" font-size="11.5" '
        f'font-weight="600" fill="{text}">{esc(title)}</text>'
        + f'<g class="kind-tag kind-{esc(item.kind)}">'
        f'<rect x="{x + w - pill_w - 8}" y="{y + 5:.1f}" width="{pill_w:.1f}" height="14" rx="7"/>'
        f'<text x="{x + w - pill_w / 2 - 8:.1f}" y="{y + 15:.1f}" text-anchor="middle">'
        f"{pill}</text></g>" + f'<text x="{x + 14}" y="{y + WORK_H * 0.75 + 4:.1f}" font-size="10" '
        f'fill="{text}">{esc(status_label(item.status))}</text>'
    )
    out = f'<g class="node" data-id="s:{esc(item.number)}"><title>{esc(tooltip)}</title>'
    out += _anchor(item.url, box)
    if item.prs:
        out += (
            f'<text class="prs" x="{x + w - 10}" y="{y + WORK_H * 0.75 + 4:.1f}" '
            f'font-size="10" text-anchor="end" fill="{text}">{_pr_links(item.prs)}</text>'
        )
    return out + "</g>"


def _edge(id_a: str, x1: float, y1: float, id_b: str, x2: float, y2: float) -> str:
    mid = (x1 + x2) / 2
    return (
        f'<path class="edge" data-a="{esc(id_a)}" data-b="{esc(id_b)}" '
        f'd="M{x1} {y1:.1f} C{mid:.1f} {y1:.1f} {mid:.1f} {y2:.1f} {x2} {y2:.1f}"/>'
    )


def _child_edge(parent: str, x: float, y_from: float, child: str, y_to: float) -> str:
    return (
        f'<path class="edge" data-a="s:{esc(parent)}" data-b="s:{esc(child)}" '
        f'd="M{x + 10} {y_from:.1f} V{y_to:.1f} H{x + CHILD_INDENT}"/>'
    )


def link_work_items(
    snap: ProjectSnapshot,
) -> tuple[list[TicketStatus], dict[str, list[TicketStatus]], list[TicketStatus]]:
    """Split work into main entries (slices and REQ-linked items), follow-ups per slice, rest.

    A follow-up joins its slice through the follow-up marker. Any other item is REQ-linked when
    its body names a known REQ; otherwise it lands in the "Other work" list.
    """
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


def _num(item: TicketStatus) -> int:
    return int(item.number) if item.number.isdigit() else 0


def trace_graph(snap: ProjectSnapshot) -> str:
    if not (snap.hlrs or snap.reqs or snap.tickets or snap.work_items):
        return '<p class="muted">No requirements or work items exist yet.</p>'

    spec_url = f"{snap.repo_url}/blob/main/specs" if snap.repo_url else ""
    hlr_url = f"{spec_url}/hlr.yaml" if spec_url else ""
    req_url = f"{spec_url}/requirements.yaml" if spec_url else ""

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
                _spec_node(
                    "r", f"r:{rid}", top, REQ_H, req.status, [f"{rid}  {req.title}"], req_url
                )
            )
        if hlr_id is not None:
            hlr = next(h for h in snap.hlrs if h.hlr_id == hlr_id)
            hlr_center[hlr_id] = y + block / 2
            nodes.append(
                _spec_node(
                    "h",
                    f"h:{hlr_id}",
                    y + block / 2 - 22,
                    44,
                    hlr.status,
                    [hlr_id, hlr.title],
                    hlr_url,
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

    main, children, other = link_work_items(snap)
    desired: list[tuple[float, TicketStatus]] = []
    for t in main:
        linked = [req_center[r] for r in t.req_ids if r in req_center]
        desired.append((sum(linked) / len(linked) if linked else float(y), t))
    desired.sort(key=lambda p: (p[0], p[1].kind != "slice", _num(p[1])))

    sx, sw = NODE_X["s"], NODE_W["s"]
    cursor = float(TOP)
    for want, t in desired:
        kids = sorted(children.get(t.number, []), key=_num)
        block = WORK_PITCH * (1 + len(kids)) - (WORK_PITCH - WORK_H)
        top = max(want - WORK_H / 2, cursor)
        cursor = top + block + (WORK_PITCH - WORK_H)
        center = top + WORK_H / 2
        nodes.append(_work_node(t, sx, sw, top))
        for rid in t.req_ids:
            if rid in req_center:
                edges.append(
                    _edge(
                        f"r:{rid}",
                        NODE_X["r"] + NODE_W["r"],
                        req_center[rid],
                        f"s:{t.number}",
                        sx,
                        center,
                    )
                )
        parent_reqs = set(t.req_ids)
        for i, kid in enumerate(kids, start=1):
            kid_top = top + i * WORK_PITCH
            nodes.append(_work_node(kid, sx + CHILD_INDENT, sw - CHILD_INDENT, kid_top))
            edges.append(_child_edge(t.number, sx, top + WORK_H, kid.number, kid_top + WORK_H / 2))
            for rid in kid.req_ids:
                if rid in req_center and rid not in parent_reqs:
                    edges.append(
                        _edge(
                            f"r:{rid}",
                            NODE_X["r"] + NODE_W["r"],
                            req_center[rid],
                            f"s:{kid.number}",
                            sx + CHILD_INDENT,
                            kid_top + WORK_H / 2,
                        )
                    )

    heads: list[tuple[float, str, float]] = [
        (NODE_X["h"], "HIGH-LEVEL REQUIREMENTS", 18),
        (NODE_X["r"], "REQUIREMENTS", 18),
        (sx, "WORK ITEMS: SLICES, FOLLOW-UPS, OTHER", 18),
    ]
    if other:
        cursor += GROUP_GAP
        heads.append((sx, f"OTHER WORK, NO REQUIREMENT LINK ({len(other)})", cursor + 4))
        cursor += 14
        for t in sorted(other, key=_num):
            nodes.append(_work_node(t, sx, sw, cursor))
            cursor += WORK_PITCH
    head_svg = "".join(
        f'<text x="{x}" y="{hy:.0f}" class="colhead">{esc(label)}</text>' for x, label, hy in heads
    )
    width = sx + sw + 2
    height = int(max(y, cursor) + 8)
    return (
        legend() + f'<svg id="trace-svg" viewBox="0 0 {width} {height}" role="img" '
        'aria-label="Traceability from high-level requirements to requirements to work items" '
        f">{head_svg}{''.join(edges)}{''.join(nodes)}</svg>"
        '<p class="hint">Hover a box to highlight everything connected to it. Every box links '
        "to its spec file or GitHub issue; pull requests link on the second line.</p>"
    )
