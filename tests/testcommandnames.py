"""Step 4 of the project phases design: baseline and release commands, hints for old names."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
import typer.main
from testleitwerk import demo_project  # noqa: F401
from typer.testing import CliRunner

from leitwerk.cli import app

ROOT = Path(__file__).resolve().parents[1]
runner = CliRunner()


def test_baseline_freeze_and_check_behave_like_the_old_gates(demo_project: Path) -> None:  # noqa: F811
    (demo_project / "specs/spec.md").write_text(
        "# Spec\n\n## Open Questions\nNone.\n", encoding="utf-8"
    )
    root = ["--repo-root", str(demo_project)]
    res = runner.invoke(app, ["baseline", "freeze", "--baseline", "baseline-1", *root])
    assert res.exit_code == 0, res.output
    assert "==> Baseline freeze [phase:" in res.output
    assert "Baseline 'baseline-1' frozen" in res.output
    lock = json.loads((demo_project / "specs/baseline.lock.json").read_text(encoding="utf-8"))
    assert lock["baseline"] == "baseline-1"

    res = runner.invoke(app, ["baseline", "check", *root])
    assert res.exit_code == 0, res.output
    assert "Baseline check passed" in res.output

    (demo_project / "specs/spec.md").write_text("# Spec changed\n", encoding="utf-8")
    res = runner.invoke(app, ["baseline", "check", *root])
    assert res.exit_code == 1


def test_baseline_freeze_needs_the_baseline_option(demo_project: Path) -> None:  # noqa: F811
    res = runner.invoke(app, ["baseline", "freeze", "--repo-root", str(demo_project)])
    assert res.exit_code == 2


def test_baseline_check_without_lock_names_the_freeze(demo_project: Path) -> None:  # noqa: F811
    (demo_project / "specs/baseline.lock.json").unlink(missing_ok=True)
    res = runner.invoke(app, ["baseline", "check", "--repo-root", str(demo_project)])
    assert res.exit_code == 1
    assert "leitwerk baseline freeze" in res.output


def test_release_check_blocks_a_missing_holdout(demo_project: Path, tmp_path: Path) -> None:  # noqa: F811
    res = runner.invoke(
        app,
        [
            "release",
            "check",
            "--milestone",
            "baseline-1",
            "--out-dir",
            str(tmp_path / "evidence"),
            "--repo-root",
            str(demo_project),
        ],
    )
    assert res.exit_code == 1
    assert "==> Release check [phase:" in res.output


@pytest.mark.parametrize(
    ("old", "new"),
    [
        (["entry", "--baseline", "baseline-1"], "leitwerk baseline freeze"),
        (["ticket"], "leitwerk baseline check"),
        (["exit", "--milestone", "m", "--out-dir", "/tmp/x"], "leitwerk release check"),
        (["pilot-exit"], "leitwerk phase maintain"),
    ],
)
def test_old_gate_commands_name_the_new_one_and_exit_2(old: list[str], new: str) -> None:
    res = runner.invoke(app, ["gate", *old])
    assert res.exit_code == 2
    assert res.output.strip() == f"`gate {old[0]}` is now `{new}`"


def test_gate_group_is_hidden_from_the_top_level_help() -> None:
    out = runner.invoke(app, ["--help"]).output
    assert "baseline" in out and "release" in out
    assert " gate " not in out


def test_workflow_calls_release_check() -> None:
    wf = (ROOT / ".github/workflows/reusable-release.yml").read_text(encoding="utf-8")
    assert '"${LEITWERK[@]}" release check' in wf
    assert "gate exit" not in wf


def test_no_text_still_names_the_old_commands() -> None:
    old = ("gate entry", "gate ticket", "gate exit")
    skip = {"testcommandnames.py"}
    paths = [
        ROOT / "README.md",
        *sorted((ROOT / "src").rglob("*")),
        ROOT / ".github/workflows/reusable-release.yml",
    ]
    for path in paths:
        if not path.is_file() or path.suffix not in {".py", ".md", ".yml", ".yaml"}:
            continue
        if path.name in skip:
            continue
        text = path.read_text(encoding="utf-8")
        for name in old:
            for line in text.splitlines():
                if name in line:
                    # The hint table in cli.py and the changelog sentence in the README are the
                    # only places that may name an old command.
                    assert "is now" in line or "(was `" in line or "_OLD_GATE" in line, (
                        f"{path}: {line}"
                    )


def _walk(command: Any, path: tuple[str, ...]) -> list[tuple[tuple[str, ...], str]]:
    found = [(path, (command.help or command.short_help or "").strip())] if path else []
    if hasattr(command, "commands"):
        for name, sub in sorted(command.commands.items()):
            found.extend(_walk(sub, (*path, name)))
    return found


def test_every_command_has_a_help_line() -> None:
    commands = _walk(typer.main.get_command(app), ())
    assert len(commands) > 20
    missing = [" ".join(path) for path, help_text in commands if not help_text]
    assert missing == []


def test_release_workflow_allows_user_namespaces_before_the_check() -> None:
    wf = (ROOT / ".github/workflows/reusable-release.yml").read_text(encoding="utf-8")
    allow = wf.index("kernel.apparmor_restrict_unprivileged_userns=0")
    assert allow < wf.index("- name: Run release check and export evidence")
