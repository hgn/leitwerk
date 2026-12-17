# ruff: noqa: F811
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from testleitwerk import (  # noqa: F401  (autouse fixtures keep gh and the cache offline)
    _git_init_repo,
    _patch_ticket_github,
    demo_project,
    isolate_leitwerk_cache,
    no_network_gh,
    no_shell_model_profile,
)
from typer.testing import CliRunner

from leitwerk import testfirst
from leitwerk.adapters import UsageMetrics
from leitwerk.cli import app as cli_app
from leitwerk.github import TicketIssue
from leitwerk.mergegate import ReviewGate
from leitwerk.models import TicketTestFirst

CFG = TicketTestFirst()


@pytest.mark.parametrize(
    ("labels", "body", "expected"),
    [
        (("type:slice",), "no ids", True),
        ((), "Implements REQ-0007 and REQ-0008", True),
        ((), "plain refactor", False),
        (("type:defect",), "fix a typo", False),
        (("type:slice", "test-first:waived"), "REQ-0007", False),
    ],
)
def test_trigger(labels: tuple[str, ...], body: str, expected: bool) -> None:
    assert testfirst.should_run(CFG, labels, body) is expected


def test_trigger_disabled_and_custom_labels() -> None:
    assert not testfirst.should_run(TicketTestFirst(enabled=False), ("type:slice",), "REQ-0001")
    custom = TicketTestFirst(labels=["kind:feature"], waiver_label="skip")
    assert testfirst.should_run(custom, ("kind:feature",), "")
    assert not testfirst.should_run(custom, ("kind:feature", "skip"), "")


@pytest.mark.parametrize(
    ("paths", "changed", "expected"),
    [
        ([], ["docs/readme.md"], True),
        (["impl/core/"], ["impl/core/lib.rs"], True),
        (["impl/core"], ["impl/core2/lib.rs"], False),
        (["impl/core/", "impl/cli/"], ["docs/a.md", "impl/cli/main.rs"], True),
        (["impl/core/"], ["docs/a.md"], False),
    ],
)
def test_contract_paths(paths: list[str], changed: list[str], expected: bool) -> None:
    cfg = TicketTestFirst(contract_paths=paths)
    assert testfirst.touches_contract(cfg, changed) is expected


def test_implementer_may_not_touch_component_tests() -> None:
    testfirst.guard_component_tests(["implementation/app.py", "tests/scenarios/a.yaml"])
    with pytest.raises(PermissionError, match=r"tests/component/test-a\.py"):
        testfirst.guard_component_tests(["implementation/app.py", "tests/component/test-a.py"])


def test_closing_issue() -> None:
    assert testfirst.closing_issue("Closes #42\n\njournal") == "42"
    assert testfirst.closing_issue("no link") is None


