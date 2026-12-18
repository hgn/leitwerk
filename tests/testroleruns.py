# ruff: noqa: F811
"""Role runs: complete prompts, review-only resume of an open PR and the task worktree."""

from __future__ import annotations

import json
import subprocess
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
from testleitwerk import (  # noqa: F401  (autouse fixtures keep gh and the cache offline)
    _patch_ticket_github,
    demo_project,
    isolate_leitwerk_cache,
    no_network_gh,
    no_real_gh,
    no_shell_model_profile,
)
from typer.testing import CliRunner

from leitwerk import reviewresume
from leitwerk.adapters import UsageMetrics
from leitwerk.checkevidence import format_check_evidence
from leitwerk.cleanup import _NAME
from leitwerk.cli import PLANNER_INPUT_NOTE, _run_role_once
from leitwerk.cli import app as cli_app
from leitwerk.config import load_role_cards
from leitwerk.fitness import FitnessReport, FitnessViolation
from leitwerk.github import GhResult, TicketIssue
from leitwerk.localverify import LocalVerifyResult
from leitwerk.reviewresume import ReviewOnlyPR, find_review_only_pr
from leitwerk.sandboxnote import sandbox_note


def _git(root: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, text=True, check=True
    )
    return done.stdout.strip()


# Prompts


def test_sandbox_note_tells_ticket_roles_what_they_do_not_have(demo_project: Path) -> None:
    cards = load_role_cards(demo_project)
    for role in ("planner", "implementer", "reviewer"):
        note = sandbox_note(demo_project, cards[role])
        assert "Do not run `leitwerk`" in note
        assert "no GitHub access" in note
    assert "You can write to: implementation" in sandbox_note(demo_project, cards["implementer"])
    assert sandbox_note(demo_project, cards["discoverer"]) == ""


def test_implementer_note_lists_the_project_check_commands(demo_project: Path) -> None:
    (demo_project / ".leitwerk/config/implementation.toml").write_text(
        '[implementation]\nname = "demo"\nlanguages = ["python"]\n\n'
        '[commands]\nunit_test = ["python3", "-m", "pytest", "-q"]\n',
        encoding="utf-8",
    )
    cards = load_role_cards(demo_project)
    assert "[unit_test] python3 -m pytest -q" in sandbox_note(demo_project, cards["implementer"])
    assert "[unit_test]" not in sandbox_note(demo_project, cards["planner"])


def test_role_prompt_carries_the_sandbox_note(demo_project: Path) -> None:
    payload, _, _ = _run_role_once(
        demo_project, "planner", "Plan it", skill="plan-ticket", dry_run=True
    )
    assert "Do not run `leitwerk`" in str(payload["dry_run_command"])


def test_ticket_prompts_carry_the_issue_and_the_check_evidence(
    monkeypatch: pytest.MonkeyPatch, demo_project: Path, tmp_path: Path
) -> None:
    _patch_ticket_github(monkeypatch, tmp_path)
    monkeypatch.setattr(
        "leitwerk.cli.fetch_issue",
        lambda _r, n: TicketIssue(number=n, title="Defect", body="Overflow in card", labels=()),
    )
    prompts: dict[str, str] = {}

    def fake_execute(
        _root: Path, role: str, prompt: str, **_kw: object
    ) -> tuple[dict[str, object], list[str], UsageMetrics]:
        prompts[role] = prompt
        if role == "reviewer":
            return {"status": "ok", "summary": "fine", "findings": []}, [], UsageMetrics()
        return {"status": "ok", "summary": "done"}, ["implementation/app.py"], UsageMetrics()

    monkeypatch.setattr("leitwerk.cli._execute_role", fake_execute)
    monkeypatch.setattr("leitwerk.cli.enable_pr_auto_merge", lambda *_a: (True, ""))
    res = CliRunner().invoke(
        cli_app, ["ticket", "--issue", "7", "--no-auto-merge", "--repo-root", str(demo_project)]
    )
    assert res.exit_code == 0, res.output
    assert "Overflow in card" in prompts["planner"]
    assert PLANNER_INPUT_NOTE in prompts["planner"]
    assert "Deterministic checks Leitwerk ran on this commit" in prompts["reviewer"]
    assert "Fitness and secret scan: passed" in prompts["reviewer"]
    assert "passed, passed in container" in prompts["reviewer"]


