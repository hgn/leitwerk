"""Agent flow: one box per role with live numbers, arrows sized by how often a handoff happened.

The workflow is data (EDGES, POSITIONS), derived from the order of the ticket loop. The layout is
fixed and computed here: columns are workflow stages, no graph library is involved.
"""

from __future__ import annotations

import math
import statistics
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime, tzinfo

from leitwerk import modelspec
from leitwerk.dashbase import PROVIDER_STYLE, esc, provider_of, truncate
from leitwerk.discoverystats import UNTRIAGED, DiscoveryStats
from leitwerk.flowdata import Run, count_transitions, halts_by_role, pauses_by_role
from leitwerk.metrics import TicketRunMetric, format_duration, format_tokens
from leitwerk.status import RoleInfo

BOX_W, BOX_H = 172, 150
LEAD = 2  # columns of the discovery stage; the layout drops them when the project has none
# 190: the fast-track entry pill sits before the implementer; 140: the implementer and reviewer loop
COL_GAPS = (56, 56, 48, 48, 190, 140, 48)
MARGIN, TOP = 14, 54
LANE = 24  # left of the discovery column: the proposal bypass runs down here
PILL_W, PILL_H = 132, 42
LABEL_H = 15
HEAD = 9  # arrowhead length in px

INK, MUTED, LINE = "#1F2933", "#52606D", "#D5DAE1"
KIND_COLOR = {
    "flow": "#5F6E7F",
    "rework": "#A8507F",
    "halt": "#D55E00",
    "decision": "#6A4C93",
    "quota": "#8A7A2B",
}
KIND_NAME = {
    "flow": "Handoff between roles",
    "rework": "Rework: reviewer sends findings back",
    "halt": "HALT",
    "decision": "gate:decision, then fix or defer",
    "quota": "Quota pause",
}
MERGE = "merge"
GATE_SHIFT = 52  # the freeze marker sits left of this arrow, so it leaves room beside it
PROPOSAL = "proposal"  # a node like merge: not a role, it shows the proposal backlog
DISCOVERY_ROLES = ("discoverer", "researcher", "discovery-auditor")


@dataclass(frozen=True)
class Edge:
    src: str
    dst: str
    kind: str
    route: str  # right, right-back or down; a and b shift the anchor on the source and target
    a: int = 0
    b: int = 0


# Order of the workflow: discovery, specify and slice, then the ticket loop (planner, test
# authors, implementer, reviewer rounds, merge). The discovery auditor, not the discoverer, hands
# on to the specifier, like the spec auditor hands on to the slicer: an unaudited package does
# not reach the specifier.
EDGES = (
    Edge(PROPOSAL, "discoverer", "flow", "right", a=-24, b=-24),
    Edge("researcher", "discoverer", "flow", "right", b=24),
    Edge("discoverer", "discovery-auditor", "flow", "down"),
    Edge("discovery-auditor", "specifier", "flow", "right"),
    Edge(PROPOSAL, "planner", "flow", "bypass"),
    Edge("specifier", "spec-auditor", "flow", "down"),
    Edge("spec-auditor", "ticket-slicer", "flow", "down", a=GATE_SHIFT),
    Edge("ticket-slicer", "planner", "flow", "right"),
    Edge("planner", "component-test-author", "flow", "right", a=-24),
    Edge("planner", "implementer", "flow", "right"),
    Edge("planner", "holdout-test-author", "flow", "right", a=24),
    Edge("component-test-author", "implementer", "flow", "right", b=-24),
    Edge("holdout-test-author", "implementer", "flow", "right", b=24),
    Edge("implementer", "reviewer", "flow", "right", a=-22, b=-22),
    Edge("reviewer", "implementer", "rework", "right-back", a=26, b=26),
    Edge("reviewer", MERGE, "flow", "right"),
)

