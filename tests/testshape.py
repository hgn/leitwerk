from __future__ import annotations

import json
import subprocess
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from testproposal import FakeForge, add_existing_hlr, fill_vision, git, invoke

from leitwerk.adapters import ClaudeAdapter, InvocationSpec, UsageMetrics, claude_denied_tools
from leitwerk.brief import (
    brief_package,
    render_brief,
    replace_package_block,
    validate_brief,
    validate_briefs,
)
from leitwerk.config import load_role_cards, load_roles_config
from leitwerk.github import GhResult
from leitwerk.metrics import load_ticket_metrics
from leitwerk.models import RoleModelConfig
from leitwerk.proposal import ChangePackage, Touch, package_comment
from leitwerk.research import (
    add_months,
    inspect_research,
    render_research,
    validate_research,
)
from leitwerk.scaffold import init_project, upgrade_project
from leitwerk.validate import validate_repo

TODAY = date(2026, 12, 16)


class ShapeForge(FakeForge):
    def __call__(self, args: list[str], cwd: Path, *, input_text: str | None = None) -> GhResult:
        if args[:2] == ["repo", "view"]:
            return GhResult(True, "https://github.com/o/r\n", "")
        return super().__call__(args, cwd, input_text=input_text)


@pytest.fixture()
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("LEITWERK_WORKTREE_DIR", str(tmp_path / "worktrees"))
    root = tmp_path / "demo"
    root.mkdir()
    git(root, "init", "-b", "main")
    git(root, "config", "user.name", "Test User")
    git(root, "config", "user.email", "test@example.com")
    init_project(root, project_name="demo", codeowner="@dev", leitwerk_ref="v0.1.0")
    git(root, "add", "-A")
    git(root, "commit", "-m", "seed")
    return root


@pytest.fixture()
def forge(monkeypatch: pytest.MonkeyPatch) -> ShapeForge:
    fake = ShapeForge()
    monkeypatch.setattr("leitwerk.github._run_gh", fake)
    return fake


def shape_package(number: int = 1, **overrides: Any) -> ChangePackage:
    data: dict[str, Any] = {
        "proposal": number,
        "levels": ["hlr", "req"],
        "touches": {
            "hlr": Touch(add=["Compare baselines"]),
            "req": Touch(add=["a", "b", "c", "d"]),
        },
        "route": "shape",
    }
    return ChangePackage(**{**data, **overrides})


def good_brief(
    number: int = 1, recommendation: str = "go with slice 1", package: ChangePackage | None = None
) -> str:
    package = package or shape_package(number)
    block = render_brief(proposal=number, title="Compare", created=TODAY, package=package)
    block = block[block.index("```yaml") :]
    return f"""---
proposal: {number}
created: 2026-12-16
---

# Initiative: Compare

## Source

Proposal: #{number}. Compare two baselines.

## Frame

### Problem and users

Operators cannot see what changed.

### Non-goals

No GUI.

## Placement

Reuse the status component. Alternative: a new diff component, one more integration.

## Impact

| Dimension | Change | Build new | Evidence |
|---|---|---|---|
| Code | status | diff | repo |

## Slices

### Slice 1: CLI diff

Outcome: a text diff. Size S, confidence medium.

### Slice 2: GUI view

Outcome: a screen. Size M, confidence low.

## Cost

- Scope: 2 slices
- Range: 3 to 5 tickets
- Risk: unknown format of old locks
- Confidence: medium

## Evidence

No external facts.

## Recommendation

{recommendation}

Slice 1 is cheap and useful alone.

## Change package

{block}
"""


def write_brief(root: Path, text: str, name: str = "compare.md") -> Path:
    path = root / "discovery/initiatives" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


# Brief template and validation


def test_rendered_skeleton_carries_the_package_and_fails_validation(project: Path) -> None:
    text = render_brief(proposal=1, title="Compare", created=TODAY, package=shape_package())
    assert "# Initiative: Compare" in text
    assert "{{" not in text
    package = brief_package(text)
    assert package is not None and package.route == "shape" and package.proposal == 1
    path = write_brief(project, text)
    errors = validate_brief(project, path)
    assert any("[OPEN] marker(s) left" in e for e in errors)
    assert any("Slices has 2 slice" not in e for e in errors)