def test_check_evidence_states_each_outcome() -> None:
    clean = format_check_evidence(FitnessReport(checked_files=3), LocalVerifyResult("passed", "ok"))
    assert "passed (3 files checked" in clean
    assert "passed, ok." in clean
    bad = FitnessReport(
        violations=[FitnessViolation("secret-1", "secret", "implementation/a.py", 4, "token")]
    )
    failed = LocalVerifyResult("failed", "failed at stage 'lint'", "lint", "E501 too long")
    text = format_check_evidence(bad, failed)
    assert "FAILED" in text
    assert "implementation/a.py" in text
    assert "FAILED, failed at stage 'lint'." in text
    assert "E501 too long" in text
    skipped = format_check_evidence(None, LocalVerifyResult("skipped", "skipped, no commands"))
    assert "Fitness and secret scan: not run." in skipped
    assert "skipped, no commands. No result exists" in skipped


def test_check_evidence_leaves_out_host_command_checks() -> None:
    report = FitnessReport(checked_files=2, command_results=[("hostcmd", 1)])
    text = format_check_evidence(report, None)
    assert "hostcmd" not in text
    assert "Project checks (setup, lint, build, unit and component tests): not run." in text


def test_review_evidence_scan_never_runs_project_commands(
    monkeypatch: pytest.MonkeyPatch, demo_project: Path, tmp_path: Path
) -> None:
    calls: list[bool] = []

    def fake_fitness(_root: Path, *, run_commands: bool = True) -> FitnessReport:
        calls.append(run_commands)
        return FitnessReport(checked_files=1, command_results=[("hostcmd", 1)])

    monkeypatch.setattr("leitwerk.cli.run_fitness_checks", fake_fitness)
    seen = _resume_setup(monkeypatch, tmp_path, "ok")
    res = CliRunner().invoke(
        cli_app, ["ticket", "--issue", "235", "--repo-root", str(demo_project)]
    )
    assert res.exit_code == 0, res.output
    assert calls == [False]
    assert "hostcmd" not in seen["prompts"][0]
    assert "passed, stub" in seen["prompts"][0]


# Review-only resume


def _pr(**overrides: object) -> dict[str, object]:
    pr: dict[str, object] = {
        "number": 236,
        "url": "https://github.com/o/r/pull/236",
        "headRefName": "ticket/refine-graph-polish",
        "headRefOid": "a" * 40,
        "isDraft": False,
        "body": "Closes #235\n\njournal",
        "statusCheckRollup": [
            {"name": "build", "conclusion": "SUCCESS"},
            {"context": "leitwerk/review", "state": "FAILURE"},
        ],
    }
    pr.update(overrides)
    return pr


def _serve(
    monkeypatch: pytest.MonkeyPatch,
    prs: list[dict[str, object]],
    review: tuple[str, str] | None,
) -> None:
    monkeypatch.setattr(
        reviewresume,
        "_run_gh",
        lambda args, cwd: GhResult(ok=True, stdout=json.dumps(prs), stderr=""),
    )
    monkeypatch.setattr(reviewresume, "_review_state", lambda _r, _sha: review)


@pytest.mark.parametrize(
    "review, overrides, found",
    [
        (("failure", "Agent review failed (gpt): quota"), {}, True),
        (None, {}, True),
        (("pending", "Agent review running"), {}, True),
        (("failure", "Agent review failed (gpt): quota"), {"headRefName": "ticket/gh-235"}, True),
        (("success", "Agent review approved"), {}, False),
        (("failure", "Agent review requested changes (gpt)"), {}, False),
        (("failure", "Agent review halted (gpt)"), {}, False),
        (("failure", "Agent review failed (gpt): quota"), {"isDraft": True}, False),
        (("failure", "Agent review failed (gpt): quota"), {"body": "Closes #99"}, False),
        (
            ("failure", "Agent review failed (gpt): quota"),
            {
                "statusCheckRollup": [
                    {"name": "build", "conclusion": "FAILURE"},
                    {"context": "leitwerk/review", "state": "FAILURE"},
                ]
            },
            False,
        ),
    ],
)
def test_find_review_only_pr(
    monkeypatch: pytest.MonkeyPatch,
    demo_project: Path,
    review: tuple[str, str] | None,
    overrides: dict[str, object],
    found: bool,
) -> None:
    _serve(monkeypatch, [_pr(**overrides)], review)
    result = find_review_only_pr(demo_project, "235")
    if found:
        assert result is not None
        assert (result.number, result.head_sha) == ("236", "a" * 40)
    else:
        assert result is None


