"""Small HTML pieces every tab uses: numbers, bars, pills, the heat mark and the footer."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, tzinfo

from leitwerk.dashbase import esc
from leitwerk.dashlinks import Links, icon
from leitwerk.dashmodel import (
    STATE_LABEL,
    STATES,
    MilestoneGroup,
    TicketFlow,
    state_of,
)
from leitwerk.metrics import format_duration, metric_local_time
from leitwerk.models import strip_ticket_prefix
from leitwerk.status import ProjectSnapshot, TicketStatus

ROLE_COLORS = {
    "planner": "#2563eb",
    "implementer": "#c026d3",
    "reviewer": "#0d9488",
    "specifier": "#0891b2",
    "ticket-slicer": "#ca8a04",
    "spec-auditor": "#64748b",
    "auditor": "#64748b",
    "component-test-author": "#ea580c",
    "test author": "#ea580c",
    "holdout-test-author": "#9a3412",
    "holdout author": "#9a3412",
    "discoverer": "#15803d",
    "discovery-auditor": "#7c3aed",
    "researcher": "#be185d",
}
_FALLBACK = ("#7c3aed", "#be123c", "#047857", "#b45309", "#4338ca", "#0f766e")


def role_color(role: str) -> str:
    if role in ROLE_COLORS:
        return ROLE_COLORS[role]
    return _FALLBACK[sum(map(ord, role)) % len(_FALLBACK)]


def chev() -> str:
    return (
        '<button type="button" class="chev-btn" aria-label="Expand or collapse">'
        '<span class="chev"></span></button>'
    )


def money(value: float | None) -> str:
    return "n/a" if value is None else f"${value:,.2f}"


def short_time(seconds: float) -> str:
    total = max(0, round(seconds))
    hours, rest = divmod(total, 3600)
    mins, secs = divmod(rest, 60)
    if hours:
        return f"{hours}h {mins:02d}m"
    return f"{mins}m {secs:02d}s" if mins else f"{secs}s"


def tokens(count: int) -> str:
    if count >= 1_000_000:
        return f"{count / 1_000_000:.1f}M"
    if count >= 1_000:
        return f"{count / 1_000:.1f}k"
    return str(count)


def metrics_text(cost: float, seconds: float, count: int) -> str:
    return f"{money(cost if cost else 0.0)} &middot; {short_time(seconds)} &middot; {tokens(count)}"


def pbar(counts: dict[str, int], extra: str = "") -> str:
    total = sum(counts.values())
    segments = "".join(
        f'<i class="s-{s}" style="width:{counts[s] / total * 100:.2f}%" '
        f'title="{STATE_LABEL[s]}: {counts[s]}"></i>'
        for s in STATES
        if counts.get(s) and total
    )
    return f'<div class="pbar{extra}">{segments}</div>'


def count_pills(counts: dict[str, int]) -> str:
    names = {"open": "open", "progress": "in progress", "review": "in review", "done": "done"}
    return "".join(
        f'<span class="cnt s-{s}"><b>{counts[s]}</b> {names.get(s, "blocked")}</span>'
        for s in STATES
        if counts.get(s)
    )


def tile(label: str, value: str, note: str = "", cls: str = "") -> str:
    return (
        f'<div class="tile {cls}"><div class="tl">{esc(label)}</div><div class="tv">{value}</div>'
        f'<div class="ts">{note}</div></div>'
    )


def heat(flow: TicketFlow | None) -> str:
    level = flow.level if flow else 0
    cells = "".join(f'<i class="on h{level}"></i>' if n < level else "<i></i>" for n in range(4))
    if not flow or not level:
        return f'<span class="heat" title="no tokens recorded">{cells}</span>'
    tip = f"{flow.share * 100:.0f}% of the ticket with the most tokens. Driver: {flow.driver_text}."
    return f'<span class="heat" title="{esc(tip)}">{cells}</span>'


def kind_pill(kind: str) -> str:
    return f'<span class="kind k-{esc(kind)}">{esc(kind)}</span>'


def mx(value: str, label: str) -> str:
    return f'<span class="mx"><b>{value}</b><small>{esc(label)}</small></span>'


def issue_icon(links: Links, item: TicketStatus) -> str:
    return icon(item.url or links.issue(item.number), f"Issue #{item.number} on GitHub")


def state_badge(item: TicketStatus, flow_state: str | None = None) -> str:
    key = flow_state or state_of(item)
    text = {"done": "merged"}.get(key, STATE_LABEL[key].lower())
    if key == "done" and not item.closed:
        text = "done"
    return f'<span class="badge s-{key}">{text}</span>'


def title_of(item: TicketStatus) -> str:
    return strip_ticket_prefix(item.title)


def _count(label: str, value: int | str, note: str, state: str, url: str = "") -> str:
    inner = f"{esc(label)} {value} <small>{esc(note)}</small>" if note else f"{esc(label)} {value}"
    if url:
        return f'<a class="{state}" href="{esc(url)}" target="_blank" rel="noopener">{inner}</a>'
    return f'<span class="{state}">{inner}</span>'


def footer(
    snap: ProjectSnapshot,
    links: Links,
    shown: str,
    complete: bool,
    now: datetime,
) -> str:
    c = snap.completeness
    if not c.github:
        gh = [_count("GitHub", "not read", "offline: no issues, PRs or milestones", "bad")]
    else:
        issues_ok = c.issues == c.issues_expected
        prs_ok = c.prs == c.prs_expected
        gh = [
            _count(
                "Issues",
                c.issues,
                f"open {c.issues_open}, closed {c.issues_closed}",
                "ok" if issues_ok else "bad",
                links.query("issues", "is:issue"),
            ),
            _count(
                "Pull requests",
                c.prs,
                f"merged {c.prs_merged}, open {c.prs_open}"
                + (f", closed {c.prs_closed}" if c.prs_closed else ""),
                "ok" if prs_ok else "bad",
                links.query("pulls", "is:pr"),
            ),
            _count(
                "Milestones",
                c.milestones,
                "+ no milestone",
                "ok",
                links.gh("milestones?state=all"),
            ),
            _count(
                "Slices",
                c.slices,
                f"other {c.other}, internal {c.internal}",
                "ok",
                links.query("issues", "label:type:slice"),
            ),
        ]
    notes = []
    if c.metric_duplicates:
        notes.append(f"{c.metric_duplicates} duplicates merged")
    if c.metric_undated:
        notes.append(f"{c.metric_undated} undated, shown as undated")
    if c.metric_skipped_files:
        notes.append(f"{c.metric_skipped_files} files of other projects not counted")
    newest = _stamp(c.metric_newest, now)
    metric = _count(
        "Metric files",
        len(c.metric_files),
        f"{c.metric_records} records, newest {newest or 'none'}"
        + (", " + ", ".join(notes) if notes else ""),
        "ok",
        links.disk(c.metrics_base) if c.metrics_base else "",
    )
    flags = []
    if c.unknown_status_labels:
        flags.append(
            _count("Unknown status labels", c.unknown_status_labels, "issues flagged", "warn")
        )
    here = _count("Shown here", "", shown, "ok" if complete else "bad")
    age = _age(c.metric_newest, now)
    pages = f" ({c.pages} pages)" if c.pages else ""
    stamp = now.strftime("%Y-%m-%d %H:%M %Z").strip()
    return (
        '<footer class="comp"><div class="comp-title">Data completeness</div><div class="comp-row">'
        + "".join([*gh, metric, *flags, here])
        + '</div><div class="comp-note">'
        + ("All GitHub sources fully paginated, state all" + pages + ". " if c.github else "")
        + f"Generated {esc(stamp)}{esc(age)}.</div></footer>"
    )


def _stamp(value: str, now: datetime) -> str:
    moment = metric_local_time(value, now.tzinfo)
    return moment.strftime("%Y-%m-%d %H:%M") if moment else ""


def _age(value: str, now: datetime) -> str:
    moment = metric_local_time(value, now.tzinfo)
    if not moment:
        return ""
    return f", {format_duration((now - moment).total_seconds())} after the newest run"


@dataclass(frozen=True)
class Ctx:
    snap: ProjectSnapshot
    links: Links
    now: datetime
    flows: dict[str, TicketFlow]
    groups: list[MilestoneGroup]

    @property
    def tz(self) -> tzinfo:
        return self.now.tzinfo or UTC

    def footer(self, shown: str, complete: bool = True) -> str:
        return footer(self.snap, self.links, shown, complete, self.now)