def test_complete_brief_passes(project: Path) -> None:
    path = write_brief(project, good_brief())
    assert validate_brief(project, path) == []
    report = validate_repo(project)
    assert report.ok, report.errors


@pytest.mark.parametrize(
    "value", ["", "maybe", "go and park", "go with slice 2", "needs discovery"]
)
def test_invalid_recommendation_fails(project: Path, value: str) -> None:
    path = write_brief(project, good_brief(recommendation=value or "\n"))
    errors = validate_brief(project, path)
    assert any("Recommendation must start with exactly one of" in e for e in errors), errors


@pytest.mark.parametrize(
    "value", ["go", "go with slice 1", "spike first", "more discovery", "park", "no", "`park`"]
)
def test_every_allowed_recommendation_passes(project: Path, value: str) -> None:
    path = write_brief(project, good_brief(recommendation=value))
    assert validate_brief(project, path) == []


def test_brief_without_package_block_fails(project: Path) -> None:
    text = good_brief()
    text = text[: text.index("```yaml")]
    errors = validate_brief(project, write_brief(project, text))
    assert any("Change package has no `# leitwerk:change-package` yaml block" in e for e in errors)


def test_brief_with_invalid_package_fails(project: Path) -> None:
    text = good_brief().replace("route: shape", "route: [")
    errors = validate_brief(project, write_brief(project, text))
    assert any("change package block is invalid" in e for e in errors), errors


def test_package_for_another_proposal_fails(project: Path) -> None:
    text = good_brief().replace("proposal: 1\nlevels", "proposal: 9\nlevels")
    errors = validate_brief(project, write_brief(project, text))
    assert any("change package is for proposal #9, the brief for #1" in e for e in errors), errors


@pytest.mark.parametrize("count", [0, 1, 6])
def test_slice_count_must_be_two_to_five(project: Path, count: int) -> None:
    slices = "".join(f"### Slice {i}: s\n\nx\n\n" for i in range(1, count + 1))
    text = good_brief()
    start, end = text.index("### Slice 1"), text.index("## Cost")
    errors = validate_brief(project, write_brief(project, text[:start] + slices + text[end:]))
    assert any(f"Slices has {count} slice(s)" in e for e in errors), errors


def test_missing_section_and_bad_frontmatter_are_named(project: Path) -> None:
    text = good_brief().replace("## Cost", "## Price")
    errors = validate_brief(project, write_brief(project, text))
    assert any("missing section '## Cost'" in e for e in errors)
    errors = validate_brief(
        project, write_brief(project, good_brief().replace("proposal: 1\n", "", 1))
    )
    assert any("frontmatter needs `proposal: <issue number>`" in e for e in errors), errors


def test_evidence_link_must_resolve(project: Path) -> None:
    text = good_brief().replace("No external facts.", "See [pkce](../research/oauth-pkce.md).")
    path = write_brief(project, text)
    errors = validate_brief(project, path)
    assert any("discovery/research/oauth-pkce.md, which does not exist" in e for e in errors)
    research = project / "discovery/research/oauth-pkce.md"
    research.parent.mkdir(parents=True)
    research.write_text(
        render_research(
            topic="oauth-pkce",
            question="PKCE?",
            created=TODAY,
            expires=add_months(TODAY, 12),
            findings=[finding()],
            gaps=[],
        ),
        encoding="utf-8",
    )
    assert validate_brief(project, path) == []


def test_replace_package_block_keeps_the_rest(project: Path) -> None:
    text = good_brief()
    changed = shape_package(route="baseline", overlaps=["PROP-2"])
    out = replace_package_block(text, changed)
    package = brief_package(out)
    assert package is not None and package.route == "baseline" and package.overlaps == ["PROP-2"]
    assert out.split("## Change package")[0] == text.split("## Change package")[0]