def test_find_review_only_pr_ignores_a_pr_without_the_issue(
    monkeypatch: pytest.MonkeyPatch, demo_project: Path
) -> None:
    _serve(monkeypatch, [], None)
    assert find_review_only_pr(demo_project, "235") is None


def test_find_review_only_pr_leaves_newer_local_work_to_the_ticket_run(
    monkeypatch: pytest.MonkeyPatch, demo_project: Path
) -> None:
    _git(demo_project, "add", "-A")
    _git(demo_project, "commit", "-s", "-m", "factory: init")
    old = _git(demo_project, "rev-parse", "HEAD")
    (demo_project / "implementation").mkdir(exist_ok=True)
    (demo_project / "implementation/new.py").write_text("x = 1\n", encoding="utf-8")
    _git(demo_project, "add", "-A")
    _git(demo_project, "commit", "-s", "-m", "implementation: local work")
    _git(demo_project, "branch", "ticket/gh-235")
    _serve(
        monkeypatch,
        [_pr(headRefName="ticket/gh-235", headRefOid=old)],
        ("failure", "Agent review failed (gpt): quota"),
    )
    assert find_review_only_pr(demo_project, "235") is None


@contextmanager
def _fake_review_worktree(root: Path, _branch: str, _sha: str) -> Iterator[Path]:
    yield root


def _resume_setup(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, verdict: str) -> dict[str, list]:  # type: ignore[type-arg]
    _patch_ticket_github(monkeypatch, tmp_path)
    seen: dict[str, list] = {"roles": [], "prompts": [], "kwargs": [], "merged": []}  # type: ignore[type-arg]
    monkeypatch.setattr(
        "leitwerk.cli.find_review_only_pr",
        lambda _r, _i: ReviewOnlyPR("236", "https://github.com/o/r/pull/236", "ticket/x", "a" * 40),
    )
    monkeypatch.setattr("leitwerk.cli.review_worktree", _fake_review_worktree)
    monkeypatch.setattr(
        "leitwerk.cli.fetch_issue",
        lambda _r, n: TicketIssue(
            number=n, title="Polish", body="Fix the overflow", labels=("gate:halt",)
        ),
    )
    monkeypatch.setattr(
        "leitwerk.cli.run_local_verify", lambda *_a, **_k: LocalVerifyResult("passed", "stub")
    )
    monkeypatch.setattr("leitwerk.cli._run_gh", lambda args, cwd: GhResult(True, "", ""))

    def fake_auto_merge(_root: Path, url: str) -> tuple[bool, str]:
        seen["merged"].append(url)
        return True, ""

    monkeypatch.setattr("leitwerk.cli.enable_pr_auto_merge", fake_auto_merge)

    def fake_execute(
        _root: Path, role: str, prompt: str, **kwargs: object
    ) -> tuple[dict[str, object], list[str], UsageMetrics]:
        seen["roles"].append(role)
        seen["prompts"].append(prompt)
        seen["kwargs"].append(kwargs)
        return {"status": verdict, "summary": "x", "findings": []}, [], UsageMetrics()

    monkeypatch.setattr("leitwerk.cli._execute_role", fake_execute)
    monkeypatch.setattr(
        "leitwerk.cli._run_ticket",
        lambda *_a, **_k: pytest.fail("the ticket loop must not restart"),
    )
    return seen


