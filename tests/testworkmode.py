from __future__ import annotations

from pathlib import Path

import pytest

from leitwerk.autopilot import (
    SliceTicket,
    check_issue_work_mode,
    external_dependency_numbers,
    plan_execution_waves,
    run_autopilot,
    update_flight_config,
)
from leitwerk.github import GhResult, get_authenticated_login
from leitwerk.workmode import get_work_mode, set_work_mode


def project(tmp_path: Path) -> Path:
    root = tmp_path / "project"
    state = root / ".leitwerk"
    (state / "config").mkdir(parents=True)
    return root


def test_work_mode_defaults_and_round_trips(tmp_path: Path) -> None:
    root = project(tmp_path)
    assert get_work_mode(root) == "individual"
    assert set_work_mode(root, "all") == "all"
    assert get_work_mode(root) == "all"


def test_individual_queue_excludes_unrelated_peer_work(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from leitwerk.scaffold import init_project

    root = tmp_path / "demo"
    root.mkdir()
    init_project(root, project_name="demo", codeowner="@lee")
    update_flight_config(root, level="queue", auto_merge=True)
    monkeypatch.setattr("leitwerk.autopilot.get_authenticated_login", lambda root: "lee")
    tickets = [
        SliceTicket("1", "Other", "other", "OPEN", assignees=("peer",), author="lee"),
        SliceTicket("2", "Mine", "mine", "OPEN", author="Lee"),
    ]

    def fetch(root: Path, milestone: str | None) -> list[SliceTicket]:
        return tickets

    preview = run_autopilot(root, dry_run=True, fetch_tickets_fn=fetch)
    assert preview.waves_planned == [[tickets[1]]]
    assert not preview.blocked_tickets
    tickets.pop()
    monkeypatch.setattr("time.sleep", lambda delay: pytest.fail("polling foreign work"))
    report = run_autopilot(root, fetch_tickets_fn=fetch, use_worktrees=False)
    assert not report.outcomes and not report.notes
    set_work_mode(root, "all")
    assert run_autopilot(root, dry_run=True, fetch_tickets_fn=fetch).waves_planned == [tickets]


def test_work_mode_rejects_unknown_value(tmp_path: Path) -> None:
    root = project(tmp_path)
    with pytest.raises(ValueError, match=r"individual.*all"):
        set_work_mode(root, "team")


def test_login_failure_does_not_fall_back_to_all(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    def failed(*args: object, **kwargs: object) -> GhResult:
        return GhResult(False, "", "not logged in")

    monkeypatch.setattr("leitwerk.github._run_gh", failed)
    with pytest.raises(RuntimeError, match=r"authenticated GitHub user.*not logged in"):
        get_authenticated_login(project(tmp_path))


@pytest.mark.parametrize(
    ("assignees", "author", "expected"),
    [(["HaGeN"], "someone", None), ([], "HAGEN", None), (["other"], "hagen", "owned by @other")],
)
def test_direct_issue_ownership(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    assignees: list[str],
    author: str,
    expected: str | None,
) -> None:
    root = project(tmp_path)
    set_work_mode(root, "individual")

    monkeypatch.setattr("leitwerk.autopilot.get_authenticated_login", lambda _root: "hagen")
    monkeypatch.setattr(
        "leitwerk.autopilot.fetch_issue_ownership",
        lambda _root, _number: {
            "number": 17,
            "assignees": [{"login": n} for n in assignees],
            "author": {"login": author},
        },
    )
    result = check_issue_work_mode(root, "17")
    if expected is None:
        assert result is None
    else:
        assert result is not None
        assert expected in result


def test_other_owner_remains_dependency_and_does_not_create_cycle() -> None:
    other = SliceTicket("1", "Other", "other", "OPEN", assignees=("peer",))
    mine = SliceTicket("2", "Mine", "mine", "OPEN", depends_on=("other",), author="me")
    tickets = [other, mine]
    eligible = {"2"}

    waves, blocked = plan_execution_waves(tickets, max_parallel=1, eligible_numbers=eligible)

    assert waves == []
    assert [ticket.number for ticket in blocked] == ["2"]
    assert external_dependency_numbers(tickets, eligible) == ["1"]


@pytest.mark.parametrize("mode", ["individual", "all"])
def test_direct_ticket_observes_dependencies(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    root = project(tmp_path)
    set_work_mode(root, mode)
    monkeypatch.setattr("leitwerk.autopilot.get_authenticated_login", lambda root: "lee")
    monkeypatch.setattr(
        "leitwerk.autopilot.fetch_issue_ownership",
        lambda root, issue: {
            "number": 2,
            "body": "### Dependencies\npicker",
            "author": {"login": "lee"},
        },
    )
    tickets = [SliceTicket("1", "Picker", "picker", "OPEN", author="jo")]
    monkeypatch.setattr("leitwerk.autopilot.fetch_slice_tickets", lambda root, milestone: tickets)
    assert "picker" in (check_issue_work_mode(root, "2") or "")
    tickets[0] = SliceTicket("1", "Picker", "picker", "CLOSED", author="jo")
    assert check_issue_work_mode(root, "2") is None
