from __future__ import annotations

import html
import json
import re
import subprocess
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

from leitwerk.config import factory_state_dir, load_budgets_config, load_product_profile
from leitwerk.gates import has_open_questions
from leitwerk.metrics import (
    TicketRunMetric,
    format_cost,
    format_duration,
    format_kpi_dashboard,
    format_tokens,
    load_ticket_metrics,
)
from leitwerk.models import BaselineLock, HlrFile, HoldoutManifest, RequirementsFile

FACTORY_DASHBOARDS_DIR = Path.home() / ".local/share/leitwerk/dashboards"
_REQ_ID_RE = re.compile(r"\bREQ-\d{4}\b")
_TICKET_BRANCH_RE = re.compile(r"^ticket/gh-(\d+)$")


@dataclass(frozen=True)
class TicketStatus:
    number: str
    title: str
    state: str
    status: str
    url: str
    req_ids: tuple[str, ...] = ()
    pr_number: str | None = None
    pr_url: str | None = None


@dataclass(frozen=True)
class ReqStatus:
    req_id: str
    parent_id: str
    title: str
    verification: str
    status: str
    tickets: tuple[str, ...] = ()


@dataclass(frozen=True)
class HlrStatus:
    hlr_id: str
    title: str
    status: str
    req_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class ProjectSnapshot:
    repo_name: str
    generated_at: str
    language: str
    baseline_name: str | None
    spec_open_questions: bool
    component_test_files: int
    holdout_test_count: int
    phase_index: int
    phase_name: str
    next_action: str
    next_command: str
    hlrs: tuple[HlrStatus, ...] = ()
    reqs: tuple[ReqStatus, ...] = ()
    tickets: tuple[TicketStatus, ...] = ()
    metrics: tuple[TicketRunMetric, ...] = field(default_factory=tuple)
    github_connected: bool = False
    runtime_backend: str = "podman"
    flight_level: str = "manual"
    flight_max_parallel: int = 1


PHASES: tuple[str, ...] = (
    "HLR Authoring",
    "Spec & Gate 1 Freeze",
    "Slicing & Blind Tests",
    "Build Vertical Slices",
    "Exit Gate & Release",
)


def _derive_ticket_status(state: str, labels: set[str], has_open_pr: bool) -> str:
    if state.upper() == "CLOSED" or "status:done" in labels:
        return "done"
    if "gate:halt" in labels or "status:blocked" in labels:
        return "halted"
    if "status:in-review" in labels or has_open_pr:
        return "in-review"
    if "status:in-progress" in labels:
        return "in-progress"
    return "open"


def _aggregate_status(statuses: list[str]) -> str:
    if not statuses:
        return "open"
    if all(s == "done" for s in statuses):
        return "done"
    if any(s == "halted" for s in statuses):
        return "halted"
    if any(s in {"in-review", "in-progress", "done"} for s in statuses):
        return "in-review" if any(s == "in-review" for s in statuses) else "in-progress"
    return "open"