def test_prose_hygiene_hits_briefs_but_not_research(project: Path) -> None:
    write_brief(project, good_brief().replace("a text diff", "a text diff — fast"))
    errors = validate_repo(project).errors
    assert any(
        "Disallowed em-dash or en-dash in discovery/initiatives/compare.md" in e for e in errors
    )
    (project / "discovery/initiatives/compare.md").unlink()
    path = project / "discovery/research/range.md"
    path.parent.mkdir(parents=True)
    path.write_text(
        render_research(
            topic="range",
            question="Which ports?",
            created=TODAY,
            expires=add_months(TODAY, 12),
            findings=[finding(quote="ports 1024\u201365535")],
            gaps=[],
        ),
        encoding="utf-8",
    )
    assert validate_repo(project).ok


# Research files


def finding(**overrides: Any) -> dict[str, Any]:
    base = {
        "claim": "PKCE is required for public clients",
        "source": "https://datatracker.ietf.org/doc/html/rfc9700",
        "quote": "Public clients MUST use PKCE",
        "confidence": "high",
    }
    return {**base, **overrides}


def research_file(root: Path, slug: str = "oauth-pkce", **overrides: Any) -> Path:
    args: dict[str, Any] = {
        "topic": slug,
        "question": "Which PKCE flow?",
        "created": TODAY,
        "expires": add_months(TODAY, 12),
        "findings": [finding()],
        "gaps": [],
    }
    path = root / "discovery/research" / f"{slug}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render_research(**{**args, **overrides}), encoding="utf-8")
    return path


def test_add_months_clamps_to_month_end() -> None:
    assert add_months(date(2026, 1, 31), 1) == date(2026, 2, 28)
    assert add_months(date(2026, 12, 16), 12) == date(2027, 12, 16)
    assert add_months(date(2028, 2, 29), 12) == date(2029, 2, 28)


def test_valid_research_file(project: Path) -> None:
    path = research_file(project)
    found = inspect_research(path, TODAY)
    assert (found.status, found.problems) == ("valid", [])
    assert found.expires == date(2027, 12, 16)
    assert validate_repo(project).ok


