"""Ticket flow: one collapsed swimlane chart per ticket, one lane per role, one bar per run.

The time axis is shared by all lanes of a ticket. Waiting between runs (a human, a quota pause)
would flatten the bars, so idle gaps longer than BREAK_SECONDS are cut to a fixed width and
marked with the real idle time.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, tzinfo

from leitwerk import modelspec
from leitwerk.dashbase import STATUS_STYLE, esc, hatch_path
from leitwerk.dashflow import POSITIONS
from leitwerk.dashparts import role_color
from leitwerk.flowdata import HALT_OUTCOMES, PROJECT_STREAM, Run, stream_of
from leitwerk.metrics import TicketRunMetric, format_duration, format_tokens
from leitwerk.models import strip_ticket_prefix
from leitwerk.status import TicketStatus

INK, MUTED, LINE = "#1F2933", "#52606D", "#D5DAE1"
HALT_COLOR = "#D55E00"
LABEL_W = 236
PLOT_W = 1020
LANE_H, BAR_H = 38, 18
TOP, AXIS_H = 8, 56
MIN_BAR = 3.0
BREAK_SECONDS = 600  # idle longer than this is cut
BREAK_PX = 28.0
SHORT_GAP_PX = 10.0  # most an idle gap below the break limit may take
SCALE_STEPS = (10, 30, 60, 120, 300, 600, 1800, 3600)
LANE_ORDER = {role: i for i, role in enumerate(POSITIONS)}
OUTCOME_STYLE = {  # outcome -> (label, key into STATUS_STYLE)
    "merged": ("merged", "done"),
    "deferred": ("deferred", "in-review"),
    "halted": ("halted", "halted"),
    "open": ("open", "open"),
}


@dataclass(frozen=True)
class Placed:
    run: Run
    x: float
    w: float


@dataclass(frozen=True)
class Axis:
    placed: list[Placed]
    breaks: list[tuple[float, float, float]]  # x, idle seconds, x of the next bar
    px_per_second: float
    width: float


def _gap_px(gap_seconds: float, k: float) -> float:
    if gap_seconds > BREAK_SECONDS:
        return BREAK_PX
    return min(gap_seconds * k, SHORT_GAP_PX)


def _total_width(runs: list[Run], k: float) -> float:
    total, last_end = 0.0, None
    for run in runs:
        if last_end is not None:
            total += _gap_px(max(0.0, (run.start - last_end).total_seconds()), k)
        total += MIN_BAR + run.seconds * k
        last_end = run.end if last_end is None else max(last_end, run.end)
    return total


def layout_axis(runs: list[Run], origin: float = 0.0, width: float = PLOT_W) -> Axis:
    """Place the runs left to right from `origin`; the largest scale that fits `width`."""
    runs = sorted(runs, key=lambda r: (r.start, r.end))
    low, high = 0.0, 50.0
    for _ in range(40):
        mid = (low + high) / 2
        low, high = (mid, high) if _total_width(runs, mid) <= width else (low, mid)
    k = low
    placed: list[Placed] = []
    breaks: list[tuple[float, float, float]] = []
    x, last_end = origin, None
    for run in runs:
        if last_end is not None:
            gap = max(0.0, (run.start - last_end).total_seconds())
            start_x = x
            x += _gap_px(gap, k)
            if gap > BREAK_SECONDS:
                breaks.append((start_x, gap, x))
        bar = MIN_BAR + run.seconds * k
        placed.append(Placed(run, x, bar))
        x += bar
        last_end = run.end if last_end is None else max(last_end, run.end)
    return Axis(placed, breaks, k, max(origin + width, x))


def _lane_roles(runs: list[Run]) -> list[str]:
    return sorted({r.role for r in runs}, key=lambda role: (LANE_ORDER.get(role, 99), role))


def _lane_spec(runs: list[Run], role: str) -> str:
    """Canonical spec of the newest run of the role; `+n` when other models also ran."""
    mine = sorted((r for r in runs if r.role == role), key=lambda r: r.end)
    efforts = {(r.adapter, r.model): r.effort for r in mine if r.effort}
    specs = list(
        dict.fromkeys(
            modelspec.legacy_label(r.adapter, r.model, efforts.get((r.adapter, r.model), ""))
            for r in reversed(mine)
        )
    )
    return specs[0] + (f" +{len(specs) - 1}" if len(specs) > 1 else "") if specs else ""


def _clock(moment: datetime, tz: tzinfo, with_date: bool) -> str:
    local = moment.astimezone(tz)
    return local.strftime("%m-%d %H:%M" if with_date else "%H:%M")


def _pr_number(url: str) -> str:
    match = re.search(r"/pull/(\d+)", url)
    return match.group(1) if match else ""


def run_target(run: Run, repo_url: str) -> tuple[str, str]:
    """(url, what it opens) for a bar, most specific first; ('', '') when nothing is known.

    A recorded URL (a review), then the pushed commit, then the run's pull request, then the
    ticket issue. Old records have no URL or commit, so they land on the PR or the issue.
    """
    pr = _pr_number(run.pr_url)
    if run.url:
        number = _pr_number(run.url) or pr
        kind = "review" if "pullrequestreview" in run.url else "comment"
        return run.url, f"PR #{number} {kind}" if number else "link"
    if run.sha and repo_url:
        return f"{repo_url}/commit/{run.sha}", f"commit {run.sha[:7]}"
    if run.pr_url:
        return run.pr_url, f"PR #{pr}" if pr else "pull request"
    if run.stream != PROJECT_STREAM and repo_url:
        return f"{repo_url}/issues/{run.stream}", f"issue #{run.stream}"
    return "", ""


def _tooltip(run: Run, tz: tzinfo, opens: str = "") -> str:
    where = f" round {run.round}" if run.role in {"implementer", "reviewer"} else ""
    stamp = ("about " if run.estimated else "") + _clock(run.start, tz, True)
    return (
        f"{run.role}{where} | {run.spec} | {format_duration(run.seconds)} "
        f"| in {run.input_tokens:,} out {run.output_tokens:,} | {run.status} | {stamp}"
        + (" | time estimated, step times were not recorded" if run.estimated else "")
        + (f" | opens {opens}" if opens else "")
    )


def _bar(placed: Placed, y: float, tz: tzinfo, repo_url: str = "") -> str:
    run = placed.run
    border = role_color(run.role)
    stripes = ""
    if run.status in HALT_OUTCOMES:
        paint = (
            f'fill="{border}" fill-opacity="0.18" stroke="{HALT_COLOR}" stroke-width="2" '
            'stroke-dasharray="4 2"'
        )
    elif run.status == "changes_requested":
        paint = f'fill="#FFFFFF" stroke="{border}" stroke-width="1.2"'
        stripes = hatch_path(placed.x, y, placed.w, BAR_H, border)
    else:
        paint = f'fill="{border}"'
    opacity = ' opacity="0.8"' if run.estimated else ""
    label = stripes
    if run.role in {"implementer", "reviewer"} and placed.w >= 14:
        label += (
            f'<text x="{placed.x + placed.w / 2:.1f}" y="{y + BAR_H / 2 + 3.6:.1f}" '
            f'text-anchor="middle" font-size="10.5" font-weight="700" fill="{INK}" '
            f'stroke="#FFFFFF" stroke-width="3" paint-order="stroke">{run.round}</text>'
        )
    url, opens = run_target(run, repo_url)
    bar = (
        f'<g class="bar" data-role="{esc(run.role)}" data-status="{esc(run.status)}">'
        f"<title>{esc(_tooltip(run, tz, opens))}</title>"
        f'<rect x="{placed.x:.1f}" y="{y:.1f}" width="{placed.w:.1f}" height="{BAR_H}" rx="3" '
        f"{paint}{opacity}/>{label}</g>"
    )
    if not url:
        return bar
    return (
        f'<a class="barlink" href="{esc(url)}" target="_blank" rel="noopener noreferrer" '
        f'aria-label="{esc(f"{run.role}: opens {opens}")}">{bar}</a>'
    )


def _handoffs(axis: Axis, centers: dict[str, float]) -> str:
    out = []
    for before, after in zip(axis.placed, axis.placed[1:], strict=False):
        if before.run.role == after.run.role:
            continue
        x1, y1 = before.x + before.w, centers[before.run.role]
        x2, y2 = after.x, centers[after.run.role]
        out.append(
            f'<path class="handoff" d="M{x1:.1f} {y1:.1f} L{x2:.1f} {y2:.1f}" fill="none" '
            f'stroke="#7B8794" stroke-width="1"/>'
            f'<polygon points="{x2:.1f},{y2:.1f} {x2 - 4.5:.1f},{y2 - 2.6:.1f} '
            f'{x2 - 4.5:.1f},{y2 + 2.6:.1f}" fill="#7B8794"/>'
        )
    return "".join(out)


def _span(seconds: int) -> str:
    if seconds < 60:
        return f"{seconds}s"
    return f"{seconds // 60}m" if seconds < 3600 else f"{seconds // 3600}h"


def _scale_bar(k: float, y: float, x0: float) -> str:
    seconds = next((s for s in SCALE_STEPS if 36 <= s * k <= 160), None)
    if seconds is None or k <= 0:
        return ""
    return (
        f'<g class="scale"><line x1="{x0}" y1="{y}" x2="{x0 + seconds * k:.1f}" y2="{y}" '
        f'stroke="{MUTED}" stroke-width="1.5"/>'
        f'<text x="{x0 + seconds * k + 6:.1f}" y="{y + 3.6}" font-size="10" fill="{MUTED}">'
        f"bar length: {esc(_span(seconds))}</text></g>"
    )


def _time_marks(axis: Axis, y: float, tz: tzinfo) -> str:
    """Clock time under the first bar and after every cut, with the idle time of the cut."""
    if not axis.placed:
        return ""
    out = []
    first = axis.placed[0]
    shown = first.run.start.astimezone(tz).date()
    out.append(
        f'<text x="{first.x:.1f}" y="{y}" font-size="10" fill="{MUTED}">'
        f"{esc(_clock(first.run.start, tz, True))}</text>"
    )
    by_x = {round(p.x, 1): p for p in axis.placed}
    for left, gap, right in axis.breaks:
        nxt = by_x.get(round(right, 1))
        stamp = ""
        if nxt:
            day = nxt.run.start.astimezone(tz).date()
            stamp = _clock(nxt.run.start, tz, day != shown)
            shown = day
        mid = (left + right) / 2
        out.append(
            f'<text x="{mid:.1f}" y="{y}" text-anchor="middle" font-size="9.5" fill="{MUTED}">'
            f"idle {esc(format_duration(gap))}</text>"
            f'<text x="{mid:.1f}" y="{y + 13}" text-anchor="middle" font-size="10" '
            f'fill="{MUTED}">{esc(stamp)}</text>'
        )
    return "".join(out)


def ticket_svg(runs: list[Run], tz: tzinfo, repo_url: str = "") -> str:
    axis = layout_axis(runs, origin=LABEL_W)
    roles = _lane_roles(runs)
    height = TOP + len(roles) * LANE_H + AXIS_H
    width = axis.width + 10
    centers = {role: TOP + i * LANE_H + LANE_H / 2 for i, role in enumerate(roles)}
    lanes = []
    for i, role in enumerate(roles):
        y = TOP + i * LANE_H
        if i % 2 == 0:
            lanes.append(
                f'<rect x="0" y="{y}" width="{width:.0f}" height="{LANE_H}" fill="#F4F6F9"/>'
            )
        lanes.append(
            f'<text x="10" y="{y + 16}" font-size="11.5" font-weight="600" '
            f'fill="{role_color(role)}">{esc(role)}</text>'
            f'<text class="lane-spec" x="10" y="{y + 29}" font-size="9" fill="{MUTED}">'
            f"{esc(_lane_spec(runs, role))}</text>"
        )
    bars = "".join(_bar(p, centers[p.run.role] - BAR_H / 2, tz, repo_url) for p in axis.placed)
    axis_y = TOP + len(roles) * LANE_H
    cuts = "".join(
        f'<rect x="{a:.1f}" y="{TOP}" width="{b - a:.1f}" height="{len(roles) * LANE_H}" '
        f'fill="#FFFFFF" opacity="0.8"/>'
        f'<path d="M{a:.1f} {TOP}V{axis_y}M{b:.1f} {TOP}V{axis_y}" stroke="{MUTED}" '
        f'stroke-dasharray="2 3" stroke-width="1" fill="none"/>'
        for a, _, b in axis.breaks
    )
    return (
        f'<svg class="lanes" viewBox="0 0 {width:.0f} {height}" role="img" '
        'aria-label="Runs of one ticket per role over time">'
        f"{''.join(lanes)}{cuts}{_handoffs(axis, centers)}{bars}"
        f'<line x1="{LABEL_W}" y1="{axis_y + 2}" x2="{width - 10:.0f}" y2="{axis_y + 2}" '
        f'stroke="{LINE}"/>{_time_marks(axis, axis_y + 16, tz)}'
        f"{_scale_bar(axis.px_per_second, axis_y + 46, LABEL_W)}</svg>"
    )


def legend() -> str:
    providers = (
        '<span class="legend-item">Bar colour is the role, as in the handoff chips above; '
        "the model spec is under the role name.</span>"
    )
    return (
        f'<div class="legend">{providers}</div><div class="legend">'
        '<span class="legend-item"><span class="swatch solid"></span>approved or finished</span>'
        '<span class="legend-item"><span class="swatch hatched"></span>changes requested</span>'
        '<span class="legend-item"><span class="swatch halted"></span>halted or failed</span>'
        '<span class="legend-item"><span class="swatch line" style="border-color:#7B8794"></span>'
        "handoff to the next run</span></div>"
    )


@dataclass(frozen=True)
class TicketRow:
    stream: str
    title: str
    outcome: str
    runs: list[Run]
    last: datetime


def ticket_outcome(
    records: list[TicketRunMetric], known: dict[str, TicketStatus], stream: str
) -> str:
    item = known.get(stream)
    if item is not None and item.status == "done":
        return "merged"
    ordered = sorted(records, key=lambda r: r.timestamp)
    if any(r.decision == "defer" for r in ordered):
        return "deferred"
    if ordered and ordered[-1].outcome in HALT_OUTCOMES:
        return "halted"
    return "open"


def ticket_rows(
    records: list[TicketRunMetric], runs: list[Run], known: dict[str, TicketStatus]
) -> list[TicketRow]:
    """Tickets with recorded runs in the window, newest activity first; non-ticket runs last."""
    by_stream: dict[str, list[Run]] = {}
    for run in runs:
        by_stream.setdefault(run.stream, []).append(run)
    rows = []
    for stream, items in by_stream.items():
        mine = [r for r in records if stream_of(r) == stream]
        item = known.get(stream)
        if stream == PROJECT_STREAM:
            title = "Role runs outside any ticket (slicing, test authoring)"
        elif item is not None:
            title = strip_ticket_prefix(item.title)
        else:
            named = [r.issue_title for r in mine if r.kind in {"ticket", "task"}]
            title = strip_ticket_prefix(named[-1]) if named else f"Issue #{stream}"
        rows.append(
            TicketRow(
                stream,
                title if len(title) <= 96 else title[:93].rstrip() + "...",
                "" if stream == PROJECT_STREAM else ticket_outcome(mine, known, stream),
                items,
                max(r.end for r in items),
            )
        )
    rows.sort(key=lambda r: (r.stream == PROJECT_STREAM, -r.last.timestamp(), r.stream))
    return rows


def ticket_details(row: TicketRow, tz: tzinfo) -> str:
    active = sum(r.seconds for r in row.runs)
    label = (
        "" if row.stream == PROJECT_STREAM else f'<span class="tk-num">#{esc(row.stream)}</span>'
    )
    badge = ""
    if row.outcome:
        text, key = OUTCOME_STYLE[row.outcome]
        _, border, ink, tint = STATUS_STYLE[key]
        badge = (
            f'<span class="badge" style="background:{tint};color:{ink};border-color:{border}">'
            f"{esc(text)}</span>"
        )
    tokens = sum(r.input_tokens + r.output_tokens for r in row.runs)
    estimated = any(r.estimated for r in row.runs)
    note = (
        '<p class="hint">Some bars sit at estimated times: those runs were recorded before step '
        "end times existed, so their steps are stacked back to back up to the run timestamp.</p>"
        if estimated
        else ""
    )
    return (
        f'<details class="ticket" data-ticket="{esc(row.stream)}"><summary>{label}'
        f'<span class="tk-title">{esc(row.title)}</span>'
        f'<span class="tk-meta">{esc(format_duration(active))} active, {len(row.runs)} runs, '
        f"{esc(format_tokens(tokens))} tokens</span>{badge}</summary>"
        f"{ticket_svg(row.runs, tz)}{note}</details>"
    )