def _count_holdout_tests(repo_root: Path) -> int:
    proc = subprocess.run(
        ["git", "-C", str(repo_root), "show", "holdout/main:manifest.yaml"],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0 or not proc.stdout.strip():
        return 0
    try:
        manifest = HoldoutManifest.model_validate(yaml.safe_load(proc.stdout) or {})
        return len(manifest.tests)
    except Exception:
        return 0


def _fetch_github_slices_and_prs(
    repo_root: Path,
) -> tuple[bool, list[dict[str, Any]], dict[str, tuple[str, str]]]:
    issues_proc = subprocess.run(
        [
            "gh",
            "issue",
            "list",
            "--state",
            "all",
            "--label",
            "type:slice",
            "--limit",
            "200",
            "--json",
            "number,title,state,labels,url,body",
        ],
        cwd=str(repo_root),
        capture_output=True,
        text=True,
        check=False,
    )
    if issues_proc.returncode != 0:
        return False, [], {}

    raw_issues: list[dict[str, Any]] = json.loads(issues_proc.stdout or "[]")
    prs_proc = subprocess.run(
        [
            "gh",
            "pr",
            "list",
            "--state",
            "open",
            "--limit",
            "100",
            "--json",
            "number,headRefName,url",
        ],
        cwd=str(repo_root),
        capture_output=True,
        text=True,
        check=False,
    )
    pr_by_issue: dict[str, tuple[str, str]] = {}
    if prs_proc.returncode == 0 and prs_proc.stdout.strip():
        for pr in json.loads(prs_proc.stdout):
            head = str(pr.get("headRefName", ""))
            match = _TICKET_BRANCH_RE.match(head)
            if match:
                pr_by_issue[match.group(1)] = (str(pr["number"]), str(pr["url"]))
    return True, raw_issues, pr_by_issue


def _compute_phase_and_next(
    *,
    hlr_count: int,
    baseline_name: str | None,
    spec_open_questions: bool,
    component_test_files: int,
    holdout_test_count: int,
    tickets: list[TicketStatus],
) -> tuple[int, str, str, str]:
    if hlr_count == 0:
        return (
            1,
            PHASES[0],
            "Draft high-level requirements in specs/hlr.yaml (4 to 6 crisp HLRs for Baseline 1).",
            "agy -i \"Help me draft specs/hlr.yaml using /grill-me.\"",
        )
    if baseline_name is None or spec_open_questions:
        return (
            2,
            PHASES[1],
            "Complete specs via specifier grilling, run consistency-check, and freeze Gate 1.",
            "leitwerk gate entry --baseline baseline-1",
        )
    if not tickets or (component_test_files == 0 and holdout_test_count == 0):
        return (
            3,
            PHASES[2],
            "Slice frozen specs into vertical GitHub issues and author blind tests.",
            "leitwerk run ticket-slicer --skill slice-tickets "
            "--prompt \"Slice frozen specs/ into vertical tickets.\"",
        )

    halted = [t for t in tickets if t.status == "halted"]
    in_review = [t for t in tickets if t.status == "in-review"]
    in_progress = [t for t in tickets if t.status == "in-progress"]
    open_tickets = [t for t in tickets if t.status == "open"]

    if in_review:
        first = in_review[0]
        if first.pr_number:
            return (
                4,
                PHASES[3],
                f"Inspect and merge PR #{first.pr_number} for Issue #{first.number}.",
                f"gh pr view {first.pr_number} --web",
            )
        return (
            4,
            PHASES[3],
            f"Check review status for Issue #{first.number}.",
            f"gh issue view {first.number} --web",
        )
    if halted:
        first = halted[0]
        return (
            4,
            PHASES[3],
            f"Resolve HALT on Issue #{first.number}, remove gate:halt, and re-run.",
            f"gh issue view {first.number} --web",
        )
    if in_progress:
        first = in_progress[0]
        return (
            4,
            PHASES[3],
            f"Continue or re-run in-progress Issue #{first.number}.",
            f"leitwerk ticket --issue {first.number} --no-auto-merge",
        )
    if open_tickets:
        first = open_tickets[0]
        return (
            4,
            PHASES[3],
            f"Build next vertical slice: Issue #{first.number} ({first.title}).",
            f"leitwerk ticket --issue {first.number} --no-auto-merge",
        )

    return (
        5,
        PHASES[4],
        f"All slices for {baseline_name} are done. Trigger Exit Gate and human Release.",
        f"gh workflow run release.yml -f milestone={baseline_name} -f release_tag=v0.1.0",
    )


def collect_project_snapshot(
    repo_root: Path,
    *,
    include_github: bool = True,
    metrics_dir: Path | None = None,
) -> ProjectSnapshot:
    specs_dir = repo_root / "specs"
    hlr_file = HlrFile.model_validate(
        yaml.safe_load((specs_dir / "hlr.yaml").read_text(encoding="utf-8")) or {}
    )
    req_file = RequirementsFile.model_validate(
        yaml.safe_load((specs_dir / "requirements.yaml").read_text(encoding="utf-8")) or {}
    )
    lock_path = specs_dir / "baseline.lock.json"
    baseline_name: str | None = None
    if lock_path.is_file():
        lock = BaselineLock.model_validate(json.loads(lock_path.read_text(encoding="utf-8")))
        baseline_name = lock.baseline

    spec_md = specs_dir / "spec.md"
    spec_open = has_open_questions(spec_md) if spec_md.is_file() else True

    language = "unconfigured"
    if (factory_state_dir(repo_root) / "config/product.toml").is_file():
        language = load_product_profile(repo_root).product.display_languages

    runtime_backend = "podman"
    flight_level = "manual"
    flight_parallel = 1
    if (factory_state_dir(repo_root) / "config/budgets.toml").is_file():
        b_cfg = load_budgets_config(repo_root)
        runtime_backend = b_cfg.container.runtime
        flight_level = b_cfg.flight.level
        flight_parallel = b_cfg.flight.max_parallel

    comp_dir = repo_root / "tests/component"
    comp_files = (
        len(
            [
                p
                for p in comp_dir.rglob("*")
                if p.is_file()
                and p.name != "README.md"
                and not any(part in {"__pycache__", ".pytest_cache"} for part in p.parts)
            ]
        )
        if comp_dir.is_dir()
        else 0
    )
    holdout_count = _count_holdout_tests(repo_root)

    gh_connected = False
    tickets: list[TicketStatus] = []
    if include_github:
        gh_connected, raw_issues, pr_by_issue = _fetch_github_slices_and_prs(repo_root)
        for item in sorted(raw_issues, key=lambda x: int(x["number"])):
            num = str(item["number"])
            labels = {str(lbl["name"]) for lbl in item.get("labels", [])}
            pr_info = pr_by_issue.get(num)
            req_ids = tuple(sorted(set(_REQ_ID_RE.findall(str(item.get("body", ""))))))
            tickets.append(
                TicketStatus(
                    number=num,
                    title=str(item["title"]),
                    state=str(item["state"]),
                    status=_derive_ticket_status(str(item["state"]), labels, pr_info is not None),
                    url=str(item.get("url", "")),
                    req_ids=req_ids,
                    pr_number=pr_info[0] if pr_info else None,
                    pr_url=pr_info[1] if pr_info else None,
                )
            )

    tickets_by_req: dict[str, list[TicketStatus]] = {}
    for t in tickets:
        for req_id in t.req_ids:
            tickets_by_req.setdefault(req_id, []).append(t)

    req_statuses: list[ReqStatus] = []
    reqs_by_hlr: dict[str, list[ReqStatus]] = {}
    for req in req_file.requirements:
        linked = tickets_by_req.get(req.id, [])
        r_status = _aggregate_status([t.status for t in linked])
        rs = ReqStatus(
            req_id=req.id,
            parent_id=req.parent_id,
            title=req.title,
            verification=req.verification,
            status=r_status,
            tickets=tuple(f"#{t.number}" for t in linked),
        )
        req_statuses.append(rs)
        reqs_by_hlr.setdefault(req.parent_id, []).append(rs)

    hlr_statuses: list[HlrStatus] = []
    for hlr in hlr_file.hlr:
        children = reqs_by_hlr.get(hlr.id, [])
        h_status = _aggregate_status([r.status for r in children])
        hlr_statuses.append(
            HlrStatus(
                hlr_id=hlr.id,
                title=hlr.title,
                status=h_status,
                req_ids=tuple(r.req_id for r in children),
            )
        )

    phase_idx, phase_name, next_action, next_cmd = _compute_phase_and_next(
        hlr_count=len(hlr_statuses),
        baseline_name=baseline_name,
        spec_open_questions=spec_open,
        component_test_files=comp_files,
        holdout_test_count=holdout_count,
        tickets=tickets,
    )
    metrics = tuple(load_ticket_metrics(repo_root, metrics_dir=metrics_dir))

    return ProjectSnapshot(
        repo_name=repo_root.resolve().name,
        generated_at=datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        language=language,
        baseline_name=baseline_name,
        spec_open_questions=spec_open,
        component_test_files=comp_files,
        holdout_test_count=holdout_count,
        phase_index=phase_idx,
        phase_name=phase_name,
        next_action=next_action,
        next_command=next_cmd,
        hlrs=tuple(hlr_statuses),
        reqs=tuple(req_statuses),
        tickets=tuple(tickets),
        metrics=metrics,
        github_connected=gh_connected,
        runtime_backend=runtime_backend,
        flight_level=flight_level,
        flight_max_parallel=flight_parallel,
    )


def _progress_bar(done: int, total: int, width: int = 12) -> str:
    if total <= 0:
        return "[" + "-" * width + "] 0% (0/0)"
    filled = round((done / total) * width)
    pct = round((done / total) * 100)
    return "[" + "#" * filled + "-" * (width - filled) + f"] {pct}% ({done}/{total})"


def format_status_text(snap: ProjectSnapshot) -> str:
    """Render concise plain-text terminal compass (no emoji)."""
    done_slices = sum(1 for t in snap.tickets if t.status == "done")
    total_slices = len(snap.tickets)
    done_reqs = sum(1 for r in snap.reqs if r.status == "done")

    lines = [
        f"FACTORY STATUS: {snap.repo_name} ({snap.language})",
        f"Phase {snap.phase_index}/5: {snap.phase_name}",
        f"Baseline: {snap.baseline_name or 'unfrozen'} | "
        f"Slices: {_progress_bar(done_slices, total_slices)} | "
        f"REQs: {done_reqs}/{len(snap.reqs)} done",
        f"Blind tests: {snap.component_test_files} component file(s), "
        f"{snap.holdout_test_count} holdout test(s) | "
        f"Runtime: {snap.runtime_backend} | "
        f"Flight level: {snap.flight_level} (parallel={snap.flight_max_parallel})",
    ]

    if snap.hlrs:
        lines.append("")
        lines.append("Requirements:")
        for h in snap.hlrs:
            lines.append(f"  [{h.status.upper():<11}] {h.hlr_id} {h.title}")
            for r in snap.reqs:
                if r.parent_id == h.hlr_id:
                    t_hint = f" ({', '.join(r.tickets)})" if r.tickets else ""
                    lines.append(f"      - [{r.status:<11}] {r.req_id}: {r.title}{t_hint}")

    if snap.tickets:
        lines.append("")
        lines.append("Slice Tickets:")
        for t in snap.tickets:
            pr_hint = f" -> PR #{t.pr_number}" if t.pr_number else ""
            lines.append(f"  [{t.status.upper():<11}] #{t.number} {t.title}{pr_hint}")

    if snap.metrics:
        total_runs = len(snap.metrics)
        fpy = round((sum(1 for m in snap.metrics if m.first_pass) / total_runs) * 100)
        tot_in = sum(m.input_tokens for m in snap.metrics)
        tot_out = sum(m.output_tokens for m in snap.metrics)
        tot_cost = sum(m.cost_usd for m in snap.metrics)
        lines.append("")
        lines.append(
            f"KPIs: {total_runs} run(s) | First-Pass Yield: {fpy}% | "
            f"Tokens: {format_tokens(tot_in)} in / {format_tokens(tot_out)} out | "
            f"Cost: {format_cost(tot_cost)}"
        )

    lines.extend(
        [
            "",
            f"NEXT ACTION: {snap.next_action}",
            f"RUN:         {snap.next_command}",
        ]
    )
    return "\n".join(lines)


def _mermaid_safe(text: str, limit: int = 32) -> str:
    cleaned = " ".join(text.replace('"', "'").replace("[", "(").replace("]", ")").split())
    return cleaned if len(cleaned) <= limit else cleaned[: limit - 3].rstrip() + "..."


def _mermaid_class(status: str) -> str:
    return {
        "done": "done",
        "in-review": "review",
        "in-progress": "progress",
        "halted": "halted",
    }.get(status, "open")


def build_traceability_mermaid(snap: ProjectSnapshot) -> str:
    if not snap.hlrs and not snap.tickets:
        return (
            "```mermaid\n"
            "flowchart LR\n"
            '  EMPTY["No HLRs or slices yet. Draft specs/hlr.yaml to begin."]\n'
            "```\n"
        )

    lines = [
        "```mermaid",
        "flowchart LR",
        "  classDef done fill:#DCFCE7,stroke:#059669,color:#065F46,stroke-width:2px;",
        "  classDef review fill:#FEF3C7,stroke:#D97706,color:#92400E,stroke-width:2px;",
        "  classDef progress fill:#DBEAFE,stroke:#1D4ED8,color:#1E40AF,stroke-width:2px;",
        "  classDef halted fill:#FEE2E2,stroke:#DC2626,color:#991B1B,stroke-width:2px;",
        "  classDef open fill:#F3F4F6,stroke:#6B7280,color:#374151,stroke-width:1.5px;",
    ]
    for h in snap.hlrs:
        hid = h.hlr_id.replace("-", "_")
        h_lbl = f"{h.hlr_id}: {_mermaid_safe(h.title)}"
        lines.append(f'  {hid}["{h_lbl}"]:::{_mermaid_class(h.status)}')
    for r in snap.reqs:
        rid = r.req_id.replace("-", "_")
        pid = r.parent_id.replace("-", "_")
        r_lbl = f"{r.req_id}: {_mermaid_safe(r.title)}"
        lines.append(f'  {rid}["{r_lbl}"]:::{_mermaid_class(r.status)}')
        lines.append(f"  {pid} --> {rid}")
    for t in snap.tickets:
        tid = f"GH_{t.number}"
        pr_suffix = f" / PR #{t.pr_number}" if t.pr_number else ""
        short_title = _mermaid_safe(t.title.removeprefix("[SLICE]").strip())
        label = f"Issue #{t.number}{pr_suffix}: {short_title}"
        lines.append(f'  {tid}["{label}"]:::{_mermaid_class(t.status)}')
        for req_id in t.req_ids:
            lines.append(f"  {req_id.replace('-', '_')} --> {tid}")
    lines.append("```")
    return "\n".join(lines) + "\n"


def format_mission_control_markdown(snap: ProjectSnapshot) -> str:
    """Render unified GitHub Mission Control issue (progress, Mermaid graph, tickets, KPIs)."""
    done_slices = sum(1 for t in snap.tickets if t.status == "done")
    total_slices = len(snap.tickets)
    done_reqs = sum(1 for r in snap.reqs if r.status == "done")

    stepper = " -> ".join(
        f"**[{idx}. {name}]**"
        if idx == snap.phase_index
        else (f"~~{idx}. {name}~~" if idx < snap.phase_index else f"{idx}. {name}")
        for idx, name in enumerate(PHASES, start=1)
    )

    ticket_rows = "\n".join(
        f"| [#{t.number}]({t.url}) | {t.title} | `{t.status}` "
        f"| {', '.join(f'`{r}`' for r in t.req_ids) or '-'} "
        f"| {f'[PR #{t.pr_number}]({t.pr_url})' if t.pr_url else '-'} |"
        for t in snap.tickets
    ) or "| - | No slice issues yet | - | - | - |"

    kpi_section = format_kpi_dashboard(snap.repo_name, list(snap.metrics))
    kpi_body = kpi_section.split("\n\n", 2)[-1] if "\n\n" in kpi_section else kpi_section

    return (
        f"# Factory Mission Control ({snap.repo_name})\n\n"
        f"> [!IMPORTANT]\n"
        f"> **Next Action:** {snap.next_action}\n"
        f"> ```bash\n"
        f"> {snap.next_command}\n"
        f"> ```\n\n"
        f"**Phase {snap.phase_index}/5:** {stepper}\n\n"
        "| Baseline | Slice Progress | Requirements Done | Blind Tests | Updated |\n"
        "| --- | --- | ---: | --- | --- |\n"
        f"| `{snap.baseline_name or 'unfrozen'}` | `{_progress_bar(done_slices, total_slices)}` "
        f"| {done_reqs} / {len(snap.reqs)} "
        f"| {snap.component_test_files} component, {snap.holdout_test_count} holdout "
        f"| `{snap.generated_at}` |\n\n"
        "## Traceability Map (HLR -> REQ -> Slice / PR)\n\n"
        "Legend: Green = Done, Amber = In Review, Blue = In Progress, "
        "Red = Halted, Gray = Open.\n\n"
        f"{build_traceability_mermaid(snap)}\n"
        "## Vertical Slices and Pull Requests\n\n"
        "| Issue | Slice | Status | Requirements | Pull Request |\n"
        "| --- | --- | --- | --- | --- |\n"
        f"{ticket_rows}\n\n"
        "## Factory KPIs\n\n"
        f"{kpi_body}"
    )


def _status_badge_html(status: str) -> str:
    colors = {
        "done": ("#DCFCE7", "#065F46", "#059669", "Done"),
        "in-review": ("#FEF3C7", "#92400E", "#D97706", "In Review"),
        "in-progress": ("#DBEAFE", "#1E40AF", "#1D4ED8", "In Progress"),
        "halted": ("#FEE2E2", "#991B1B", "#DC2626", "Halted"),
        "open": ("#F3F4F6", "#374151", "#6B7280", "Open"),
    }
    bg, fg, border, label = colors.get(status, colors["open"])
    return (
        f'<span class="badge" style="background:{bg};color:{fg};border-color:{border}">'
        f"{html.escape(label)}</span>"
    )


def render_dashboard_html(snap: ProjectSnapshot) -> str:
    """Render a self-contained single-file HTML Mission Control dashboard."""
    done_slices = sum(1 for t in snap.tickets if t.status == "done")
    total_slices = len(snap.tickets)
    pct = round((done_slices / total_slices) * 100) if total_slices else 0

    total_runs = len(snap.metrics)
    fpy = (
        round((sum(1 for m in snap.metrics if m.first_pass) / total_runs) * 100)
        if total_runs
        else 0
    )
    avg_dur = (
        format_duration(sum(m.elapsed_seconds for m in snap.metrics) / total_runs)
        if total_runs
        else "-"
    )
    tot_in = sum(m.input_tokens for m in snap.metrics)
    tot_out = sum(m.output_tokens for m in snap.metrics)
    tot_cost = sum(m.cost_usd for m in snap.metrics)

    stepper_parts: list[str] = []
    for idx, name in enumerate(PHASES, start=1):
        cls = "current" if idx == snap.phase_index else ("done" if idx < snap.phase_index else "")
        stepper_parts.append(
            f'<div class="step {cls}">'
            f'<div class="step-num">{idx}</div>'
            f'<div class="step-name">{html.escape(name)}</div></div>'
        )
    stepper_html = "".join(stepper_parts)

    columns = [
        ("Open", [t for t in snap.tickets if t.status == "open"]),
        ("Active / Review", [t for t in snap.tickets if t.status in {"in-progress", "in-review"}]),
        ("Halted", [t for t in snap.tickets if t.status == "halted"]),
        ("Done", [t for t in snap.tickets if t.status == "done"]),
    ]
    kanban_html = ""
    for col_title, items in columns:
        cards = ""
        for t in items:
            reqs = " ".join(f'<span class="chip">{html.escape(r)}</span>' for r in t.req_ids)
            pr_link = ""
            if t.pr_url and t.pr_number:
                pr_href = html.escape(t.pr_url)
                pr_num = html.escape(t.pr_number)
                pr_link = f'<a href="{pr_href}" target="_blank">PR #{pr_num}</a>'
            title_clean = html.escape(t.title.removeprefix("[SLICE]").strip())
            issue_href = html.escape(t.url)
            issue_num = html.escape(t.number)
            cards += (
                '<div class="card-item">'
                f'<div class="card-head"><a href="{issue_href}" target="_blank">#{issue_num}</a>'
                f"{_status_badge_html(t.status)}</div>"
                f'<div class="card-title">{title_clean}</div>'
                f'<div class="card-meta">{reqs} {pr_link}</div></div>'
            )
        if not cards:
            cards = '<div class="empty">None</div>'
        kanban_html += (
            f'<div class="col"><h3>{html.escape(col_title)} ({len(items)})</h3>{cards}</div>'
        )

    trace_rows = ""
    for h in snap.hlrs:
        children = [r for r in snap.reqs if r.parent_id == h.hlr_id]
        req_list = "".join(
            f'<div class="req-row">{_status_badge_html(r.status)} '
            f'<code>{html.escape(r.req_id)}</code> {html.escape(r.title)} '
            f'<span class="muted">{html.escape(" ".join(r.tickets))}</span></div>'
            for r in children
        ) or '<div class="muted">No derived requirements yet</div>'
        hlr_id_esc = html.escape(h.hlr_id)
        hlr_title_esc = html.escape(h.title)
        trace_rows += (
            "<tr>"
            f'<td><strong>{hlr_id_esc}</strong><br>'
            f'<span class="muted">{hlr_title_esc}</span></td>'
            f"<td>{_status_badge_html(h.status)}</td>"
            f"<td>{req_list}</td>"
            "</tr>"
        )
    if not trace_rows:
        trace_rows = '<tr><td colspan="3" class="muted">No HLRs in specs/hlr.yaml yet.</td></tr>'

    tok_line = (
        f"{html.escape(format_tokens(tot_in))} in / {html.escape(format_tokens(tot_out))} out"
    )
    meta_line = (
        f"Language: <code>{html.escape(snap.language)}</code> · "
        f'Baseline: <code>{html.escape(snap.baseline_name or "unfrozen")}</code> · '
        f"Blind tests: {snap.component_test_files} component, {snap.holdout_test_count} holdout"
    )

    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Factory Mission Control - {html.escape(snap.repo_name)}</title>
<style>
  :root {{
    --bg:#F7F8FA; --card:#FFFFFF; --ink:#1F2937; --muted:#6B7280; --border:#E5E7EB;
    --blue:#1D4ED8; --blue-bg:#DBEAFE; --green:#059669; --green-bg:#DCFCE7;
  }}
  * {{ box-sizing:border-box; }}
  body {{
    margin:0; font-family:Inter,system-ui,-apple-system,sans-serif;
    background:var(--bg); color:var(--ink);
  }}
  .wrap {{ max-width:1180px; margin:0 auto; padding:24px; }}
  header {{
    display:flex; justify-content:space-between; align-items:flex-end;
    gap:16px; flex-wrap:wrap; margin-bottom:20px;
  }}
  h1 {{ margin:0; font-size:24px; letter-spacing:-0.02em; }}
  h2 {{
    margin:24px 0 12px; font-size:16px; text-transform:uppercase;
    letter-spacing:0.04em; color:var(--muted);
  }}
  .muted {{ color:var(--muted); font-size:13px; }}
  .next-box {{
    background:#EFF6FF; border:1px solid #93C5FD;
    border-radius:10px; padding:16px 20px; margin-bottom:20px;
  }}
  .next-box pre {{
    margin:10px 0 0; padding:10px 12px; background:#111827;
    color:#F9FAFB; border-radius:6px; overflow:auto; font-size:13px;
  }}
  .stepper {{ display:grid; grid-template-columns:repeat(5,1fr); gap:10px; margin-bottom:20px; }}
  .step {{
    background:var(--card); border:1px solid var(--border); border-radius:8px;
    padding:10px 12px; display:flex; align-items:center; gap:10px;
  }}
  .step.done {{ background:var(--green-bg); border-color:var(--green); }}
  .step.current {{ background:var(--blue-bg); border-color:var(--blue); font-weight:600; }}
  .step-num {{
    width:24px; height:24px; border-radius:50%; background:#E5E7EB;
    display:flex; align-items:center; justify-content:center;
    font-size:12px; font-weight:700; flex-shrink:0;
  }}
  .step.done .step-num {{ background:var(--green); color:#fff; }}
  .step.current .step-num {{ background:var(--blue); color:#fff; }}
  .step-name {{ font-size:13px; }}
  .kpis {{ display:grid; grid-template-columns:repeat(4,1fr); gap:14px; margin-bottom:20px; }}
  .kpi {{
    background:var(--card); border:1px solid var(--border);
    border-radius:10px; padding:16px;
  }}
  .kpi-label {{
    font-size:12px; color:var(--muted);
    text-transform:uppercase; letter-spacing:0.04em;
  }}
  .kpi-val {{ font-size:24px; font-weight:700; margin-top:6px; }}
  .bar {{
    height:8px; background:#E5E7EB; border-radius:999px;
    overflow:hidden; margin-top:8px;
  }}
  .bar > span {{ display:block; height:100%; background:var(--green); width:{pct}%; }}
  .kanban {{ display:grid; grid-template-columns:repeat(4,1fr); gap:14px; }}
  .col {{
    background:#F1F5F9; border:1px solid var(--border);
    border-radius:10px; padding:12px; min-height:140px;
  }}
  .col h3 {{ margin:0 0 10px; font-size:13px; color:var(--muted); text-transform:uppercase; }}
  .card-item {{
    background:var(--card); border:1px solid var(--border);
    border-radius:8px; padding:10px 12px; margin-bottom:10px;
  }}
  .card-head {{
    display:flex; justify-content:space-between; align-items:center;
    margin-bottom:6px; font-size:13px; font-weight:600;
  }}
  .card-title {{ font-size:13px; margin-bottom:8px; }}
  .card-meta {{ display:flex; flex-wrap:wrap; gap:6px; align-items:center; font-size:12px; }}
  .chip {{
    background:#EEF2FF; color:#3730A3; padding:2px 6px;
    border-radius:4px; font-family:monospace; font-size:11px;
  }}
  .badge {{
    display:inline-block; padding:2px 8px; border-radius:999px;
    font-size:11px; font-weight:600; border:1px solid;
  }}
  .empty {{ color:var(--muted); font-size:13px; padding:8px 0; }}
  table {{
    width:100%; border-collapse:collapse; background:var(--card);
    border:1px solid var(--border); border-radius:10px; overflow:hidden;
  }}
  th, td {{
    text-align:left; padding:12px 14px; border-bottom:1px solid var(--border);
    vertical-align:top; font-size:13px;
  }}
  th {{ background:#F9FAFB; font-size:12px; text-transform:uppercase; color:var(--muted); }}
  .req-row {{ margin-bottom:6px; }}
  a {{ color:var(--blue); text-decoration:none; }}
  a:hover {{ text-decoration:underline; }}
  @media (max-width:900px) {{ .stepper, .kpis, .kanban {{ grid-template-columns:1fr; }} }}
</style>
</head>
<body>
<div class="wrap">
  <header>
    <div>
      <h1>Factory Mission Control · {html.escape(snap.repo_name)}</h1>
      <div class="muted">{meta_line}</div>
    </div>
    <div class="muted">Generated {html.escape(snap.generated_at)}</div>
  </header>

  <div class="next-box">
    <div><strong>Next Action:</strong> {html.escape(snap.next_action)}</div>
    <pre>{html.escape(snap.next_command)}</pre>
  </div>

  <div class="stepper">{stepper_html}</div>

  <div class="kpis">
    <div class="kpi">
      <div class="kpi-label">Slice Progress</div>
      <div class="kpi-val">{done_slices} / {total_slices} ({pct}%)</div>
      <div class="bar"><span></span></div>
    </div>
    <div class="kpi">
      <div class="kpi-label">First-Pass Yield</div>
      <div class="kpi-val">{fpy}%</div>
      <div class="muted">{total_runs} tracked run(s)</div>
    </div>
    <div class="kpi">
      <div class="kpi-label">Avg Ticket Duration</div>
      <div class="kpi-val">{html.escape(avg_dur)}</div>
      <div class="muted">Planner + Implementer + Reviewer</div>
    </div>
    <div class="kpi">
      <div class="kpi-label">Tokens &amp; Tracked Cost</div>
      <div class="kpi-val">{html.escape(format_cost(tot_cost))}</div>
      <div class="muted">{tok_line}</div>
    </div>
  </div>

  <h2>Slice Kanban Board</h2>
  <div class="kanban">{kanban_html}</div>

  <h2>Requirements Traceability (HLR &rarr; REQ &rarr; Slices)</h2>
  <table>
    <thead>
      <tr>
        <th>High-Level Requirement</th>
        <th>Status</th>
        <th>Derived Requirements &amp; Linked Slices</th>
      </tr>
    </thead>
    <tbody>{trace_rows}</tbody>
  </table>
</div>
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
        target = FACTORY_DASHBOARDS_DIR / f"{slug or 'factory'}.html"
    else:
        target = out_file
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(render_dashboard_html(snap), encoding="utf-8")
    return target
