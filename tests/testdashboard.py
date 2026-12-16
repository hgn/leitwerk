"""The tabbed dashboard: complete data, loud failures, links and expand controls."""

from __future__ import annotations

import json
import re
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from ghfake import FakeGh, fake_github_data
from testleitwerk import _sample_snapshot, demo_project  # noqa: F401
from typer.testing import CliRunner

from leitwerk.cli import app as cli_app
from leitwerk.dashboard import render_dashboard_html
from leitwerk.dashlinks import Links, icon
from leitwerk.dashmodel import milestone_groups, state_of
from leitwerk.github import DataError, GhResult, fetch_github
from leitwerk.status import MilestoneInfo, collect_project_snapshot


def _issue(number: int, labels: tuple[str, ...] = (), state: str = "open") -> dict[str, Any]:
    return {
        "number": number,
        "title": f"[FEATURE SLICE] Slice {number}",
        "state": state,
        "labels": [{"name": n} for n in labels],
        "html_url": f"https://github.com/o/r/issues/{number}",
        "body": "REQ-0001",
        "milestone": None,
    }


def test_pagination_goes_past_500_items(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    issues = [_issue(n) for n in range(1, 651)]
    fake = FakeGh(issues, [], [])
    monkeypatch.setattr("leitwerk.github._run_gh", fake)
    data = fetch_github(tmp_path)
    assert len(data.issues) == 650
    assert data.issue_pages == 7
    assert any("page=7" in c for c in fake.calls)


def test_count_mismatch_is_an_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeGh([_issue(1)], [], [], totals=(2, 0))
    monkeypatch.setattr("leitwerk.github._run_gh", fake)
    with pytest.raises(DataError, match=r"GitHub issues.*fetched 1 but GitHub reports 2"):
        fetch_github(tmp_path)


def test_gh_failure_exits_non_zero(
    demo_project: Path,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setattr(
        "leitwerk.github._run_gh", lambda *_a, **_k: GhResult(False, "", "rate limit exceeded")
    )
    out = tmp_path / "dash.html"
    res = CliRunner().invoke(
        cli_app, ["dashboard", "--repo-root", str(demo_project), "--out-file", str(out)]
    )
    assert res.exit_code == 1
    assert "GitHub" in res.output and "rate limit exceeded" in res.output
    assert not out.exists()


def _metric_line(issue: str, stamp: str, pr_repo: str = "") -> str:
    return json.dumps(
        {
            "timestamp": stamp,
            "issue_number": issue,
            "issue_title": f"t{issue}",
            "pr_url": f"https://github.com/{pr_repo}/pull/1" if pr_repo else "",
            "steps": [{"role": "reviewer", "elapsed_seconds": 5, "input_tokens": 1}],
        }
    )


def test_worktree_metric_files_are_included(
    demo_project: Path,  # noqa: F811
    tmp_path: Path,
) -> None:
    store = tmp_path / "store"
    for name, lines in {
        "demo-project": [_metric_line("1", "2026-01-01T10:00:00Z")],
        "demo-project-gh145": [_metric_line("2", "2026-01-02T10:00:00Z")],
        "leitwerk-ticket-3-abc": [_metric_line("3", "2026-01-03T10:00:00Z", "o/r")],
        "other-project": [_metric_line("4", "2026-01-04T10:00:00Z", "x/y")],
    }.items():
        (store / name).mkdir(parents=True)
        (store / name / "metrics.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    from leitwerk.metricsrc import load_repo_metrics

    load = load_repo_metrics(demo_project, repo_url="https://github.com/o/r", metrics_dir=store)
    assert sorted(r.issue_number for r in load.records) == ["1", "2", "3"]
    assert len(load.skipped_files) == 1 and load.duplicates == 0
    # an old record is never cut by a time window
    assert load.records[0].timestamp.startswith("2026-01-01")


def test_invalid_metric_line_is_an_error(
    demo_project: Path,  # noqa: F811
    tmp_path: Path,
) -> None:
    store = tmp_path / "store" / "demo-project"
    store.mkdir(parents=True)
    (store / "metrics.jsonl").write_text("{broken\n", encoding="utf-8")
    with pytest.raises(DataError, match=r"metrics\.jsonl:1"):
        collect_project_snapshot(
            demo_project, include_github=False, metrics_dir=tmp_path / "store", strict=True
        )


def test_closed_and_blocked_is_shown_as_blocked(
    demo_project: Path,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    issues = [_issue(1, ("type:slice", "status:blocked"), "closed"), _issue(2, ("type:slice",))]
    rest = fake_github_data(issues)
    monkeypatch.setattr("leitwerk.status.fetch_github", lambda _r: rest)
    monkeypatch.setattr("leitwerk.status.gate_state_lines", lambda _r: [])
    snap = collect_project_snapshot(demo_project, include_github=True, strict=True)
    first = next(t for t in snap.tickets if t.number == "1")
    assert first.closed and state_of(first) == "blocked"
    doc = render_dashboard_html(snap)
    assert "closed on GitHub" in doc
    assert re.search(r'<details class="card s-blocked"[^>]*>.*?#1</span>', doc, re.S)


def test_tickets_without_runs_are_listed(
    demo_project: Path,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rest = fake_github_data([_issue(7, ("type:slice",))])
    monkeypatch.setattr("leitwerk.status.fetch_github", lambda _r: rest)
    monkeypatch.setattr("leitwerk.status.gate_state_lines", lambda _r: [])
    snap = collect_project_snapshot(demo_project, include_github=True, strict=True)
    doc = render_dashboard_html(snap)
    assert re.search(r'<span class="num">#7</span>.*?no runs recorded', doc, re.S)


def test_link_generation_github_versus_file(tmp_path: Path) -> None:
    (tmp_path / "specs").mkdir()
    (tmp_path / "specs/hlr.yaml").write_text("x", encoding="utf-8")
    ln = Links("https://github.com/o/r", str(tmp_path))
    gh = icon(ln.issue(5), "Issue")
    assert 'href="https://github.com/o/r/issues/5"' in gh and 'target="_blank"' in gh
    assert "#i-gh" in gh
    file_icon = icon(ln.file("specs/hlr.yaml", "HLR-0001"))
    assert f'href="file://{tmp_path}/specs/hlr.yaml#HLR-0001"' in file_icon
    assert "#i-file" in file_icon and "_blank" not in file_icon
    assert ln.file("specs/missing.yaml") == ""
    assert icon(Links("", "").issue(5)) == ""  # no GitHub remote, no icon


def test_ids_are_text_with_icon_links_and_chevrons() -> None:
    doc = render_dashboard_html(_sample_snapshot())
    assert '<a class="num"' not in doc
    for kind in ("ms", "hl"):
        pattern = (
            rf'<details class="{kind}[^"]*"[^>]*><summary><button type="button" class="chev-btn"'
        )
        assert re.search(pattern, doc), kind
    card = re.search(r'<details class="card.*?</summary>', doc, re.S)
    assert card
    html = card.group(0)
    assert html.index('class="chev-btn"') < html.index('class="num"')
    num = html.index('class="num"')
    assert html.index('class="ico ico-gh"') > num
    assert doc.count("<script") == 1 and "<link" not in doc and " src=" not in doc


def _tree_digest(root: Path) -> dict[str, bytes]:
    """Every file below root by relative path with its content; .git internals are not data."""
    return {
        str(p.relative_to(root)): p.read_bytes()
        for p in sorted(root.rglob("*"))
        if p.is_file() and ".git" not in p.relative_to(root).parts
    }


def test_dashboard_command_writes_only_its_output_file(
    demo_project: Path,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = tmp_path / "store"
    run_dir = store / "demo-project"
    run_dir.mkdir(parents=True)
    (run_dir / "metrics.jsonl").write_text(
        _metric_line("1", "2026-01-01T10:00:00Z") + "\n", encoding="utf-8"
    )
    (run_dir / "cache.json").write_text('{"keep": true}\n', encoding="utf-8")
    monkeypatch.setattr("leitwerk.metrics.FACTORY_METRICS_DIR", store)
    out = tmp_path / "out" / "dashboard.html"
    before = (_tree_digest(store), _tree_digest(demo_project))
    res = CliRunner().invoke(
        cli_app,
        ["dashboard", "--offline", "--repo-root", str(demo_project), "--out-file", str(out)],
    )
    assert res.exit_code == 0, res.output
    assert out.is_file()
    assert (_tree_digest(store), _tree_digest(demo_project)) == before


def test_render_is_byte_identical_for_the_same_snapshot_and_clock() -> None:
    import dataclasses
    from datetime import UTC, datetime

    from testflow import ROLES, _loop

    snap = dataclasses.replace(_sample_snapshot(), roles=ROLES, metrics=tuple(_loop()))
    now = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)
    first = render_dashboard_html(snap, now=now)
    assert first == render_dashboard_html(snap, now=now)
    assert "flow-svg" in first


def _milestone_snapshot(layout: dict[str, tuple[int, str]]) -> Any:
    """Snapshot with one ticket per milestone: title -> (number, ticket status)."""
    base = _sample_snapshot()
    template = base.tickets[0]
    tickets = tuple(
        replace(
            template,
            number=str(i + 1),
            status=status,
            closed=status == "done",
            milestone=title,
        )
        for i, (title, (_, status)) in enumerate(layout.items())
    )
    infos = tuple(
        MilestoneInfo(number=number, title=title, state="open", url="")
        for title, (number, _) in layout.items()
    )
    return replace(base, tickets=tickets, work_items=(), internal_items=(), milestones=infos)


def test_current_milestone_is_the_lowest_open_one() -> None:
    snap = _milestone_snapshot(
        {"baseline-4": (5, "open"), "baseline-5": (6, "open"), "baseline-6": (7, "open")}
    )
    kinds = {g.title: g.kind for g in milestone_groups(snap)}
    assert kinds["baseline-4"] == "current"
    assert kinds["baseline-5"] == "open"
    assert kinds["baseline-6"] == "open"


def test_finished_lowest_milestone_hands_current_to_the_next() -> None:
    snap = _milestone_snapshot(
        {"baseline-4": (5, "done"), "baseline-5": (6, "open"), "baseline-6": (7, "open")}
    )
    kinds = {g.title: g.kind for g in milestone_groups(snap)}
    assert kinds["baseline-4"] == "finished"
    assert kinds["baseline-5"] == "current"
    assert kinds["baseline-6"] == "open"


def _order_snapshot() -> Any:
    snap = _milestone_snapshot(
        {
            "baseline-3": (4, "done"),
            "baseline-4": (5, "open"),
            "baseline-5": (6, "open"),
            "baseline-6": (7, "open"),
            "backlog": (8, "open"),
        }
    )
    return snap


def test_milestones_sorted_by_number_newest_first_backlog_and_none_last() -> None:
    groups = milestone_groups(_order_snapshot())
    assert [g.title for g in groups] == [
        "baseline-6",
        "baseline-5",
        "baseline-4",
        "baseline-3",
        "backlog",
        "No milestone",
    ]
    assert [g.kind for g in groups] == [
        "open",
        "open",
        "current",
        "finished",
        "backlog",
        "none",
    ]


def test_unfinished_milestones_render_expanded_finished_collapsed() -> None:
    import re

    html = render_dashboard_html(_order_snapshot())
    board = re.findall(r'<details class="ms" id="ms-([^"]+)"( open)?>', html)
    opened = {name: bool(flag) for name, flag in board}
    assert opened == {
        "baseline-6": True,
        "baseline-5": True,
        "baseline-4": True,
        "baseline-3": False,
        "backlog": False,
        "no-milestone": False,
    }
    flow = re.findall(r'<details class="ms"( open)?>', html)
    assert sum(1 for flag in flow if flag) == 3
