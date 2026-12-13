from __future__ import annotations

import dataclasses
import itertools
import xml.etree.ElementTree as ET
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from leitwerk.dashboard import render_dashboard_html
from leitwerk.dashflow import EDGES, agent_flow, compute_layout
from leitwerk.dashlanes import BREAK_PX, layout_axis, ticket_details, ticket_rows, ticket_svg
from leitwerk.flowdata import count_transitions, timed_runs
from leitwerk.metrics import StepMetric, TicketRunMetric, build_ticket_metric, summarize_runs
from leitwerk.status import ProjectSnapshot, RoleInfo, TicketStatus

KNOWN = {(e.src, e.dst) for e in EDGES}
T0 = datetime(2026, 12, 10, 20, 0, 0, tzinfo=UTC)


def _stamp(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def _step(
    role: str,
    status: str = "ok",
    seconds: float = 60.0,
    end: datetime | None = None,
    adapter: str | None = None,
) -> StepMetric:
    adapter = adapter or {"implementer": "claude"}.get(role, "codex")
    return StepMetric(
        role,
        adapter,
        "sonnet" if adapter == "claude" else "gpt-6.2-sol",
        status,
        seconds,
        1000,
        200,
        ended_at=_stamp(end) if end else "",
    )


def _record(
    number: str,
    steps: list[StepMetric],
    minutes: int,
    outcome: str = "approved",
    kind: str = "ticket",
    **extra: Any,
) -> TicketRunMetric:
    """A record that ended `minutes` after T0; steps are stamped back to back before that."""
    end = T0 + timedelta(minutes=minutes)
    stamped = []
    for step in reversed(steps):
        stamped.append(dataclasses.replace(step, ended_at=_stamp(end)))
        end -= timedelta(seconds=step.elapsed_seconds)
    return TicketRunMetric(
        timestamp=_stamp(T0 + timedelta(minutes=minutes)),
        issue_number=number,
        issue_title=f"[SLICE] Title {number}",
        outcome=outcome,
        attempts=1,
        first_pass=False,
        elapsed_seconds=sum(s.elapsed_seconds for s in steps),
        input_tokens=0,
        output_tokens=0,
        cost_usd=0.0,
        kind=kind,
        steps=tuple(reversed(stamped)),
        **extra,
    )


def _loop() -> list[TicketRunMetric]:
    """Ticket 7: planner, implementer, reviewer asks for changes, implementer, reviewer approves."""
    steps = [
        _step("planner"),
        _step("implementer"),
        _step("reviewer", "changes_requested"),
        _step("implementer"),
        _step("reviewer"),
    ]
    return [_record("7", steps, 30)]


ROLES = tuple(
    RoleInfo(name, adapter, model, ("a-skill",))
    for name, adapter, model in (
        ("planner", "codex", "gpt-6.2-sol"),
        ("implementer", "claude", "sonnet"),
        ("reviewer", "codex", "gpt-6.2-sol"),
        ("exploratory-qa", "claude", "sonnet"),
    )
)


def test_transitions_count_the_recorded_step_sequence() -> None:
    moves = count_transitions(timed_runs(_loop()), KNOWN)
    assert moves.counts == {
        ("planner", "implementer"): 1,
        ("implementer", "reviewer"): 2,
        ("reviewer", "implementer"): 1,
    }
    assert (moves.rework_rounds, moves.rework_max) == (1, 1)


def test_transitions_rework_maximum_is_per_ticket() -> None:
    back_and_forth = [_step("implementer"), _step("reviewer", "changes_requested")] * 3
    records = [
        _record("1", back_and_forth, 10),
        _record("2", [_step("implementer"), _step("reviewer", "changes_requested")] * 2, 60),
    ]
    moves = count_transitions(timed_runs(records), KNOWN)
    assert (moves.rework_rounds, moves.rework_max) == (3, 2)


def test_first_run_of_a_ticket_follows_the_latest_project_run() -> None:
    slicer = _record("run:ticket-slicer", [_step("ticket-slicer")], 0, kind="run")
    ticket = _record("5", [_step("planner")], 20)
    moves = count_transitions(timed_runs([ticket, slicer]), KNOWN)
    assert moves.counts == {("ticket-slicer", "planner"): 1}


def test_runs_without_a_recorded_end_are_stacked_before_the_record_timestamp() -> None:
    legacy = dataclasses.replace(
        _record("3", [_step("planner", seconds=60), _step("implementer", seconds=120)], 10),
        steps=(_step("planner", seconds=60), _step("implementer", seconds=120)),
    )
    first, second = timed_runs([legacy])
    assert second.end == T0 + timedelta(minutes=10) and second.estimated
    assert first.end == second.start and first.seconds == 60
    recorded = timed_runs(_loop())
    assert not any(r.estimated for r in recorded)
    assert [r.round for r in recorded if r.role == "implementer"] == [1, 2]


def test_pause_is_no_gated_outcome_and_new_fields_round_trip() -> None:
    paused = build_ticket_metric(
        issue_number="8",
        issue_title="t",
        outcome="paused",
        attempts=1,
        elapsed_seconds=5.0,
        pr_url="",
        steps=[_step("planner", end=T0)],
        paused_role="implementer",
        decision="fix",
    )
    again = TicketRunMetric.from_dict(paused.to_dict())
    assert again == paused and again.steps[0].ended_at == _stamp(T0)
    assert summarize_runs([paused]).gated_runs == 0


def test_layout_is_deterministic_and_boxes_do_not_overlap() -> None:
    names = sorted(r.name for r in ROLES)
    assert compute_layout(names) == compute_layout(list(reversed(names)))
    layout = compute_layout([*names, "role-auditor", "defect-analyst"])
    boxes = list(layout.boxes.values()) + list(layout.pills.values())
    for i, a in enumerate(boxes):
        for b in boxes[i + 1 :]:
            apart = a.right <= b.x or b.right <= a.x or a.bottom <= b.y or b.bottom <= a.y
            assert apart, (a, b)
        assert a.x >= 0 and a.right <= layout.width and a.bottom <= layout.height


def test_agent_flow_is_well_formed_stable_and_shows_the_counts() -> None:
    records = _loop()
    svg = agent_flow(ROLES, records, timed_runs(records))
    assert svg == agent_flow(ROLES, records, timed_runs(records))
    root = ET.fromstring(svg)
    edges = {e.get("data-edge"): e.get("data-count") for e in root.iter("g") if e.get("data-edge")}
    assert edges["implementer>reviewer"] == "2"
    assert edges["reviewer>implementer"] == "1"
    assert edges["planner>implementer"] == "1"
    assert "max 1 per ticket" in svg


def test_roles_without_runs_are_muted_and_providers_get_their_colour() -> None:
    records = _loop()
    root = ET.fromstring(agent_flow(ROLES, records, timed_runs(records)))
    boxes = {g.get("data-role"): g for g in root.iter("g") if g.get("data-role")}
    assert boxes["exploratory-qa"].get("opacity") == "0.55"
    assert boxes["implementer"].get("opacity") is None
    border = {}
    for name in ("implementer", "reviewer"):
        rect = boxes[name].find("rect")
        assert rect is not None
        border[name] = rect.get("stroke")
    assert border["implementer"] != border["reviewer"]  # author and verifier differ at a glance
    assert "no runs in this window" in "".join(boxes["exploratory-qa"].itertext())


def test_halts_pauses_and_decisions_get_side_branches() -> None:
    records = [
        _record("1", [_step("implementer", "halt")], 5, outcome="halt"),
        _record("2", [_step("planner")], 15, outcome="paused", paused_role="planner"),
        _record("3", [_step("reviewer", "changes_requested")], 25, outcome="decision"),
        _record("3", [_step("implementer")], 35, decision="fix"),
    ]
    root = ET.fromstring(agent_flow(ROLES, records, timed_runs(records)))
    counts = {e.get("data-edge"): e.get("data-count") for e in root.iter("g") if e.get("data-edge")}
    assert counts["implementer>halt"] == "1"
    assert counts["planner>quota"] == "1"
    assert counts["reviewer>decision"] == "1"
    assert counts["decision>implementer:fix"] == "1"
    assert counts["decision>merge:defer"] == "0"


def test_axis_cuts_long_idle_gaps_and_keeps_bars_apart() -> None:
    records = [
        _record("4", [_step("implementer"), _step("reviewer")], 10),
        _record("4", [_step("implementer")], 10 + 5 * 60),
    ]
    runs = timed_runs(records)
    axis = layout_axis(runs)
    assert len(axis.breaks) == 1
    left, _, right = axis.breaks[0]
    assert right - left == pytest.approx(BREAK_PX)
    placed = axis.placed
    assert all(a.x + a.w <= b.x + 1e-6 for a, b in itertools.pairwise(placed))
    assert axis.placed[-1].x + axis.placed[-1].w <= axis.width


def test_ticket_svg_is_well_formed_with_round_labels_and_tooltips() -> None:
    svg = ticket_svg(timed_runs(_loop()), UTC)
    root = ET.fromstring(svg)
    bars = [g for g in root.iter("g") if g.get("class") == "bar"]
    assert len(bars) == 5
    assert {g.get("data-status") for g in bars} == {"ok", "changes_requested"}
    reviewer_tips = []
    for group in bars:
        if group.get("data-role") == "reviewer":
            title = group.find("title")
            assert title is not None and title.text is not None
            reviewer_tips.append(title.text)
    assert "reviewer round 1" in reviewer_tips[0] and "changes_requested" in reviewer_tips[0]
    assert [t.text for t in root.iter("text") if t.text in {"1", "2"}] == ["1", "1", "2", "2"]
    lanes = [t.text for t in root.iter("text") if t.text in {"planner", "implementer", "reviewer"}]
    assert lanes == ["planner", "implementer", "reviewer"]


def _details(
    records: list[TicketRunMetric], known: dict[str, TicketStatus]
) -> list[str]:
    runs = timed_runs(records)
    return [ticket_details(row, UTC) for row in ticket_rows(records, runs, known)]


def test_ticket_details_are_collapsed_with_a_summary() -> None:
    known = {"7": TicketStatus("7", "[SLICE] Add the thing", "CLOSED", "done", "")}
    (html,) = _details(_loop(), known)
    assert html.startswith('<details class="ticket"') and " open" not in html.split(">", 1)[0]
    summary = html.split("<summary>", 1)[1].split("</summary>", 1)[0]
    assert "#7" in summary and "Add the thing" in summary and "merged" in summary
    assert "5m 0s active" in summary


@pytest.mark.parametrize(
    ("record", "outcome"),
    [
        (_record("9", [_step("implementer", "halt")], 5, outcome="halt"), "halted"),
        (_record("9", [_step("reviewer")], 5, kind="run", decision="defer"), "deferred"),
        (_record("9", [_step("reviewer")], 5), "open"),
    ],
)
def test_ticket_outcome_comes_from_the_records(
    record: TicketRunMetric, outcome: str
) -> None:
    (row,) = ticket_rows([record], timed_runs([record]), {})
    assert row.outcome == outcome


def _snapshot(
    metrics: list[TicketRunMetric],
    usage_days: int = 30,
    roles: tuple[RoleInfo, ...] = ROLES,
) -> ProjectSnapshot:
    return ProjectSnapshot(
        repo_name="demo",
        generated_at="2026-12-10T21:00:00Z",
        language="python",
        baseline_name="baseline-1",
        spec_open_questions=False,
        component_test_files=1,
        holdout_test_count=1,
        phase_index=4,
        phase_name="Build",
        next_action="x",
        next_command="y",
        usage_days=usage_days,
        metrics=tuple(metrics),
        roles=roles,
    )


def test_dashboard_has_both_views_and_respects_the_usage_window() -> None:
    old = _record("1", [_step("implementer")], 1)
    old = dataclasses.replace(old, timestamp="2026-10-01T10:00:00Z", steps=())
    now = datetime(2026, 12, 11, 9, 0, tzinfo=UTC)
    doc = render_dashboard_html(_snapshot([old, *_loop()], usage_days=7), now=now)
    assert 'id="agent-flow"' in doc and 'id="ticket-flow"' in doc
    assert doc.count('<details class="ticket"') == 1  # ticket 1 is older than the window
    assert 'data-ticket="7"' in doc
    for fragment in (a for a in doc.split("<svg")[1:] if 'id="flow-svg"' in a[:20]):
        ET.fromstring("<svg" + fragment.split("</svg>")[0] + "</svg>")


def test_dashboard_without_roles_or_runs_still_renders() -> None:
    now = datetime(2026, 12, 11, 9, 0, tzinfo=UTC)
    doc = render_dashboard_html(_snapshot([], roles=()), now=now)
    assert "no role cards" in doc and "No role runs were recorded" in doc


def _mixed_history() -> list[TicketRunMetric]:
    """Implementer ran 3 times on claude and once on codex; the profile now says codex."""
    other = _step("implementer", adapter="codex")
    return [
        _record("1", [_step("implementer")] * 3, 10),
        _record("2", [other, _step("reviewer")], 40),
    ]


def test_box_colour_follows_the_providers_that_ran_not_the_profile() -> None:
    records = _mixed_history()
    profile = tuple(
        dataclasses.replace(r, adapter="codex", model="gpt-6.2-sol")
        if r.name == "implementer"
        else r
        for r in ROLES
    )
    svg = agent_flow(profile, records, timed_runs(records))
    root = ET.fromstring(svg)
    box = next(g for g in root.iter("g") if g.get("data-role") == "implementer")
    claude, openai = "#C77F00", "#0072B2"
    main_rect = box.find("rect")
    assert main_rect is not None and main_rect.get("stroke") == claude  # 3 of 4 runs
    shares: dict[str | None, float] = {}
    for rect in box.iter("rect"):
        if rect.get("class") == "share":
            provider = rect.get("data-provider")
            width = rect.get("width")
            assert width is not None
            shares[provider] = float(width)
    assert set(shares) == {"claude", "openai"}
    assert shares["claude"] == pytest.approx(3 * shares["openai"])
    text = "".join(box.itertext())
    assert "next: codex/gpt-6.2-sol" in text and "ran: sonnet 3, gpt-6.2-sol 1" in text
    qa = next(g for g in root.iter("g") if g.get("data-role") == "exploratory-qa")
    qa_rect = qa.find("rect")
    assert qa_rect is not None and qa_rect.get("stroke") == claude  # idle: profile colour
    assert not [r for r in qa.iter("rect") if r.get("class") == "share"]
    one = next(g for g in root.iter("g") if g.get("data-role") == "planner")
    assert not [r for r in one.iter("rect") if r.get("class") == "share"]
    assert openai in svg


def test_legend_lists_every_provider_that_appears() -> None:
    from leitwerk.dashflow import providers_in_use

    runs = timed_runs(_mixed_history())
    assert providers_in_use(ROLES, runs) == ["claude", "openai"]
    assert providers_in_use((), []) == []