def test_expired_research_is_a_warning(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    research_file(project)
    monkeypatch.setattr("leitwerk.validate.today", lambda: date(2028, 1, 1))
    report = validate_repo(project)
    assert report.ok
    assert report.warnings == ["discovery/research/oauth-pkce.md: expired on 2027-12-16"]
    result = invoke(project, "validate")
    assert result.exit_code == 0
    assert "WARNING: discovery/research/oauth-pkce.md: expired on 2027-12-16" in result.output


def test_missing_source_is_an_error(project: Path) -> None:
    research_file(project, findings=[finding(), finding(source="no link here")])
    errors = validate_repo(project).errors
    assert errors == [
        "discovery/research/oauth-pkce.md: finding 2 has no source URL (http or https)"
    ]


@pytest.mark.parametrize(
    ("edit", "message"),
    [
        (lambda t: t.replace("expires: 2027-12-16\n", ""), "frontmatter needs `expires"),
        (lambda t: t.replace("created: 2026-12-16\n", ""), "frontmatter needs `created"),
        (lambda t: t.replace('question: "Which PKCE flow?"\n', ""), "needs a non-empty `question`"),
        (lambda t: t.replace("expires: 2027-12-16", "expires: 2026-01-01"), "is not after"),
        (lambda t: t.replace("topic: oauth-pkce", "topic: other"), "does not match the file name"),
        (lambda t: t.split("## Findings")[0], "missing section '## Findings'"),
        (lambda t: t.replace("- **F1.**", "F1."), "has no finding"),
    ],
)
def test_research_errors_are_precise(project: Path, edit: Any, message: str) -> None:
    path = research_file(project)
    path.write_text(edit(path.read_text("utf-8")), encoding="utf-8")
    errors = validate_repo(project).errors
    assert any(message in e for e in errors), errors


def test_research_file_name_must_be_a_slug(project: Path) -> None:
    path = research_file(project)
    path.rename(path.with_name("Bad Name.md"))
    errors, _ = validate_research(project, TODAY)
    assert any("lowercase hyphenated topic" in e for e in errors)


# Role card, harness, config


def test_researcher_card_is_read_only_without_shell(project: Path) -> None:
    card = load_role_cards(project)["researcher"]
    assert card.mount_rw == []
    assert "shell" not in card.tools and "write" not in card.tools
    assert set(card.tools) == {"read", "web-search", "web-fetch"}
    assert card.skills == ["research"]
    assert "researcher" in load_roles_config(project).roles


def test_every_profile_gives_the_researcher_a_cheap_model(project: Path) -> None:
    from leitwerk.modelprofile import load_profiles

    for name, body in load_profiles(project / ".leitwerk")["profiles"].items():
        assert body["researcher"] != body["discoverer"], name
        assert any(tag in body["researcher"] for tag in ("haiku", "luna", "hydrogen")), name
        assert body["researcher"].split("@")[1].startswith("low"), name


def test_role_card_tool_rules_are_validated(project: Path) -> None:
    card = project / ".agents/roles/researcher.md"
    text = card.read_text("utf-8")
    card.write_text(text.replace("tools: [read,", "tools: [fly, read,"), encoding="utf-8")
    assert any("unknown tool 'fly'" in e for e in validate_repo(project).errors)
    card.write_text(text.replace("mount_rw: []", "mount_rw: [discovery]"), encoding="utf-8")
    assert any("no write tool but mounts rw" in e for e in validate_repo(project).errors)


def test_claude_command_switches_shell_and_write_off(project: Path) -> None:
    assert claude_denied_tools(()) == []
    assert claude_denied_tools(("read", "web-fetch")) == [
        "Bash",
        "Edit",
        "Write",
        "NotebookEdit",
    ]
    assert claude_denied_tools(("read", "write", "shell")) == []
    cfg = RoleModelConfig.model_validate(
        {"adapter": "claude", "model": "claude-haiku-5-5", "effort": "low", "timeout_seconds": 60}
    )
    cmd = ClaudeAdapter().build_command(
        InvocationSpec("researcher", cfg, "the prompt", tools=("read", "web-fetch"))
    )
    at = cmd.index("--disallowedTools")
    assert cmd[at + 1 : at + 5] == ["Bash", "Edit", "Write", "NotebookEdit"]
    assert cmd[at + 5].startswith("--") and cmd[-1] == "the prompt"
    plain = ClaudeAdapter().build_command(InvocationSpec("implementer", cfg, "p"))
    assert "--disallowedTools" not in plain


def test_budget_default_and_template(project: Path) -> None:
    from leitwerk.config import load_budgets_config

    assert load_budgets_config(project).discovery.research_expiry_months == 12
    assert "research_expiry_months = 12" in (project / ".leitwerk/config/budgets.toml").read_text(
        "utf-8"
    )


def test_rendered_templates_are_not_copied_into_projects(project: Path) -> None:
    assert not (project / "discovery/initiative.md").exists()
    assert not (project / "discovery/research.md").exists()
    report = upgrade_project(project)
    assert not any(name.endswith(("initiative.md", "research.md")) for name in report.created)


def test_upgrade_adds_the_researcher_role(project: Path) -> None:
    roles = project / ".leitwerk/config/roles.toml"
    roles.write_text(roles.read_text("utf-8").split("\n[roles.researcher]")[0], "utf-8")
    report = upgrade_project(project)
    assert "Added the researcher role to roles.toml." in report.notes
    assert "researcher" in load_roles_config(project).roles


def test_grilling_loads_research_for_external_facts(project: Path) -> None:
    text = (project / ".agents/skills/grilling/SKILL.md").read_text("utf-8")
    assert "## External facts" in text and 'leitwerk research "<question>"' in text
    assert "accepted ADR" in text and "cites it" in text
    shape = (project / ".agents/skills/shape/SKILL.md").read_text("utf-8")
    for word in ("exactly one of", "go with slice 1", "spike first", "no tickets"):
        assert word in shape.replace("**", "") or word in shape


# leitwerk research


def fake_researcher(
    monkeypatch: pytest.MonkeyPatch, payload: dict[str, Any], calls: list[dict[str, Any]]
) -> None:
    def run_role(root: Path, role: str, prompt: str, **kwargs: Any) -> tuple[Any, ...]:
        assert role == "researcher" and kwargs["skill"] == "research"
        calls.append({"prompt": prompt, **kwargs})
        if kwargs["dry_run"]:
            return {"runtime": "unboxed", "dry_run_command": "agy --print ..."}, [], None
        return (
            payload,
            [],
            UsageMetrics(input_tokens=25, output_tokens=5, cached_input_tokens=10, cost_usd=0.005),
        )

    monkeypatch.setattr("leitwerk.cli._run_role", run_role)


def research_answer(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "role": "researcher",
        "status": "ok",
        "summary": "found it",
        "findings": [finding()],
        "gaps": ["Mobile clients are not covered."],
    }
    return {**base, **overrides}


def pin_today(monkeypatch: pytest.MonkeyPatch) -> None:
    class Pinned(date):
        @classmethod
        def today(cls) -> Pinned:
            return cls(2026, 12, 16)

    monkeypatch.setattr("leitwerk.shapecli.date", Pinned)


def test_research_missing_dispatches_and_writes(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pin_today(monkeypatch)
    calls: list[dict[str, Any]] = []
    fake_researcher(monkeypatch, research_answer(), calls)
    result = invoke(project, "research", "Which PKCE flow?", "--topic", "oauth-pkce")
    assert result.exit_code == 0, result.output
    assert "MISSING" in result.output and "Wrote discovery/research/oauth-pkce.md" in result.output
    text = (project / "discovery/research/oauth-pkce.md").read_text("utf-8")
    assert 'question: "Which PKCE flow?"' in text
    assert "created: 2026-12-16" in text and "expires: 2027-12-16" in text
    assert '  - Quote: "Public clients MUST use PKCE"' in text
    assert "- Mobile clients are not covered." in text
    assert inspect_research(project / "discovery/research/oauth-pkce.md", TODAY).status == "valid"
    assert validate_repo(project).ok
    assert len(calls) == 1 and "Today is 2026-12-16" in calls[0]["prompt"]
    (record,) = load_ticket_metrics(project)
    (step,) = record.steps
    assert (record.issue_title, step.role, step.status) == (
        "researcher/research",
        "researcher",
        "ok",
    )
    assert (step.input_tokens, step.output_tokens, step.cached_input_tokens, step.cost_usd) == (
        25,
        5,
        10,
        0.005,
    )


def test_research_valid_file_dispatches_nothing(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[dict[str, Any]] = []
    fake_researcher(monkeypatch, research_answer(), calls)
    research_file(project, created=date.today(), expires=add_months(date.today(), 12))
    result = invoke(project, "research", "Which PKCE flow?", "--topic", "oauth-pkce")
    assert result.exit_code == 0 and result.output.startswith("VALID until ")
    assert calls == []
    assert load_ticket_metrics(project) == []


@pytest.mark.parametrize("state", ["expired", "invalid"])
def test_research_refreshes_expired_and_invalid_files(
    project: Path, monkeypatch: pytest.MonkeyPatch, state: str
) -> None:
    pin_today(monkeypatch)
    calls: list[dict[str, Any]] = []
    fake_researcher(monkeypatch, research_answer(), calls)
    path = research_file(project, created=date(2024, 1, 1), expires=date(2025, 1, 1))
    if state == "invalid":
        path.write_text("no frontmatter\n", encoding="utf-8")
    result = invoke(project, "research", "Which PKCE flow?", "--topic", "oauth-pkce")
    assert result.exit_code == 0, result.output
    assert state.upper() in result.output
    assert len(calls) == 1 and f"({state})" in calls[0]["prompt"]
    assert "created: 2026-12-16" in path.read_text("utf-8")


def test_research_dry_run_dispatches_nothing_and_writes_nothing(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[dict[str, Any]] = []
    fake_researcher(monkeypatch, research_answer(), calls)
    result = invoke(project, "research", "Which PKCE flow?", "--dry-run")
    assert result.exit_code == 0 and "DRY-RUN: agy --print" in result.output
    assert calls[0]["dry_run"] is True
    assert not (project / "discovery/research").exists()
    assert load_ticket_metrics(project) == []


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        (research_answer(findings=[]), "returned no findings"),
        (research_answer(findings=[finding(source="notes.txt")]), "no http(s) source URL"),
        (research_answer(status="halt", summary="private sources"), "could not answer"),
    ],
)
def test_research_refuses_unusable_answers(
    project: Path, monkeypatch: pytest.MonkeyPatch, payload: dict[str, Any], message: str
) -> None:
    fake_researcher(monkeypatch, payload, [])
    result = invoke(project, "research", "Which PKCE flow?")
    assert result.exit_code == 1 and message in result.output
    assert not (project / "discovery/research").exists()


def test_research_topic_defaults_to_the_question_slug(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_researcher(monkeypatch, research_answer(), [])
    result = invoke(project, "research", "Which PKCE flow?")
    assert result.exit_code == 0
    assert (project / "discovery/research/which-pkce-flow.md").is_file()
    bad = invoke(project, "research", "x", "--topic", "Bad_Topic")
    assert bad.exit_code == 1 and "lowercase letters, digits and hyphens" in bad.output
    empty = invoke(project, "research", "  ")
    assert empty.exit_code == 1


def test_research_without_the_role_points_to_upgrade(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    roles = project / ".leitwerk/config/roles.toml"
    roles.write_text(roles.read_text("utf-8").split("\n[roles.researcher]")[0], "utf-8")
    result = invoke(project, "research", "Which PKCE flow?")
    assert result.exit_code == 1 and "unknown role 'researcher'" in result.output


# leitwerk shape


def seed_proposal(forge: ShapeForge, **package_overrides: Any) -> None:
    forge.add(1, "Compare two baselines", ["proposal"], "Show what changed between baselines.")
    forge.issues[1]["comments"].append(
        package_comment("Triage.", shape_package(**package_overrides))
    )


class Session:
    """Stands in for the interactive agent: records where it ran and what it did."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, work: Any) -> None:
        self.cwds: list[Path] = []
        self.cmds: list[list[str]] = []
        self.work = work
        monkeypatch.setattr("leitwerk.shapecli.run_session", self)

    def __call__(self, cmd: list[str], cwd: Path, *, dry_run: bool = False) -> int:
        self.cmds.append(cmd)
        self.cwds.append(cwd)
        return int(self.work(cwd) or 0)


def finish_brief(cwd: Path) -> None:
    path = cwd / "discovery/initiatives/compare-two-baselines.md"
    assert path.is_file(), "the tool writes the skeleton before the session"
    path.write_text(good_brief(), encoding="utf-8")


def test_shape_dry_run_writes_no_file(
    project: Path, forge: ShapeForge, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed_proposal(forge)
    seen: list[str] = []

    def work(cwd: Path) -> None:
        seen.append((cwd / "discovery/initiatives/compare-two-baselines.md").read_text("utf-8"))
        (cwd / "discovery/initiatives/compare-two-baselines.md").write_text("scribble", "utf-8")
        (cwd / "specs/glossary.yaml").write_text("terms: []\n# scribble\n", "utf-8")

    session = Session(monkeypatch, work)
    before = git(project, "status", "--porcelain")
    comments = list(forge.issues[1]["comments"])
    result = invoke(project, "shape", "1", "--dry-run")
    assert result.exit_code == 0, result.output
    assert "DRY-RUN:" in result.output and "nothing was written" in result.output
    assert "## Recommendation" in seen[0]
    assert session.cwds[0] != project and not session.cwds[0].exists()
    assert "dry run" in " ".join(session.cmds[0])
    assert git(project, "status", "--porcelain") == before
    assert not (project / "discovery/initiatives").exists()
    assert git(project, "branch", "--list", "proposal/*").strip() == ""
    assert git(project, "worktree", "list").count("\n") == 1
    assert forge.issues[1]["comments"] == comments
    assert load_ticket_metrics(project) == []


def test_shape_dry_run_excludes_metrics_from_nested_research(
    project: Path, forge: ShapeForge, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed_proposal(forge)
    calls: list[dict[str, Any]] = []
    fake_researcher(monkeypatch, research_answer(), calls)

    def run(
        cmd: list[str], *, cwd: str, env: dict[str, str], check: bool
    ) -> subprocess.CompletedProcess[str]:
        assert not check
        key = "LEITWERK_DISCARD_DISCOVERY_METRICS"
        with monkeypatch.context() as child:
            child.setenv(key, env[key])
            result = invoke(Path(cwd), "research", "Which PKCE flow?")
        assert result.exit_code == 0, result.output
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr("leitwerk.proposalcli.subprocess", SimpleNamespace(run=run))
    result = invoke(project, "shape", "1", "--dry-run")
    assert result.exit_code == 0, result.output
    assert len(calls) == 1
    assert load_ticket_metrics(project) == []


def test_shape_writes_the_brief_posts_the_package_and_commits(
    project: Path, forge: ShapeForge, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed_proposal(forge)
    session = Session(monkeypatch, finish_brief)
    result = invoke(project, "shape", "1")
    assert result.exit_code == 0, result.output
    branch = "proposal/1-compare-two-baselines"
    assert "Recommendation: go with slice 1" in result.output
    assert "leitwerk proposal accept 1" in result.output
    assert f"git push origin {branch}" in result.output
    # The session ran in a worktree on the branch, which is gone again; the checkout stayed put.
    assert session.cwds[0] != project and not session.cwds[0].exists()
    (record,) = load_ticket_metrics(project)
    (step,) = record.steps
    assert (record.issue_number, record.issue_title, record.outcome) == (
        "1",
        "discoverer/shape",
        "ok",
    )
    assert not step.usage_available
    assert git(project, "branch", "--show-current").strip() == "main"
    assert not (project / "discovery/initiatives").exists()
    assert git(project, "log", "-1", "--format=%an|%B", branch).startswith(
        "Test User|discovery: shape"
    )
    assert "Signed-off-by: Test User" in git(project, "log", "-1", "--format=%B", branch)
    shown = git(project, "show", f"{branch}:discovery/initiatives/compare-two-baselines.md")
    assert shown.startswith("---\nproposal: 1")
    comment = forge.issues[1]["comments"][-1]
    assert "Shaped. Brief: [discovery/initiatives/compare-two-baselines.md]" in comment
    assert f"https://github.com/o/r/blob/{branch}/discovery/initiatives" in comment
    assert "Recommendation: **go with slice 1**" in comment
    from leitwerk.proposal import parse_package

    posted = parse_package(comment)
    assert posted is not None and posted.route == "shape"
    assert git(project, "worktree", "list").count("\n") == 1


def test_shape_recomputes_route_and_overlaps_in_the_brief(
    project: Path, forge: ShapeForge, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed_proposal(forge)
    forge.add(2, "Other", ["proposal"])
    forge.issues[2]["comments"].append(
        package_comment(
            "t",
            ChangePackage(
                proposal=2,
                levels=["req"],
                touches={"req": Touch(change=["REQ-0142"])},
                route="baseline",
            ),
        )
    )

    def work(cwd: Path) -> None:
        path = cwd / "discovery/initiatives/compare-two-baselines.md"
        text = good_brief(
            package=ChangePackage(
                proposal=1,
                levels=["req"],
                touches={"req": Touch(change=["REQ-0142"])},
                route="ticket",
            )
        )
        path.write_text(text, encoding="utf-8")

    Session(monkeypatch, work)
    result = invoke(project, "shape", "1")
    assert result.exit_code == 0, result.output
    from leitwerk.proposal import parse_package

    posted = parse_package(forge.issues[1]["comments"][-1])
    assert posted is not None
    assert posted.route == "baseline" and posted.overlaps == ["PROP-2"]
    branch = "proposal/1-compare-two-baselines"
    stored = brief_package(
        git(project, "show", f"{branch}:discovery/initiatives/compare-two-baselines.md")
    )
    assert stored is not None and stored.route == "baseline"


def test_shape_invalid_brief_posts_nothing_and_keeps_the_worktree(
    project: Path, forge: ShapeForge, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed_proposal(forge)
    before = list(forge.issues[1]["comments"])
    session = Session(monkeypatch, lambda cwd: None)  # the skeleton still has its markers
    result = invoke(project, "shape", "1")
    assert result.exit_code == 1
    assert "marker(s) left" in result.output and "not valid yet" in result.output
    assert forge.issues[1]["comments"] == before
    assert session.cwds[0].exists()
    # A second run continues in the same worktree and keeps what is there.
    marker = session.cwds[0] / "discovery/initiatives/compare-two-baselines.md"
    marker.write_text(marker.read_text("utf-8") + "\nmy notes\n", "utf-8")
    again = Session(monkeypatch, lambda cwd: None)
    invoke(project, "shape", "1")
    assert again.cwds == session.cwds and "my notes" in marker.read_text("utf-8")


def test_shape_failing_session_leaves_everything(
    project: Path, forge: ShapeForge, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed_proposal(forge)
    Session(monkeypatch, lambda cwd: 7)
    result = invoke(project, "shape", "1")
    assert result.exit_code == 7
    assert len(forge.issues[1]["comments"]) == 1
    (record,) = load_ticket_metrics(project)
    assert record.outcome == "error" and record.steps[0].status == "error"
    assert not record.steps[0].usage_available


@pytest.mark.parametrize(
    ("setup", "message"),
    [
        ("no-package", "has no change package, run triage first"),
        ("discover", "run `leitwerk discover --proposal 1` first"),
        ("catch-up", "run `leitwerk discover --catch-up --proposal 1` first"),
        ("rejected", "already rejected"),
        ("accepted", "already accepted"),
        ("no-label", "has no `proposal` label"),
    ],
)
def test_shape_refuses_the_wrong_state(
    project: Path, forge: ShapeForge, monkeypatch: pytest.MonkeyPatch, setup: str, message: str
) -> None:
    seed_proposal(forge, route="discover" if setup in {"discover", "catch-up"} else "shape")
    if setup == "catch-up":
        add_existing_hlr(project)
    issue = forge.issues[1]
    if setup == "no-package":
        issue["comments"].clear()
    if setup in {"rejected", "accepted"}:
        issue["labels"].add(setup)
    if setup == "no-label":
        issue["labels"].clear()
    Session(monkeypatch, lambda cwd: None)
    result = invoke(project, "shape", "1")
    assert result.exit_code == 1 and message in result.output


def test_shape_notes_a_route_other_than_shape(
    project: Path, forge: ShapeForge, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed_proposal(forge, levels=["req"], touches={"req": Touch(change=["REQ-1"])}, route="baseline")
    Session(monkeypatch, finish_brief)
    result = invoke(project, "shape", "1")
    assert result.exit_code == 0
    assert "triage routed #1 to baseline; shaping on request" in result.output


def test_shape_command_names_the_discoverer_harness(
    project: Path, forge: ShapeForge, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed_proposal(forge)
    session = Session(monkeypatch, finish_brief)
    invoke(project, "shape", "1")
    cmd = session.cmds[0]
    assert cmd[0] == "agy" and "proposal #1" in cmd[-1]
    for word in ("shape", "grilling", 'leitwerk research "<question>"', "no tickets"):
        assert word in cmd[-1] or (word == "no tickets" and "create no tickets" in cmd[-1])


def test_initiative_files_are_checked_by_validate_briefs(project: Path) -> None:
    assert validate_briefs(project) == []
    write_brief(project, "no frontmatter")
    assert any("missing YAML frontmatter" in e for e in validate_briefs(project))


def test_selftest_and_init_state_stay_green(project: Path) -> None:
    fill_vision(project)
    assert validate_repo(project).ok
    assert json.dumps(sorted(p.name for p in (project / ".agents/skills").iterdir())).count("shape")
    assert (
        subprocess.run(["git", "-C", str(project), "status", "--short"], check=True).returncode == 0
    )