def test_ticket_with_open_pr_reruns_only_the_review(
    monkeypatch: pytest.MonkeyPatch, demo_project: Path, tmp_path: Path
) -> None:
    seen = _resume_setup(monkeypatch, tmp_path, "ok")
    res = CliRunner().invoke(
        cli_app, ["ticket", "--issue", "235", "--repo-root", str(demo_project)]
    )
    assert res.exit_code == 0, res.output
    assert seen["roles"] == ["reviewer"]
    assert "Fix the overflow" in seen["prompts"][0]
    assert "Deterministic checks Leitwerk ran" in seen["prompts"][0]
    assert seen["kwargs"][0]["review_pr"] == "https://github.com/o/r/pull/236"
    assert seen["kwargs"][0]["review_branch"] == "ticket/x"
    assert seen["merged"] == ["https://github.com/o/r/pull/236"]


def test_resumed_review_leaves_the_merge_to_the_human_with_no_auto_merge(
    monkeypatch: pytest.MonkeyPatch, demo_project: Path, tmp_path: Path
) -> None:
    seen = _resume_setup(monkeypatch, tmp_path, "ok")
    res = CliRunner().invoke(
        cli_app, ["ticket", "--issue", "235", "--no-auto-merge", "--repo-root", str(demo_project)]
    )
    assert res.exit_code == 0, res.output
    assert seen["merged"] == []


def test_resumed_review_that_requests_changes_stops(
    monkeypatch: pytest.MonkeyPatch, demo_project: Path, tmp_path: Path
) -> None:
    seen = _resume_setup(monkeypatch, tmp_path, "changes_requested")
    res = CliRunner().invoke(
        cli_app, ["ticket", "--issue", "235", "--repo-root", str(demo_project)]
    )
    assert res.exit_code == 1
    assert seen["roles"] == ["reviewer"]
    assert seen["merged"] == []


def test_ticket_without_a_review_only_pr_runs_the_normal_loop(
    monkeypatch: pytest.MonkeyPatch, demo_project: Path, tmp_path: Path
) -> None:
    _patch_ticket_github(monkeypatch, tmp_path)
    monkeypatch.setattr("leitwerk.cli.find_review_only_pr", lambda _r, _i: None)
    started: list[str] = []
    monkeypatch.setattr("leitwerk.cli._run_ticket", lambda issue, **_k: started.append(issue))
    res = CliRunner().invoke(cli_app, ["ticket", "--issue", "9", "--repo-root", str(demo_project)])
    assert res.exit_code == 0, res.output
    assert started == ["9"]


# Task worktree


@pytest.fixture()
def task_project(demo_project: Path, tmp_path: Path) -> Path:
    _git(demo_project, "add", "-A")
    _git(demo_project, "commit", "-s", "-m", "factory: init")
    origin = tmp_path / "origin.git"
    subprocess.run(
        ["git", "init", "--bare", "-b", "main", str(origin)], check=True, capture_output=True
    )
    _git(demo_project, "remote", "add", "origin", str(origin))
    _git(demo_project, "push", "-u", "origin", "main")
    # Another session's branch is checked out: the task must not touch it.
    _git(demo_project, "switch", "-c", "other-session")
    return demo_project


def _task_executor(seen: dict[str, list]):  # type: ignore[no-untyped-def,type-arg]
    def execute(
        root: Path, role: str, prompt: str, **kwargs: object
    ) -> tuple[dict[str, object], list[str], UsageMetrics]:
        seen["roots"].append(root)
        seen["kwargs"].append(kwargs)
        if role == "implementer":
            (root / "implementation").mkdir(exist_ok=True)
            (root / "implementation/fix.py").write_text("FIXED = True\n", encoding="utf-8")
            return {"status": "ok", "summary": "done"}, ["implementation/fix.py"], UsageMetrics()
        seen["dirty_at_review"].append(_git(root, "status", "--porcelain"))
        seen["head_at_review"].append(_git(root, "log", "-1", "--format=%s"))
        return {"status": "ok", "summary": "fine", "findings": []}, [], UsageMetrics()

    return execute


