from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from leitwerk.journal import append_entry, ensure_journal_files, read_entries
from leitwerk.scaffold import init_project, upgrade_project


@pytest.fixture()
def demo_project(tmp_path: Path) -> Path:
    root = tmp_path / "demo-project"
    subprocess.run(["git", "init", "-b", "main", str(root)], check=True, capture_output=True)
    subprocess.run(
        ["git", "-C", str(root), "config", "user.name", "Test User"],
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "-C", str(root), "config", "user.email", "test@example.com"],
        check=True,
        capture_output=True,
    )
    init_project(root, project_name="demo-project", codeowner="@dev")
    return root


def test_scaffold_creates_union_journal_and_preserves_history(demo_project: Path) -> None:
    journal = demo_project / ".leitwerk/orchestrator.jsonl"
    journal.write_text('{"goal":"kept"}\n', encoding="utf-8")
    attributes = demo_project / ".gitattributes"
    attributes.write_text("*.dat binary\n", encoding="utf-8")

    upgrade_project(demo_project)
    upgrade_project(demo_project)

    assert journal.read_text(encoding="utf-8") == '{"goal":"kept"}\n'
    assert attributes.read_text(encoding="utf-8") == (
        "*.dat binary\n.leitwerk/orchestrator.jsonl merge=union\n"
    )
    assert ensure_journal_files(demo_project) == []


def test_read_entries_returns_last_valid_entries_and_skips_malformed_tail(
    demo_project: Path,
) -> None:
    journal = demo_project / ".leitwerk/orchestrator.jsonl"
    journal.write_text('{"n":1}\nnot json\n{"n":2}\n{"n":3}\n', encoding="utf-8")

    assert read_entries(demo_project, 2) == [{"n": 2}, {"n": 3}]


def test_append_entry_writes_context_and_a_single_json_line(
    demo_project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("leitwerk.journal.get_work_mode", lambda _root: "all")
    entry = append_entry(
        demo_project,
        goal="ship it",
        work="implemented",
        result="done",
        next_step="review",
        blockers="none",
    )

    stored = (demo_project / ".leitwerk/orchestrator.jsonl").read_text(encoding="utf-8")
    assert len(stored.splitlines()) == 1
    assert json.loads(stored) == entry
    assert entry["operator"] == "Test User"
    assert entry["work_mode"] == "all"
    assert entry["goal"] == "ship it"
    assert entry["next"] == "review"


def test_parallel_branches_keep_both_checkpoints(demo_project: Path) -> None:
    def git(*args: str) -> None:
        subprocess.run(["git", *args], cwd=demo_project, check=True, capture_output=True)

    git("add", ".gitattributes", ".leitwerk/orchestrator.jsonl")
    git("commit", "-m", "Seed operator journal")
    git("branch", "peer")
    for branch in ("main", "peer"):
        git("switch", branch)
        append_entry(
            demo_project,
            goal=branch,
            work="Check a workspace\nwith two sources",
            result="passed",
            next_step="Review #42",
        )
        git("commit", "-m", "Append checkpoint", "--", ".leitwerk/orchestrator.jsonl")
    git("merge", "--no-edit", "main")
    entries = read_entries(demo_project)
    assert len(entries) == 2
    assert {item["goal"] for item in entries} == {"main", "peer"}


def test_tail_handles_long_entries_across_blocks(demo_project: Path) -> None:
    journal = demo_project / ".leitwerk/orchestrator.jsonl"
    records = [{"n": n, "work": "ä" * 8300} for n in range(12)]
    journal.write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in records),
        encoding="utf-8",
    )
    assert read_entries(demo_project) == records[-3:]
