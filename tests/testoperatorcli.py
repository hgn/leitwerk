from pathlib import Path

import pytest
from typer.testing import CliRunner

from leitwerk.cli import app


def test_work_mode_and_owner_guard(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    runner = CliRunner()
    state = tmp_path / ".leitwerk"
    state.mkdir()
    local = state / "local.toml"
    local.write_text('model_profile = "cheap"\n', encoding="utf-8")
    root = ["--repo-root", str(tmp_path)]
    assert "individual" in runner.invoke(app, ["work-mode", *root]).output
    assert runner.invoke(app, ["work-mode", "everyone", *root]).exit_code != 0
    assert runner.invoke(app, ["work-mode", "all", *root]).exit_code == 0
    assert "all" in runner.invoke(app, ["work-mode", *root]).output
    assert "cheap" in local.read_text(encoding="utf-8")
    assert runner.invoke(app, ["work-mode", "individual", *root]).exit_code == 0
    monkeypatch.setattr("leitwerk.autopilot.get_authenticated_login", lambda root: "lee")
    monkeypatch.setattr(
        "leitwerk.autopilot.fetch_issue_ownership",
        lambda root, issue: {
            "number": 42,
            "author": {"login": "lee"},
            "assignees": [{"login": "jo"}],
        },
    )
    result = runner.invoke(app, ["ticket", "--issue", "42", *root])
    assert result.exit_code == 1
    assert "jo" in result.output


def test_journal_cli_limits_and_partial_write(tmp_path: Path) -> None:
    runner = CliRunner()
    state = tmp_path / ".leitwerk"
    state.mkdir()
    path = state / "orchestrator.jsonl"
    path.write_text('{"goal":"old"}\n' + '{"goal":"new"}\n' * 3, encoding="utf-8")
    args = ["journal", "--repo-root", str(tmp_path)]
    result = runner.invoke(app, args)
    assert result.exit_code == 0
    assert "old" not in result.output and result.output.count("new") == 3
    assert "old" in runner.invoke(app, [*args, "--last", "4"]).output
    before = path.read_bytes()
    assert runner.invoke(app, [*args, "--goal", "partial"]).exit_code != 0
    assert path.read_bytes() == before