# role -> (column, row); rows are relative to the main row, in units of ROW_PITCH of the column.
POSITIONS = {
    PROPOSAL: (0, -2),
    "researcher": (0, -1),
    "discoverer": (1, -2),
    "discovery-auditor": (1, -1),
    "specifier": (2, -2),
    "spec-auditor": (2, -1),
    "ticket-slicer": (2, 0),
    "planner": (3, 0),
    "component-test-author": (4, -1),
    "holdout-test-author": (4, 1),
    "implementer": (5, 0),
    "reviewer": (6, 0),
    MERGE: (7, 0),
}
TEST_COL = 4  # the column with two rows close together
ROW_PITCH = {0: BOX_H + 56, 1: BOX_H + 56, 2: BOX_H + 56, TEST_COL: BOX_H // 2 + 20}
STAGE_LABEL = {
    0: "DISCOVER",
    2: "SPECIFY AND SLICE",
    3: "PLAN",
    4: "TEST FIRST",
    5: "BUILD",
    6: "VERIFY",
    7: "MERGE",
}
# Where a human or the coordinator can start: role -> commands, drawn as pills above the box.
# `shape` sits on the discoverer: the discoverer role runs the shape session.
ENTRY = {
    PROPOSAL: ("proposal new",),
    "researcher": ("research",),
    "discoverer": ("discover", "shape"),
    "specifier": ("grill",),
    "ticket-slicer": ("create-issues",),
    "planner": ("ticket \u00b7 fly",),
}
GATE_ENTRY = "baseline freeze"  # on the edge from the spec auditor to the slicer
FAST_TRACK = "task \u00b7 bugfix"
# Where the flow waits for a human decision: the nodes that get a hand badge.
HUMAN_BOXES = (PROPOSAL, MERGE)
HUMAN_STOPS = ("halt", "decision")
PILL_INK, PILL_LINE = "#374151", "#7B8794"
# Proposal routes in the order of the proposal box, with the words the box shows.
ROUTE_LABEL = (
    ("discover", "discover"),
    ("shape", "shape"),
    ("baseline", "baseline candidate"),
    ("ticket", "ticket"),
    ("park", "parked"),
)
# Side branches leave from the bottom of these roles: kind -> anchor shift on the source.
STOP_SOURCES = {
    "planner": {"quota": -30, "halt": 10},
    "implementer": {"quota": -46, "halt": -8},
    "reviewer": {"quota": -60, "halt": -22, "decision": 30},
}
STOP_COLUMN = {"quota": 4, "halt": 5, "decision": 6}  # the pill sits under this column
STOP_NAME = {"quota": "Quota pause", "halt": "HALT", "decision": "gate:decision"}
STOP_ANCHOR = {  # where a source meets the pill top, relative to the pill centre
    ("quota", "planner"): -40,
    ("quota", "implementer"): 0,
    ("quota", "reviewer"): 40,
    ("halt", "planner"): -40,
    ("halt", "implementer"): 0,
    ("halt", "reviewer"): 40,
}
CHANNEL = {"quota": 14, "halt": 28, "fix": 42, "defer": 42}  # below the lowest box


@dataclass(frozen=True)
class RoleStats:
    runs: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    median_seconds: float = 0.0
    halts: int = 0
    models: tuple[tuple[str, str, int], ...] = ()  # (adapter, spec, runs), most runs first
    last: datetime | None = None  # end of the newest run, so a stale tile is visible

    def provider_runs(self) -> dict[str, int]:
        """Runs per provider that actually ran in the window, most runs first."""
        shares: Counter[str] = Counter()
        for adapter, _, count in self.models:
            shares[provider_of(adapter)] += count
        order = list(PROVIDER_STYLE)
        return dict(sorted(shares.items(), key=lambda kv: (-kv[1], order.index(kv[0]))))


@dataclass(frozen=True)
class Box:
    x: float
    y: float
    w: float = BOX_W
    h: float = BOX_H

    @property
    def cx(self) -> float:
        return self.x + self.w / 2

    @property
    def cy(self) -> float:
        return self.y + self.h / 2

    @property
    def right(self) -> float:
        return self.x + self.w

    @property
    def bottom(self) -> float:
        return self.y + self.h


@dataclass(frozen=True)
class Layout:
    boxes: dict[str, Box]
    pills: dict[str, Box]
    channel_y: float  # top of the band the side branches use
    width: float
    height: float
    aux: tuple[str, ...]
    main_y: float
    plan_x: float  # left edge of the plan column, where the legend notes start


def role_stats(runs: list[Run], halts: Counter[str]) -> dict[str, RoleStats]:
    by_role: dict[str, list[Run]] = {}
    efforts: dict[tuple[str, str], str] = {}
    for run in sorted(runs, key=lambda r: r.end):
        by_role.setdefault(run.role, []).append(run)
        if run.effort:
            efforts[run.adapter, run.model] = run.effort
    stats = {
        role: RoleStats(
            len(items),
            sum(r.input_tokens for r in items),
            sum(r.output_tokens for r in items),
            statistics.median(r.seconds for r in items),
            halts[role],
            tuple(
                (a, modelspec.legacy_label(a, m, efforts.get((a, m), "")), n)
                for (a, m), n in sorted(
                    Counter((r.adapter, r.model) for r in items).items(),
                    key=lambda kv: (-kv[1], kv[0]),
                )
            ),
            max(r.end for r in items),
        )
        for role, items in by_role.items()
    }
    for role, count in halts.items():
        stats.setdefault(role, RoleStats(halts=count))
    return stats


def compute_layout(roles: list[str]) -> Layout:
    """Fixed columns by workflow stage. Roles without a place go to a row of support roles."""
    present = set(roles)
    with_discovery = any(r in present for r in DISCOVERY_ROLES)
    col_x = [float(MARGIN)]
    for gap in COL_GAPS:
        col_x.append(col_x[-1] + BOX_W + gap)
    if with_discovery:
        col_x = [x + LANE for x in col_x]
    else:  # no discovery roles: close the gap instead of drawing an empty stage
        cut = col_x[LEAD] - col_x[0]
        col_x = [x - cut for x in col_x]
    aux = tuple(sorted(r for r in roles if r not in POSITIONS))
    aux_rows = math.ceil(len(aux) / 5)
    aux_bottom = TOP + aux_rows * (BOX_H + 16) if aux else TOP
    test_pitch = ROW_PITCH[TEST_COL]
    main_y = max(
        TOP + 2 * ROW_PITCH[0] + BOX_H / 2, aux_bottom + 56 + BOX_H / 2 + test_pitch + BOX_H / 2
    )
    boxes: dict[str, Box] = {}
    for name, (col, row) in POSITIONS.items():
        if name in present or name == MERGE or (name == PROPOSAL and with_discovery):
            pitch = ROW_PITCH.get(col, 0)
            boxes[name] = Box(col_x[col], main_y + row * pitch - BOX_H / 2)
    for i, name in enumerate(aux):
        boxes[name] = Box(col_x[LEAD + 1 + i % 5], TOP + (i // 5) * (BOX_H + 16))
    stack_bottom = main_y + test_pitch + BOX_H / 2
    pill_y = stack_bottom + max(CHANNEL.values()) + 24
    pills = {
        kind: Box(col_x[col] + (BOX_W - PILL_W) / 2, pill_y, PILL_W, PILL_H)
        for kind, col in STOP_COLUMN.items()
    }
    return Layout(
        boxes,
        pills,
        stack_bottom,
        col_x[-1] + BOX_W + MARGIN,
        pill_y + PILL_H + 24,
        aux,
        main_y,
        col_x[LEAD + 1],
    )


HAND = (  # a raised hand in a 14 x 15 box: four fingers, a palm and a thumb
    '<rect x="1.5" y="3" width="2.4" height="7" rx="1.2"/>'
    '<rect x="4.5" y="0.6" width="2.4" height="9" rx="1.2"/>'
    '<rect x="7.5" y="1" width="2.4" height="9" rx="1.2"/>'
    '<rect x="10.5" y="3.4" width="2.4" height="7" rx="1.2"/>'
    '<rect x="1.5" y="7" width="11.4" height="7.4" rx="3.4"/>'
    '<rect x="-1" y="8.6" width="2.4" height="5" rx="1.2" transform="rotate(-35 0.2 11)"/>'
)


def hand_icon(scale: float = 1.0) -> str:
    """The hand glyph as SVG elements; a drawn shape, because emoji fonts differ per machine."""
    return (
        f'<g transform="scale({scale})" fill="#FFFFFF" stroke="{INK}" stroke-width="1" '
        f'stroke-linejoin="round">{HAND}</g>'
    )


def _hand_badge(cx: float, cy: float, tip: str) -> str:
    """A round badge with the hand: this node waits for a human decision."""
    scale = 0.85
    return (
        f'<g class="human"><title>{esc(tip)}</title>'
        f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="10.5" fill="#FFFFFF" stroke="{PILL_LINE}" '
        f'stroke-width="1.2"/>'
        f'<g transform="translate({cx - 7 * scale:.1f} {cy - 7.5 * scale:.1f})">'
        f"{hand_icon(scale)}</g></g>"
    )


def _pill_width(command: str) -> float:
    return 24 + len(command) * 5.9


def _entry_pill(x: float, y: float, command: str, tip: str) -> tuple[str, float]:
    """A neutral pill with a play mark and the command; returns the SVG and its width."""
    w = _pill_width(command)
    mid = y + 7.5
    svg = (
        f'<g class="entry"><title>{esc(tip)}</title>'
        f'<rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="15" rx="7.5" fill="#FFFFFF" '
        f'stroke="{PILL_LINE}" stroke-width="1"/>'
        f'<polygon points="{x + 7:.1f},{mid - 3.6:.1f} {x + 7:.1f},{mid + 3.6:.1f} '
        f'{x + 13.2:.1f},{mid:.1f}" fill="{PILL_INK}"/>'
        f'<text x="{x + 17:.1f}" y="{mid + 3.3:.1f}" font-size="9.5" font-weight="600" '
        f'fill="{PILL_INK}">{esc(command)}</text></g>'
    )
    return svg, w


def _entry_pills(layout: Layout) -> list[str]:
    out: list[str] = []
    for name, commands in ENTRY.items():
        box = layout.boxes.get(name)
        if box is None:
            continue
        x = box.x
        for command in commands:
            svg, w = _entry_pill(x, box.y - 19, command, f"start here: leitwerk {command}")
            out.append(svg)
            x += w + 6
    return out


def _short(value: int) -> str:
    return format_tokens(value)


def _tip(role: str, info: RoleInfo | None, stats: RoleStats) -> str:
    model = f"next {info.spec}" if info and info.adapter else "no model assigned"
    return (
        f"{role} | {model} | ran {_ran_text(stats) or 'nothing'} | {stats.runs} runs "
        f"| in {stats.tokens_in:,} out {stats.tokens_out:,} "
        f"| median {format_duration(stats.median_seconds)} | {stats.halts} halts"
    )


def _ran_text(stats: RoleStats) -> str:
    return ", ".join(f"{spec} {count}" for _, spec, count in stats.models)


def _role_box(
    name: str, box: Box, info: RoleInfo | None, stats: RoleStats, tz: tzinfo = UTC
) -> str:
    """Colour follows the providers that ran in the window; the profile only colours idle roles."""
    shares = stats.provider_runs()
    active = provider_of(info.adapter if info else "")
    provider = next(iter(shares), active)
    _, border, text, tint = PROVIDER_STYLE[provider]
    idle = stats.runs == 0 and stats.halts == 0
    nxt = f"next: {info.spec}" if info and info.adapter else "next: none assigned"
    skills = ", ".join(info.skills[:2]) if info and info.skills else "no skills"
    if info and len(info.skills) > 2:
        skills += f" +{len(info.skills) - 2}"
    x, y, w = box.x, box.y, box.w
    pad = 11
    inner = w - 2 * pad
    ran = f"ran: {_ran_text(stats)}" if stats.models else "ran: nothing"
    lines = [
        f'<text x="{x + pad}" y="{y + 23}" font-size="12" font-weight="700" fill="{text}">'
        f"{esc(truncate(name, inner, 12, True))}</text>",
        f'<text x="{x + pad}" y="{y + 39}" font-size="10" font-weight="600" fill="{text}">'
        f"{esc(truncate(nxt, inner, 10, True))}</text>",
        f'<text x="{x + pad}" y="{y + 53}" font-size="10" fill="{INK}">'
        f"{esc(truncate(ran, inner, 10, False))}</text>",
        f'<text x="{x + pad}" y="{y + 67}" font-size="9.5" fill="{MUTED}">'
        f"{esc(truncate(skills, inner, 9.5, False))}</text>",
        f'<line x1="{x + pad}" y1="{y + 76}" x2="{x + w - pad}" y2="{y + 76}" '
        f'stroke="{border}" stroke-opacity="0.35"/>',
    ]
    if idle:
        lines.append(
            f'<text x="{x + pad}" y="{y + 98}" font-size="10.5" fill="{MUTED}">'
            "no runs in this window</text>"
        )
    else:
        rows = (
            f"{stats.runs} {'run' if stats.runs == 1 else 'runs'}, "
            f"{stats.halts} {'halt' if stats.halts == 1 else 'halts'}",
            f"in {_short(stats.tokens_in)} / out {_short(stats.tokens_out)}",
            f"median {format_duration(stats.median_seconds)}",
        )
        for i, row in enumerate(rows):
            lines.append(
                f'<text x="{x + pad}" y="{y + 92 + i * 14}" font-size="10.5" fill="{INK}">'
                f"{esc(row)}</text>"
            )
        if stats.last is not None:
            lines.append(
                f'<text x="{x + pad}" y="{y + 134}" font-size="10.5" font-weight="600" '
                f'fill="#16a34a">last run {stats.last.astimezone(tz).strftime("%m-%d %H:%M")}'
                "</text>"
            )
    if len(shares) > 1:  # stacked bar: run share per provider
        cursor, total = x + pad, sum(shares.values())
        for key, count in shares.items():
            seg = inner * count / total
            lines.append(
                f'<rect class="share" data-provider="{key}" x="{cursor:.1f}" y="{y + box.h - 9}" '
                f'width="{seg:.1f}" height="5" fill="{PROVIDER_STYLE[key][1]}"/>'
            )
            cursor += seg
    dash = ' stroke-dasharray="5 4"' if idle else ""
    opacity = ' opacity="0.55"' if idle else ""
    return (
        f'<g class="role" data-role="{esc(name)}"{opacity}><title>{esc(_tip(name, info, stats))}'
        f'</title><rect x="{x:.1f}" y="{y:.1f}" width="{w}" height="{box.h}" rx="14" '
        f'fill="{tint}" stroke="{border}" stroke-width="1.6"{dash}/>' + "".join(lines) + "</g>"
    )


def _merge_box(box: Box, approved: int, deferred: int) -> str:
    _, border, text, tint = PROVIDER_STYLE["none"]
    x, y = box.x, box.y
    rows = (f"{approved} approved reviews", f"{deferred} deferred by operator", "human merges PR")
    idle = approved == 0 and deferred == 0
    body = "".join(
        f'<text x="{x + 12}" y="{y + 82 + i * 15}" font-size="10.5" '
        f'fill="{MUTED if i == 2 else INK}">{esc(row)}</text>'
        for i, row in enumerate(rows)
    )
    return (
        f'<g class="role" data-role="{MERGE}"{' opacity="0.55"' if idle else ""}>'
        f"<title>{esc('merge | ' + ' | '.join(rows))}</title>"
        f'<rect x="{x:.1f}" y="{y:.1f}" width="{box.w}" height="{box.h}" rx="14" fill="{tint}" '
        f'stroke="{border}" stroke-width="1.6"/>'
        f'<text x="{x + 12}" y="{y + 23}" font-size="12.5" font-weight="700" fill="{text}">'
        "merge</text>"
        f'<text x="{x + 12}" y="{y + 40}" font-size="10.5" font-weight="600" fill="{text}">'
        "end of the ticket loop</text>"
        f'<line x1="{x + 12}" y1="{y + 65}" x2="{x + box.w - 12}" y2="{y + 65}" stroke="{border}" '
        f'stroke-opacity="0.35"/>{body}</g>'
    )


def proposal_counts(discovery: DiscoveryStats) -> dict[str, int] | None:
    """Proposals per route over all time, like the role boxes; None without GitHub.

    A proposal counts once, under the route of its latest change package. Untriaged ones have
    no package yet and count while they are open. Key "open" carries the open total.
    """
    if not discovery.proposals_read:
        return None
    counts = dict(discovery.routed_by_route)
    open_routes = dict(discovery.open_by_route)
    counts[UNTRIAGED] = open_routes.get(UNTRIAGED, 0)
    # `proposal park --question` parks without a park package: count the label as well.
    counts["park"] = max(counts.get("park", 0), discovery.parked)
    counts["open"] = sum(open_routes.values())
    return counts


def _proposal_box(box: Box, counts: dict[str, int] | None) -> str:
    _, border, text, tint = PROVIDER_STYLE["none"]
    x, y = box.x, box.y
    idle = not counts or not any(counts.values())
    subtitle = "all time, by route"
    if counts is not None:
        subtitle += f" ({counts.get('open', 0)} open)"
    if counts is None:
        rows = [("proposals not read", ""), ("(needs GitHub)", "")]
        tip = "proposal | proposals not read, no GitHub access"
    else:
        routes = (*ROUTE_LABEL, (UNTRIAGED, UNTRIAGED))
        rows = [(label, str(counts.get(route, 0))) for route, label in routes]
        tip = "proposal, all time | " + " | ".join(f"{label} {n}" for label, n in rows)
        tip += f" | open now {counts.get('open', 0)}"
    body = "".join(
        f'<text x="{x + 12}" y="{y + 70 + i * 13.5}" font-size="10.5" fill="{INK}">'
        f"{esc(label)}</text>"
        f'<text x="{x + box.w - 12}" y="{y + 70 + i * 13.5}" text-anchor="end" font-size="10.5" '
        f'font-weight="600" fill="{INK}">{esc(n)}</text>'
        for i, (label, n) in enumerate(rows)
    )
    return (
        f'<g class="role" data-role="{PROPOSAL}"{' opacity="0.55"' if idle else ""}>'
        f"<title>{esc(tip)}</title>"
        f'<rect x="{x:.1f}" y="{y:.1f}" width="{box.w}" height="{box.h}" rx="14" fill="{tint}" '
        f'stroke="{border}" stroke-width="1.6"{' stroke-dasharray="5 4"' if idle else ""}/>'
        f'<text x="{x + 12}" y="{y + 23}" font-size="12.5" font-weight="700" fill="{text}">'
        "proposal</text>"
        f'<text x="{x + 12}" y="{y + 40}" font-size="10.5" font-weight="600" fill="{text}">'
        f"{esc(subtitle)}</text>"
        f'<line x1="{x + 12}" y1="{y + 52}" x2="{x + box.w - 12}" y2="{y + 52}" stroke="{border}" '
        f'stroke-opacity="0.35"/>{body}</g>'
    )


def _pill(kind: str, box: Box, total: int, note: str, human: bool = False) -> str:
    color = KIND_COLOR[kind]
    idle = total == 0
    dash = {"halt": "5 3", "quota": "2 3"}.get(kind, "")
    dash_attr = f' stroke-dasharray="{dash}"' if dash else ""
    return (
        f'<g class="stop" data-stop="{kind}"{' opacity="0.55"' if idle else ""}>'
        f"<title>{esc(f'{STOP_NAME[kind]} | {total} | {note}')}</title>"
        f'<rect x="{box.x:.1f}" y="{box.y:.1f}" width="{box.w}" height="{box.h}" rx="21" '
        f'fill="#FFFFFF" stroke="{color}" stroke-width="1.6"{dash_attr}/>'
        f'<text x="{box.cx:.1f}" y="{box.y + 18:.1f}" text-anchor="middle" font-size="11.5" '
        f'font-weight="700" fill="{color}">{esc(STOP_NAME[kind])}  {total}</text>'
        f'<text x="{box.cx:.1f}" y="{box.y + 33:.1f}" text-anchor="middle" font-size="9.5" '
        f'fill="{MUTED}">{esc(note)}</text>'
        + (_hand_badge(box.right - 1, box.y + 3, f"waits for a human: {note}") if human else "")
        + "</g>"
    )


def _width(count: int, peak: int, base: float, extra: float) -> float:
    return base + extra * math.sqrt(count / peak) if count and peak else base


def _rounded(points: list[tuple[float, float]], radius: float = 8) -> str:
    """Orthogonal polyline with rounded corners."""
    out = [f"M{points[0][0]:.1f} {points[0][1]:.1f}"]
    for i in range(1, len(points) - 1):
        (x0, y0), (x1, y1), (x2, y2) = points[i - 1], points[i], points[i + 1]
        r = min(radius, abs(x1 - x0) + abs(y1 - y0), abs(x2 - x1) + abs(y2 - y1)) / 1
        r = min(r, radius)
        ax = x1 - math.copysign(r, x1 - x0) if x1 != x0 else x1
        ay = y1 - math.copysign(r, y1 - y0) if y1 != y0 else y1
        bx = x1 + math.copysign(r, x2 - x1) if x2 != x1 else x1
        by = y1 + math.copysign(r, y2 - y1) if y2 != y1 else y1
        out.append(f"L{ax:.1f} {ay:.1f} Q{x1:.1f} {y1:.1f} {bx:.1f} {by:.1f}")
    out.append(f"L{points[-1][0]:.1f} {points[-1][1]:.1f}")
    return " ".join(out)


def _arrow(x: float, y: float, dx: float, dy: float, width: float, color: str) -> str:
    half = max(4.5, width / 2 + 2.5)
    bx, by = x - dx * HEAD, y - dy * HEAD
    px, py = -dy * half, dx * half
    pts = f"{x:.1f},{y:.1f} {bx + px:.1f},{by + py:.1f} {bx - px:.1f},{by - py:.1f}"
    return f'<polygon points="{pts}" fill="{color}"/>'


def _label(x: float, y: float, text: str, color: str, muted: bool = False) -> str:
    w = len(text) * 6.2 + 12
    shade = ' opacity="0.6"' if muted else ""
    return (
        f'<g class="count"{shade}><rect x="{x - w / 2:.1f}" y="{y - LABEL_H / 2:.1f}" '
        f'width="{w:.1f}" height="{LABEL_H}" rx="7.5" fill="#FFFFFF" stroke="{color}" '
        f'stroke-width="1"/><text x="{x:.1f}" y="{y + 3.8:.1f}" text-anchor="middle" '
        f'font-size="10.5" font-weight="700" fill="{INK}">{esc(text)}</text></g>'
    )


def _edge_svg(
    points: list[tuple[float, float]],
    count: int,
    width: float,
    kind: str,
    label_at: tuple[float, float],
    data: str,
    smooth: bool = False,
    text: str = "",
    dash: str = "",
) -> str:
    """A path that ends HEAD px before the target, an arrowhead, and the count label."""
    color = KIND_COLOR[kind]
    (x1, y1), (x2, y2) = points[-2], points[-1]
    length = math.hypot(x2 - x1, y2 - y1)
    dx, dy = ((x2 - x1) / length, (y2 - y1) / length) if length else (1.0, 0.0)
    if smooth:  # S-curve between two anchors; the head points along x
        dx, dy = (1.0 if x2 >= points[0][0] else -1.0), 0.0
    stub = (x2 - dx * HEAD, y2 - dy * HEAD)
    idle = count == 0
    dash = dash or {"halt": "6 3", "quota": "2 3"}.get(kind, "")
    if idle:
        dash = "3 4"
    if smooth:
        sx, sy = points[0]
        mid = (sx + stub[0]) / 2
        ex, ey = stub
        d = f"M{sx:.1f} {sy:.1f} C{mid:.1f} {sy:.1f} {mid:.1f} {ey:.1f} {ex:.1f} {ey:.1f}"
    else:
        d = _rounded([*points[:-1], stub])
    dash_attr = f' stroke-dasharray="{dash}"' if dash else ""
    opacity = "0.35" if idle else "0.85"
    return (
        f'<g class="edge" data-edge="{esc(data)}" data-count="{count}">'
        f'<path d="{d}" fill="none" stroke="{color}" stroke-width="{width:.2f}" '
        f'stroke-opacity="{opacity}"{dash_attr}/>'
        + (f'<g opacity="{opacity}">{_arrow(x2, y2, dx, dy, width, color)}</g>')
        + _label(label_at[0], label_at[1], text or str(count), color, idle)
        + "</g>"
    )


def _flow_edge(edge: Edge, boxes: dict[str, Box], count: int, peak: int, rework_note: str) -> str:
    s, t = boxes[edge.src], boxes[edge.dst]
    width = _width(count, peak, 1.4, 6.0)
    data = f"{edge.src}>{edge.dst}"
    if edge.route == "down":
        sx = s.cx + edge.a
        pts = [(sx, s.bottom), (sx, t.y)]
        return _edge_svg(pts, count, width, edge.kind, (sx, (s.bottom + t.y) / 2), data)
    if edge.route == "right-back":
        y = s.cy + edge.a
        pts = [(s.x, y), (t.right, t.cy + edge.b)]
        mid = ((s.x + t.right) / 2, y)
        svg = _edge_svg(pts, count, width, edge.kind, mid, data, text=f"{count} rounds")
        return svg + (
            f'<text x="{mid[0]:.1f}" y="{y + 20}" text-anchor="middle" font-size="10" '
            f'fill="{KIND_COLOR["rework"]}" font-weight="600">{esc(rework_note)}</text>'
        )
    if edge.route == "bypass":  # down the left lane, under the slicer, into the planner
        lane, y, tx = s.x - LANE / 2 - 4, max(s.bottom, t.bottom) + 18, t.cx - 58
        pts = [(s.x, s.cy), (lane, s.cy), (lane, y), (tx, y), (tx, t.bottom)]
        label = ((lane + tx) / 2, y)
        return _edge_svg(
            pts,
            count,
            width,
            edge.kind,
            label,
            data,
            text=f"contract unchanged {count}",
            dash="7 4",
        )
    pts = [(s.right, s.cy + edge.a), (t.x, t.cy + edge.b)]
    smooth = pts[0][1] != pts[1][1]
    mid = ((pts[0][0] + pts[1][0]) / 2, (pts[0][1] + pts[1][1]) / 2)
    return _edge_svg(pts, count, width, edge.kind, mid, data, smooth=smooth)


def _task_entry(layout: Layout, count: int, peak: int) -> str:
    """Fast-track: from below-left straight into the implementer, past the planner."""
    box = layout.boxes.get("implementer")
    if box is None:
        return ""
    y = box.bottom + 46
    x = box.x + 16
    width = _width(count, peak, 1.4, 6.0)
    start = box.x - 22
    pill, _ = _entry_pill(
        start - 6 - _pill_width(FAST_TRACK), y - 7.5, FAST_TRACK, "start here: leitwerk task"
    )
    edge = _edge_svg(
        [(start, y), (x, y), (x, box.bottom)],
        count,
        width,
        "flow",
        (x, box.bottom + 31),
        "task>implementer",
    )
    return edge + pill


def _stop_edges(
    layout: Layout, kind: str, by_role: Counter[str], peak: int, shown: set[str]
) -> list[str]:
    out: list[str] = []
    pill = layout.pills[kind]
    base = layout.channel_y
    for role, count in sorted(by_role.items()):
        if role not in STOP_SOURCES or kind not in STOP_SOURCES[role] or role not in shown:
            continue
        src = layout.boxes[role]
        sx = src.cx + STOP_SOURCES[role][kind]
        if kind == "decision":
            pts = [(sx, src.bottom), (sx, pill.y)]
            label = (sx, (src.bottom + pill.y) / 2)
        else:
            tx = pill.cx + STOP_ANCHOR[kind, role]
            cy = base + CHANNEL[kind]
            pts = [(sx, src.bottom), (sx, cy), (tx, cy), (tx, pill.y)]
            label = (sx, src.bottom + 13)
        out.append(
            _edge_svg(pts, count, _width(count, peak, 1.4, 3.2), kind, label, f"{role}>{kind}")
        )
    return out


def _rise_edge(
    layout: Layout,
    kind: str,
    label_kind: str,
    dst: str,
    count: int,
    peak: int,
    pill_dx: int,
    dst_dx: int,
) -> str:
    """gate:decision back into the loop: up from the pill, along a channel, into the target."""
    pill, target = layout.pills["decision"], layout.boxes[dst]
    px, tx = pill.cx + pill_dx, target.cx + dst_dx
    cy = layout.channel_y + CHANNEL[label_kind]
    pts = [(px, pill.y), (px, cy), (tx, cy), (tx, target.bottom)]
    return _edge_svg(
        pts,
        count,
        _width(count, peak, 1.4, 3.2),
        kind,
        ((px + tx) / 2, cy),
        f"decision>{dst}:{label_kind}",
    )


def legend(providers: list[str]) -> str:
    items = "".join(
        f'<span class="legend-item"><span class="swatch" style="background:{tint};'
        f'border-color:{border}"></span>{esc(label)}</span>'
        for label, border, _, tint in (PROVIDER_STYLE[p] for p in providers)
    )
    kinds = "".join(
        f'<span class="legend-item"><span class="swatch line" style="border-color:{c}"></span>'
        f"{esc(KIND_NAME[k])}</span>"
        for k, c in KIND_COLOR.items()
    )
    return f'<div class="legend">{items}</div><div class="legend">{kinds}</div>'


def agent_flow(
    roles: tuple[RoleInfo, ...],
    records: list[TicketRunMetric],
    runs: list[Run],
    tz: tzinfo = UTC,
    discovery: DiscoveryStats | None = None,
) -> str:
    """The SVG for the role map, from the records and runs inside the usage window.

    `discovery` carries the proposal numbers of the proposal node; they do not depend on the window.
    """
    if not roles:
        return '<p class="muted">The project has no role cards in .agents/roles yet.</p>'
    info = {r.name: r for r in roles}
    layout = compute_layout(sorted(info))
    halts, pauses = halts_by_role(records), pauses_by_role(records)
    stats = role_stats(runs, halts)
    known = {(e.src, e.dst) for e in EDGES if not {MERGE, PROPOSAL} & {e.src, e.dst}}
    moves = count_transitions(runs, known)
    approved = sum(1 for r in runs if r.role == "reviewer" and r.status == "ok")
    counts = dict(moves.counts)
    counts.update({(e.src, e.dst): approved for e in EDGES if e.dst == MERGE})
    proposals = proposal_counts(discovery or DiscoveryStats())
    by_route = proposals or {}
    # Untriaged proposals go to the discoverer too: triage is its first job.
    counts[PROPOSAL, "discoverer"] = sum(
        by_route.get(r, 0) for r in (UNTRIAGED, "discover", "shape", "baseline")
    )
    counts[PROPOSAL, "planner"] = by_route.get("ticket", 0)
    tasks = sum(1 for r in records if r.kind == "task")  # fast-track runs: `leitwerk task`
    decisions = sum(1 for r in records if r.outcome == "decision")
    fixed = sum(1 for r in records if r.decision == "fix")
    deferred = sum(1 for r in records if r.decision == "defer")

    shown = set(layout.boxes)
    peak = max([counts.get((e.src, e.dst), 0) for e in EDGES], default=0)
    peak_all = max(peak, tasks)
    rework_note = f"max {moves.rework_max} per ticket"
    edges: list[str] = []
    for edge in EDGES:
        if edge.src in shown and edge.dst in shown:
            note = rework_note if edge.kind == "rework" else ""
            edges.append(
                _flow_edge(edge, layout.boxes, counts.get((edge.src, edge.dst), 0), peak, note)
            )
    stop_peak = max([*halts.values(), *pauses.values(), decisions, fixed, deferred, 1])
    edges += _stop_edges(layout, "halt", halts, stop_peak, shown)
    edges += _stop_edges(layout, "quota", pauses, stop_peak, shown)
    if "reviewer" in shown:
        edges += _stop_edges(layout, "decision", Counter({"reviewer": decisions}), stop_peak, shown)
    if "implementer" in shown:
        edges.append(
            _rise_edge(layout, "decision", "fix", "implementer", fixed, stop_peak, -40, 58)
        )
    edges.append(_rise_edge(layout, "decision", "defer", MERGE, deferred, stop_peak, 52, 0))

    boxes: list[str] = []
    for name, box in layout.boxes.items():
        if name == MERGE:
            boxes.append(_merge_box(box, approved, deferred))
        elif name == PROPOSAL:
            boxes.append(_proposal_box(box, proposals))
        else:
            boxes.append(_role_box(name, box, info[name], stats.get(name, RoleStats()), tz))
    boxes += [
        _hand_badge(layout.boxes[n].right - 6, layout.boxes[n].y + 6, tip)
        for n, tip in (
            (PROPOSAL, "waits for a human: accept, park or reject"),
            (MERGE, "waits for a human: merge the pull request"),
        )
        if n in layout.boxes
    ]
    pills = [
        _pill("quota", layout.pills["quota"], sum(pauses.values()), "paused, resumes later"),
        _pill("halt", layout.pills["halt"], sum(halts.values()), "needs a human", True),
        _pill(
            "decision",
            layout.pills["decision"],
            decisions,
            f"fix {fixed}, defer {deferred}",
            True,
        ),
    ]
    heads = _column_heads(layout)
    entries = _entry_pills(layout)
    gate = layout.boxes.get("spec-auditor"), layout.boxes.get("ticket-slicer")
    if gate[0] and gate[1]:
        entries.append(
            _entry_pill(
                gate[0].cx + GATE_SHIFT - 16 - _pill_width(GATE_ENTRY),
                gate[0].bottom + 5,
                GATE_ENTRY,
                "start here: leitwerk baseline freeze",
            )[0]
        )
    task = _task_entry(layout, tasks, peak_all)
    if task:
        edges.append(task)
    aux_head = (
        f'<text class="colhead" x="{layout.boxes[layout.aux[0]].x}" y="{TOP - 10}">'
        "SUPPORT ROLES OUTSIDE THE TICKET LOOP</text>"
        if layout.aux
        else ""
    )
    note_y = layout.main_y - BOX_H / 2 - ROW_PITCH[TEST_COL] - BOX_H / 2 - 30
    note = (
        f'<text x="{layout.plan_x}" y="{note_y - 14:.0f}" font-size="11" '
        f'fill="{MUTED}">Arrow width and number: how often one role ran right after another. '
        "Box colour: maker of the models that ran.</text>"
        f'<text x="{layout.plan_x}" y="{note_y + 2:.0f}" font-size="11" '
        f'fill="{MUTED}">Author and verifier should have different colours. '
        "Dashed boxes: no runs in the window.</text>"
        f'<polygon points="{layout.plan_x:.1f},{note_y + 9:.1f} {layout.plan_x:.1f},'
        f'{note_y + 19:.1f} {layout.plan_x + 8:.1f},{note_y + 14:.1f}" fill="{PILL_INK}"/>'
        f'<text x="{layout.plan_x + 13:.1f}" y="{note_y + 18:.1f}" font-size="11" '
        f'fill="{MUTED}">you can start here (command)</text>'
        f'<g transform="translate({layout.plan_x + 187:.1f} {note_y + 5:.1f})">'
        f"{hand_icon()}</g>"
        f'<text x="{layout.plan_x + 206:.1f}" y="{note_y + 18:.1f}" font-size="11" '
        f'fill="{MUTED}">waits for a human decision</text>'
    )
    return (
        f'<svg id="flow-svg" '
        f'viewBox="0 0 {layout.width:.0f} {layout.height:.0f}" role="img" '
        'aria-label="Agent roles with live numbers and the handoffs between them">'
        f"{heads}{aux_head}{note}{''.join(edges)}{''.join(boxes)}{''.join(pills)}"
        f"{''.join(entries)}</svg>"
    )


def _column_heads(layout: Layout) -> str:
    out = []
    for col, label in STAGE_LABEL.items():
        tops = [
            layout.boxes[n] for n, (c, _) in POSITIONS.items() if c == col and n in layout.boxes
        ]
        if tops:
            top = min(b.y for b in tops)
            names = [n for n, (c, _) in POSITIONS.items() if c == col and n in layout.boxes]
            lift = 31 if any(n in ENTRY and layout.boxes[n].y == top for n in names) else 9
            out.append(
                f'<text class="colhead" x="{tops[0].x}" y="{top - lift:.0f}">{esc(label)}</text>'
            )
    return "".join(out)


def providers_in_use(roles: tuple[RoleInfo, ...], runs: list[Run]) -> list[str]:
    """Providers that ran in the window, plus those the profile gives to roles that did not."""
    seen = {provider_of(r.adapter) for r in runs}
    ran = {r.role for r in runs}
    seen |= {provider_of(r.adapter) for r in roles if r.name not in ran}
    return [p for p in PROVIDER_STYLE if p in seen]