def test_task_runs_in_its_own_worktree_and_commits_before_the_review(
    monkeypatch: pytest.MonkeyPatch, task_project: Path, tmp_path: Path
) -> None:
    monkeypatch.setattr("leitwerk.metrics.FACTORY_METRICS_DIR", tmp_path / "metrics")
    monkeypatch.setattr(
        "leitwerk.fasttrack.run_local_verify",
        lambda *_a, **_k: LocalVerifyResult("skipped", "skipped"),
    )
    seen: dict[str, list] = {"roots": [], "kwargs": [], "dirty_at_review": [], "head_at_review": []}  # type: ignore[type-arg]
    monkeypatch.setattr("leitwerk.cli._execute_role", _task_executor(seen))
    pushed: list[str] = []

    def fake_push(_root: Path, *, branch: str, **_kw: object) -> str:
        pushed.append(branch)
        return "https://github.com/o/r/pull/5"

    monkeypatch.setattr("leitwerk.fasttrack.push_fast_track_pr", fake_push)
    res = CliRunner().invoke(cli_app, ["task", "Fix overflow", "--repo-root", str(task_project)])
    assert res.exit_code == 0, res.output
    work_root = seen["roots"][0]
    assert work_root != task_project
    assert work_root.name.startswith("leitwerk-task-fix-overflow-")
    assert _NAME.match(work_root.name)
    # The main checkout kept its branch and stays clean.
    assert _git(task_project, "branch", "--show-current") == "other-session"
    assert _git(task_project, "status", "--porcelain") == ""
    assert not (task_project / "implementation/fix.py").exists()
    # The reviewer saw a committed, clean tree and the PR to publish the status on.
    assert seen["dirty_at_review"] == [""]
    assert seen["head_at_review"] == ["implementation: fix overflow"]
    assert seen["kwargs"][-1]["review_pr"] == "https://github.com/o/r/pull/5"
    assert pushed and set(pushed) == {"task/fix-overflow"}
    assert "task/fix-overflow" in _git(task_project, "branch", "--list", "task/*")
    # A finished task leaves no worktree behind.
    assert not work_root.exists()


def test_local_task_keeps_its_branch_without_a_pr(
    monkeypatch: pytest.MonkeyPatch, task_project: Path, tmp_path: Path
) -> None:
    monkeypatch.setattr("leitwerk.metrics.FACTORY_METRICS_DIR", tmp_path / "metrics")
    monkeypatch.setattr(
        "leitwerk.fasttrack.run_local_verify",
        lambda *_a, **_k: LocalVerifyResult("skipped", "skipped"),
    )
    seen: dict[str, list] = {"roots": [], "kwargs": [], "dirty_at_review": [], "head_at_review": []}  # type: ignore[type-arg]
    monkeypatch.setattr("leitwerk.cli._execute_role", _task_executor(seen))
    res = CliRunner().invoke(
        cli_app, ["task", "Fix overflow", "--local", "--repo-root", str(task_project)]
    )
    assert res.exit_code == 0, res.output
    assert seen["dirty_at_review"] == [""]
    assert all(kw.get("review_pr") is None for kw in seen["kwargs"])
    assert _git(task_project, "log", "task/fix-overflow", "-1", "--format=%s") == (
        "implementation: fix overflow"
    )
    assert _git(task_project, "branch", "--show-current") == "other-session"


def test_stopped_task_keeps_its_worktree(
    monkeypatch: pytest.MonkeyPatch, task_project: Path, tmp_path: Path
) -> None:
    monkeypatch.setattr("leitwerk.metrics.FACTORY_METRICS_DIR", tmp_path / "metrics")
    roots: list[Path] = []

    def execute(
        root: Path, role: str, _prompt: str, **_kw: object
    ) -> tuple[dict[str, object], list[str], UsageMetrics]:
        roots.append(root)
        (root / "implementation").mkdir(exist_ok=True)
        (root / "implementation/wip.py").write_text("x = 1\n", encoding="utf-8")
        return {"status": "halt", "summary": "no spec"}, ["implementation/wip.py"], UsageMetrics()

    monkeypatch.setattr("leitwerk.cli._execute_role", execute)
    res = CliRunner().invoke(
        cli_app, ["task", "Fix overflow", "--local", "--repo-root", str(task_project)]
    )
    assert res.exit_code == 2
    assert (roots[0] / "implementation/wip.py").is_file()
    assert _git(task_project, "status", "--porcelain") == ""
