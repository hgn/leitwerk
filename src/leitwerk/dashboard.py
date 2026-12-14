"""The HTML project dashboard: one self-contained page with tabs.

The page reads one `ProjectSnapshot` and shows all of it. Collection raises `DataError` when a
source cannot be read completely, so a page that renders is a page that is complete (or says so
in the data completeness footer of every tab).
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from leitwerk import __version__
from leitwerk.dashbase import esc
from leitwerk.dashlinks import SYMBOLS, Links
from leitwerk.dashlogo import favicon_link
from leitwerk.dashmile import milestones, ticket_flow
from leitwerk.dashmodel import milestone_groups, ticket_flows
from leitwerk.dashover import mode_banner, overview, project
from leitwerk.dashparts import Ctx
from leitwerk.dashtrace import traceability
from leitwerk.dashusage import agents, usage
from leitwerk.metrics import metric_local_time
from leitwerk.status import ProjectSnapshot

FACTORY_DASHBOARDS_DIR = Path.home() / ".local/share/leitwerk"
ASSETS = Path(__file__).parent / "dashassets"
TABS = (
    ("overview", "Overview"),
    ("milestones", "Milestones"),
    ("ticketflow", "Ticket flow"),
    ("agents", "Agents"),
    ("traceability", "Traceability"),
    ("usage", "Usage"),
    ("project", "Project"),
)


def _stamp(value: str, now: datetime, fmt: str) -> str:
    moment = metric_local_time(value, now.tzinfo)
    return moment.strftime(fmt) if moment else ""


def render_dashboard_html(snap: ProjectSnapshot, *, now: datetime | None = None) -> str:
    """Render the single-file, offline project status report."""
    ref_now = now or datetime.now(UTC).astimezone()
    ctx = Ctx(
        snap,
        Links(snap.repo_url, snap.repo_root, snap.completeness.metrics_base),
        ref_now,
        ticket_flows(snap.metrics),
        milestone_groups(snap),
    )
    bodies = {
        "overview": overview(ctx),
        "milestones": milestones(ctx),
        "ticketflow": ticket_flow(ctx),
        "agents": agents(ctx),
        "traceability": traceability(ctx),
        "usage": usage(ctx),
        "project": project(ctx),
    }
    nav = "".join(
        f'<a class="tab" data-tab="{key}" href="#{key}">{label}</a>' for key, label in TABS
    )
    panels = "".join(
        f'<section class="panel" id="p-{key}"><div class="panel-in">{bodies[key]}</div></section>'
        for key, _ in TABS
    )
    generated = _stamp(snap.generated_at, ref_now, "%H:%M")
    newest = _stamp(snap.completeness.metric_newest, ref_now, "%m-%d %H:%M")
    live = f"generated {generated}" + (f", newest run {newest}" if newest else ", no runs")
    css = (ASSETS / "dashboard.css").read_text(encoding="utf-8")
    js = (ASSETS / "dashboard.js").read_text(encoding="utf-8")
    logo = snap.logo_svg or '<span class="logo"></span>'
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f"<title>{esc(snap.repo_name)}: Project Status</title>{favicon_link(snap.logo_svg)}"
        f"<style>{css}</style>"
        f"<noscript><style>.panel{{display:block}}</style></noscript></head><body>{SYMBOLS}"
        f'<header class="top"><div class="top-in"><div class="brand">{logo}'
        f'<div><h1>{esc(snap.repo_name)}</h1><div class="sub">Project status &middot; Leitwerk '
        f"{esc(__version__)} &middot; "
        f"baseline {esc(snap.baseline_name or 'not frozen')}</div></div>"
        f'</div><div class="meta"><span class="pill live"><i></i>{esc(live)}</span></div></div>'
        f'{mode_banner(ctx)}<nav class="tabs">{nav}</nav></header><main>{panels}</main>'
        f"<script>{js}</script></body></html>\n"
    )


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