def _repo_with_tests(tmp_path: Path, tagged: str) -> Path:
    _git_init_repo(tmp_path)
    (tmp_path / "tests/component").mkdir(parents=True)
    (tmp_path / "tests/component/test-a.py").write_text(tagged, encoding="utf-8")
    (tmp_path / "base.txt").write_text("x\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(tmp_path), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "commit", "-qm", "base"], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "checkout", "-qb", "feat"], check=True)
    (tmp_path / "impl.txt").write_text("y\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(tmp_path), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "commit", "-qm", "impl"], check=True)
    return tmp_path


def _issue(monkeypatch: pytest.MonkeyPatch, labels: tuple[str, ...], body: str) -> None:
    monkeypatch.setattr(
        testfirst,
        "fetch_issue",
        lambda _r, n: TicketIssue(number=n, title="t", body=body, labels=labels),
    )
    monkeypatch.setattr(testfirst, "load_test_first", lambda _r: CFG)


def test_gate_lists_missing_requirement_ids(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    root = _repo_with_tests(tmp_path, "# REQ-0001\n")
    _issue(monkeypatch, ("type:slice",), "Covers REQ-0001, REQ-0002 and REQ-0003.")
    msg = testfirst.pr_blocker(root, "5", base="main")
    assert msg == "No blind component test for REQ-0002, REQ-0003 (tests/component)"


def test_gate_passes_when_all_ids_are_tagged(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    root = _repo_with_tests(tmp_path, "# REQ-0001 REQ-0002\n")
    _issue(monkeypatch, ("type:slice",), "REQ-0001 REQ-0002")
    assert testfirst.pr_blocker(root, "5", base="main") == ""


def test_gate_respects_waiver_and_contract_paths(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    root = _repo_with_tests(tmp_path, "")
    _issue(monkeypatch, ("type:slice", "test-first:waived"), "REQ-0009")
    assert testfirst.pr_blocker(root, "5", base="main") == ""
    _issue(monkeypatch, ("type:slice",), "REQ-0009")
    monkeypatch.setattr(
        testfirst, "load_test_first", lambda _r: TicketTestFirst(contract_paths=["core"])
    )
    assert testfirst.pr_blocker(root, "5", base="main") == ""


def test_blocker_turns_an_approved_review_into_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    posted: list[tuple[str, str]] = []
    gate = ReviewGate(Path("."), "a/b", "abc", "feat")
    monkeypatch.setattr(gate, "_publish", lambda state, desc: posted.append((state, desc)))
    approved = {"status": "ok", "stage1_spec_ok": True, "stage2_quality_ok": True}
    gate.finish(approved, "No blind component test for REQ-0002 (tests/component)")
    gate.finish(approved)
    assert posted[0][0] == "failure"
    assert "REQ-0002" in posted[0][1]
    assert posted[1][0] == "success"


def _run_ticket(
    monkeypatch: pytest.MonkeyPatch,
    demo_project: Path,
    tmp_path: Path,
    implementer_files: list[str],
    labels: tuple[str, ...] = ("type:slice",),
    prompts: dict[str, str] | None = None,
) -> tuple[object, list[str], list[str]]:
    _patch_ticket_github(monkeypatch, tmp_path)
    roles_run: list[str] = []
    committed: list[object] = []
    halts: list[str] = []
    monkeypatch.setattr(
        "leitwerk.cli.fetch_issue",
        lambda _r, n: TicketIssue(number=n, title="[SLICE] Demo", body="REQ-0001", labels=labels),
    )

    def fake_commit(_r: object, **kw: object) -> str:
        committed.append(kw)
        return "b"

    monkeypatch.setattr("leitwerk.cli.commit_ticket_branch", fake_commit)
    monkeypatch.setattr("leitwerk.cli.red_check_warning", lambda _r: "WARNING: all green")
    monkeypatch.setattr(
        "leitwerk.cli.mark_issue_halt", lambda _r, _i, role, *_a, **_k: halts.append(role)
    )

    def fake_execute(
        _root: Path, role: str, prompt: str, **_kw: object
    ) -> tuple[dict[str, object], list[str], UsageMetrics]:
        roles_run.append(role)
        if prompts is not None:
            prompts[role] = prompt
        if role == "component-test-author":
            return (
                {"status": "ok", "summary": "tests"},
                ["tests/component/test-a.py"],
                UsageMetrics(),
            )
        if role == "reviewer":
            return {"status": "ok", "summary": "ok"}, [], UsageMetrics()
        return {"status": "ok", "summary": "done"}, implementer_files, UsageMetrics()

    monkeypatch.setattr("leitwerk.cli._execute_role", fake_execute)
    res = CliRunner().invoke(
        cli_app, ["ticket", "--issue", "42", "--no-auto-merge", "--repo-root", str(demo_project)]
    )
    return res, roles_run, halts if not committed else [*halts, "committed"]


def test_ticket_runs_test_author_between_planner_and_implementer(
    monkeypatch: pytest.MonkeyPatch, demo_project: Path, tmp_path: Path
) -> None:
    res, roles_run, extra = _run_ticket(
        monkeypatch, demo_project, tmp_path, ["implementation/a.py"]
    )
    assert res.exit_code == 0, res.output  # type: ignore[attr-defined]
    assert roles_run == ["planner", "component-test-author", "implementer", "reviewer"]
    assert "[1/4] planner" in res.output  # type: ignore[attr-defined]
    assert "[4/4] reviewer" in res.output  # type: ignore[attr-defined]
    assert "committed" in extra


def test_test_author_prompt_carries_the_recorded_test_cases(
    monkeypatch: pytest.MonkeyPatch, demo_project: Path, tmp_path: Path
) -> None:
    record = demo_project / ".leitwerk/phase-checks.yaml"
    record.parent.mkdir(parents=True, exist_ok=True)
    record.write_text(
        "concept:\n"
        '  REQ-0001: {hash: 0123456789abcdef, checked: 2026-12-17, cases: ["Given a, when b"]}\n'
        '  REQ-0002: {hash: 0123456789abcdef, checked: 2026-12-17, cases: ["Given x, when y"]}\n'
        "quality: {}\nchanges: {}\n",
        encoding="utf-8",
    )
    prompts: dict[str, str] = {}
    res, _roles, _extra = _run_ticket(
        monkeypatch, demo_project, tmp_path, ["implementation/a.py"], prompts=prompts
    )
    assert res.exit_code == 0, res.output  # type: ignore[attr-defined]
    prompt = prompts["component-test-author"]
    assert "mandatory" in prompt
    assert "- REQ-0001: Given a, when b" in prompt
    assert "Given x, when y" not in prompt  # REQ-0002 is not a REQ of this ticket


def test_test_author_prompt_without_recorded_cases_is_unchanged(
    monkeypatch: pytest.MonkeyPatch, demo_project: Path, tmp_path: Path
) -> None:
    prompts: dict[str, str] = {}
    _run_ticket(monkeypatch, demo_project, tmp_path, ["implementation/a.py"], prompts=prompts)
    assert "Recorded test cases" not in prompts["component-test-author"]


def test_ticket_without_trigger_keeps_three_steps(
    monkeypatch: pytest.MonkeyPatch, demo_project: Path, tmp_path: Path
) -> None:
    res, roles_run, _ = _run_ticket(
        monkeypatch, demo_project, tmp_path, ["implementation/a.py"], labels=("test-first:waived",)
    )
    assert res.exit_code == 0, res.output  # type: ignore[attr-defined]
    assert roles_run == ["planner", "implementer", "reviewer"]


def test_ticket_halts_when_implementer_edits_component_tests(
    monkeypatch: pytest.MonkeyPatch, demo_project: Path, tmp_path: Path
) -> None:
    res, roles_run, halts = _run_ticket(
        monkeypatch, demo_project, tmp_path, ["implementation/a.py", "tests/component/test-a.py"]
    )
    assert res.exit_code == 2  # type: ignore[attr-defined]
    assert "reviewer" not in roles_run
    assert "implementer" in halts
    assert "read-only component tests" in res.output  # type: ignore[attr-defined]


def test_ci_gate_sets_failure_status_and_exits_nonzero(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    posted: list[tuple[str, str, str]] = []
    monkeypatch.setattr("leitwerk.cli.blind_test_blocker", lambda *_a, **_kw: "No blind test")

    class Res:
        ok = True
        stderr = ""

    def fake_status(_r: object, sha: str, state: str, desc: str) -> Res:
        posted.append((sha, state, desc))
        return Res()

    monkeypatch.setattr("leitwerk.cli.set_commit_status", fake_status)
    res = CliRunner().invoke(
        cli_app,
        [
            *("review-status", "--skip-unreviewed", "--pr", "7", "--base", "b", "--head", "h"),
            *("--repo-root", str(tmp_path)),
        ],
    )
    assert res.exit_code == 1
    assert posted == [("h", "failure", "No blind test")]
    assert "No blind test" in res.output
