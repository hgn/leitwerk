from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml
from typer.testing import CliRunner

from leitwerk.adapters import UsageMetrics
from leitwerk.cli import app
from leitwerk.config import (
    ensure_discovery_roles,
    ensure_researcher_role,
    load_project_roles_config,
)
from leitwerk.discovery import count_open_markers, vision_is_empty
from leitwerk.github import GhResult, IssueThread
from leitwerk.metrics import load_ticket_metrics
from leitwerk.modelprofile import effective_roles_config, load_profiles
from leitwerk.models import RolesConfig
from leitwerk.proposal import (
    ChangePackage,
    Touch,
    choose_route,
    find_overlaps,
    latest_package,
    package_comment,
    parse_package,
    slugify,
)
from leitwerk.scaffold import init_project, upgrade_project
from leitwerk.validate import validate_repo

runner = CliRunner()


def git(root: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(root), *args], check=True, capture_output=True, text=True
    )
    return done.stdout


@pytest.fixture()
def project(tmp_path: Path) -> Path:
    root = tmp_path / "demo"
    root.mkdir()
    git(root, "init", "-b", "main")
    git(root, "config", "user.name", "Test User")
    git(root, "config", "user.email", "test@example.com")
    init_project(root, project_name="demo", codeowner="@dev", leitwerk_ref="v0.1.0")
    git(root, "add", "-A")
    git(root, "commit", "-m", "seed")
    return root


class FakeForge:
    """Stands in for `gh`: issues with labels and comments, no network."""

    def __init__(self) -> None:
        self.issues: dict[int, dict[str, Any]] = {}
        self.calls: list[list[str]] = []

    def add(self, number: int, title: str, labels: list[str], body: str = "") -> None:
        self.issues[number] = {
            "number": number,
            "title": title,
            "body": body,
            "labels": set(labels),
            "state": "OPEN",
            "comments": [],
        }

    def _view(self, issue: dict[str, Any]) -> dict[str, Any]:
        return {
            **issue,
            "labels": [{"name": n} for n in sorted(issue["labels"])],
            "comments": [{"body": b} for b in issue["comments"]],
        }

    def __call__(self, args: list[str], cwd: Path, *, input_text: str | None = None) -> GhResult:
        self.calls.append(args)
        head = args[:2]
        if head == ["label", "create"]:
            return GhResult(True, "", "")
        if head == ["issue", "create"]:
            number = max(self.issues, default=0) + 1
            opts = dict(zip(args[2::2], args[3::2], strict=False))
            labels = [args[i + 1] for i, a in enumerate(args) if a == "--label"]
            self.add(number, opts["--title"], labels, opts["--body"])
            return GhResult(True, f"https://github.com/o/r/issues/{number}\n", "")
        if head == ["issue", "view"]:
            return GhResult(True, json.dumps(self._view(self.issues[int(args[2])])), "")
        if head == ["issue", "list"]:
            wanted = args[args.index("--label") + 1]
            rows = [self._view(i) for i in self.issues.values() if wanted in i["labels"]]
            return GhResult(True, json.dumps(rows), "")
        number = int(args[2])
        issue = self.issues[number]
        if head == ["issue", "comment"]:
            issue["comments"].append(args[args.index("--body") + 1])
        elif head == ["issue", "edit"]:
            for i, a in enumerate(args):
                if a == "--add-label":
                    issue["labels"].add(args[i + 1])
                if a == "--remove-label":
                    label = args[i + 1]
                    if label not in issue["labels"]:
                        return GhResult(False, "", f"'{label}' not found")
                    issue["labels"].remove(label)
        elif head == ["issue", "close"]:
            issue["state"] = "CLOSED"
        else:
            return GhResult(False, "", f"unexpected gh call: {args}")
        return GhResult(True, "", "")


@pytest.fixture()
def forge(monkeypatch: pytest.MonkeyPatch) -> FakeForge:
    fake = FakeForge()
    monkeypatch.setattr("leitwerk.github._run_gh", fake)
    return fake


def fake_triage(
    monkeypatch: pytest.MonkeyPatch, payload: dict[str, Any], prompts: list[str] | None = None
) -> None:
    """Replace the agent run: no CLI starts, the answer is canned."""

    def run_role(root: Path, role: str, prompt: str, **kwargs: Any) -> tuple[Any, ...]:
        assert role == "discoverer"
        assert kwargs["skill"] == "triage-proposal"
        if prompts is not None:
            prompts.append(prompt)
        return payload, [], UsageMetrics(input_tokens=12, output_tokens=4, cost_usd=0.01)

    monkeypatch.setattr("leitwerk.cli._run_role", run_role)


def answer(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "role": "discoverer",
        "status": "ok",
        "summary": "classified",
        "comment": "### REQ\nThe report format changes (REQ-0142).",
        "levels": ["req"],
        "touches": [{"level": "req", "add": [], "change": ["REQ-0142"]}],
        "hlr_drafts": [],
        "non_goals": [],
        "open_question": "",
    }
    return {**base, **overrides}


def fill_vision(root: Path) -> None:
    path = root / "discovery/vision.md"
    path.write_text(path.read_text(encoding="utf-8").replace("[OPEN]", "Settled."), "utf-8")


def add_existing_hlr(root: Path) -> None:
    (root / "specs/hlr.yaml").write_text(
        "hlr:\n"
        "  - id: HLR-0001\n"
        "    title: Compare baselines\n"
        "    statement: Users can compare two baselines.\n",
        encoding="utf-8",
    )


def invoke(root: Path, *args: str) -> Any:
    return runner.invoke(app, [*args, "--repo-root", str(root)])


# Scaffold


def test_init_creates_discovery_files(project: Path) -> None:
    vision = (project / "discovery/vision.md").read_text(encoding="utf-8")
    assert count_open_markers(vision) == 7
    for section in ("Problem", "User groups", "Goals", "Non-goals", "Success criteria"):
        assert f"## {section}" in vision
    events = yaml.safe_load((project / "discovery/events.yaml").read_text(encoding="utf-8"))
    assert events == {"version": 1, "events": []}
    assert validate_repo(project).ok


def test_upgrade_keeps_edited_discovery_files_and_restores_missing(project: Path) -> None:
    (project / "discovery/vision.md").write_text("# mine\n", encoding="utf-8")
    (project / "discovery/events.yaml").unlink()
    report = upgrade_project(project)
    assert (project / "discovery/vision.md").read_text(encoding="utf-8") == "# mine\n"
    assert "discovery/events.yaml" in report.created
    assert "discovery/vision.md" not in report.created


# Validate


def write_events(root: Path, text: str) -> None:
    (root / "discovery/events.yaml").write_text(text, encoding="utf-8")


VALID_MODEL = """\
version: 1
actors: [{id: ACT-Operator, name: Operator}]
commands: [{id: CMD-Freeze, name: Freeze baseline, actor: ACT-Operator}]
events:
  - {id: EVT-Frozen, name: Baseline frozen, command: CMD-Freeze}
  - {id: EVT-Nightly, name: Nightly scan done, origin: time}
policies: [{id: POL-Report, name: Report on freeze, when: EVT-Frozen, then: CMD-Freeze}]
read_models: [{id: RM-List, name: Baseline list, fed_by: [EVT-Frozen], used_by: [ACT-Operator]}]
hotspots: [{id: HS-1, question: "Who freezes?", status: open, refs: [CMD-Freeze]}]
flows: [{name: Release, events: [EVT-Frozen]}]
"""


def test_valid_model_passes_and_reports_info(project: Path) -> None:
    write_events(project, VALID_MODEL)
    report = validate_repo(project)
    assert report.ok, report.errors
    assert "discovery/vision.md: 7 [OPEN] marker(s) left" in report.info
    assert "discovery/events.yaml: 1 open hotspot(s)" in report.info


@pytest.mark.parametrize(
    ("edit", "message"),
    [
        (
            lambda t: t.replace(
                "origin: time}\n",
                "origin: time}\n  - {id: EVT-Frozen, name: Again, origin: time}\n",
            ),
            "duplicate ID EVT-Frozen",
        ),
        (
            lambda t: t.replace("then: CMD-Freeze", "then: CMD-Missing"),
            "POL-Report then 'CMD-Missing' does not resolve to any ID",
        ),
        (
            lambda t: t.replace(
                "command: CMD-Freeze}\n  - {id: EVT-Nightly", "}\n  - {id: EVT-Nightly"
            ),
            "EVT-Frozen has no trigger",
        ),
        (
            lambda t: t.replace("id: EVT-Nightly", "id: Nightly"),
            "events ID 'Nightly' must start with EVT-",
        ),
        (
            lambda t: t.replace("refs: [CMD-Freeze]", "refs: [CMD-Nope]"),
            "HS-1 refs 'CMD-Nope' does not resolve",
        ),
        (
            lambda t: t.replace("status: open", "status: resolved"),
            "resolved HS-1 needs a resolution",
        ),
        (
            lambda t: t.replace("actor: ACT-Operator}", "actor: EVT-Frozen}"),
            "CMD-Freeze actor 'EVT-Frozen' is not in actors",
        ),
    ],
)
def test_events_errors_are_precise(project: Path, edit: Any, message: str) -> None:
    write_events(project, edit(VALID_MODEL))
    errors = validate_repo(project).errors
    assert any(message in e for e in errors), errors


def test_forbidden_alias_in_event_name_fails(project: Path) -> None:
    glossary = project / "specs/glossary.yaml"
    glossary.write_text(
        yaml.safe_dump(
            {
                "terms": [
                    {
                        "term": "baseline",
                        "definition": "A frozen contract.",
                        "forbidden_aliases": ["snapshot"],
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    write_events(project, VALID_MODEL.replace("Baseline frozen", "Snapshot frozen"))
    errors = validate_repo(project).errors
    assert any(
        "EVT-Frozen name 'Snapshot frozen' uses forbidden alias 'snapshot' (use 'baseline')" in e
        for e in errors
    ), errors


def test_unknown_key_in_events_is_an_error(project: Path) -> None:
    write_events(project, "version: 1\nevents: []\nbogus: 1\n")
    assert any("Invalid discovery/events.yaml" in e for e in validate_repo(project).errors)


def test_vision_is_empty_until_a_section_is_settled(project: Path) -> None:
    assert vision_is_empty(project)
    fill_vision(project)
    assert not vision_is_empty(project)
    assert count_open_markers((project / "discovery/vision.md").read_text("utf-8")) == 0


# Change package


def package(**overrides: Any) -> ChangePackage:
    data: dict[str, Any] = {
        "proposal": 42,
        "levels": ["hlr", "req", "glossary"],
        "touches": {
            "hlr": Touch(add=1, change=["HLR-0007"]),
            "req": Touch(add=3, change=["REQ-0142"]),
            "glossary": Touch(add=["baseline diff"]),
        },
        "route": "shape",
        "overlaps": ["PROP-37"],
    }
    return ChangePackage(**{**data, **overrides})


def test_package_round_trips_through_a_comment() -> None:
    original = package(
        hlr_drafts=[{"id": None, "title": "Compare baselines", "statement": "Users: see: diffs."}],
        non_goals=["No merge UI"],
        open_question="",
    )
    comment = package_comment("Prose for the human.", original)
    assert "# leitwerk:change-package" in comment
    assert "hlr: {add: 1, change: [HLR-0007]}" in comment
    assert parse_package(comment) == original
    assert parse_package("no block here") is None


def test_latest_package_prefers_the_newest_comment() -> None:
    old, new = package(route="baseline"), package(route="shape")
    thread = IssueThread(
        42,
        "t",
        "",
        ("proposal",),
        "OPEN",
        (package_comment("a", old), "human words", package_comment("b", new)),
    )
    assert latest_package(thread) == new


def test_overlap_is_found_on_the_same_id_only() -> None:
    mine = package(proposal=42)
    same = package(proposal=37, touches={"req": Touch(change=["REQ-0142"])})
    other = package(proposal=38, touches={"req": Touch(change=["REQ-0999"])})
    assert find_overlaps(mine, {37: same, 38: other, 42: mine}) == ["PROP-37"]


@pytest.mark.parametrize(
    ("levels", "touches", "kwargs", "route"),
    [
        (["req"], {}, {"model_empty": True}, "discover"),
        (["req"], {}, {"open_question": "Who decides?"}, "park"),
        (["vision"], {}, {}, "shape"),
        (["hlr"], {}, {}, "shape"),
        (["adr"], {}, {}, "shape"),
        (["req"], {"req": Touch(add=4)}, {}, "shape"),
        (["req"], {"req": Touch(add=3)}, {}, "baseline"),
        (["spec"], {}, {}, "baseline"),
        (["glossary", "events"], {}, {}, "baseline"),
        (["ticket"], {}, {}, "ticket"),
    ],
)
def test_route_table(levels: list[str], touches: dict[str, Touch], kwargs: Any, route: str) -> None:
    args = {"model_empty": False, "open_question": "", **kwargs}
    assert choose_route(levels, touches, **args) == route


def test_slugify() -> None:
    assert (
        slugify("Compare two baselines, show what changed!")
        == "compare-two-baselines-show-what-changed"
    )
    assert slugify("???") == "change"


# CLI


def test_new_creates_labelled_issue_and_posts_a_package(
    project: Path, forge: FakeForge, monkeypatch: pytest.MonkeyPatch
) -> None:
    fill_vision(project)
    prompts: list[str] = []
    fake_triage(monkeypatch, answer(), prompts)
    result = invoke(project, "proposal", "new", "Change the report format")
    assert result.exit_code == 0, result.output
    issue = forge.issues[1]
    assert issue["labels"] == {"proposal"}
    assert issue["title"] == "Change the report format"
    assert "Change the report format" in prompts[0]
    package = parse_package(issue["comments"][0])
    assert package is not None
    assert (package.route, package.levels) == ("baseline", ["req"])
    assert "route baseline" in result.output


@pytest.mark.parametrize("existing_hlr", [False, True])
def test_new_on_an_empty_model_routes_to_discover(
    project: Path, forge: FakeForge, monkeypatch: pytest.MonkeyPatch, existing_hlr: bool
) -> None:
    if existing_hlr:
        add_existing_hlr(project)
    fake_triage(monkeypatch, answer(levels=["vision"], touches=[]))
    result = invoke(project, "proposal", "new", "Offline tool that traces requirements")
    assert result.exit_code == 0, result.output
    package = parse_package(forge.issues[1]["comments"][0])
    assert package is not None and package.route == "discover"
    flags = "--catch-up --proposal 1" if existing_hlr else "--proposal 1"
    assert f"Next: run `leitwerk discover {flags}`" in result.output


def test_new_from_copies_the_issue_and_retro_is_labelled(project: Path, forge: FakeForge) -> None:
    forge.add(7, "[CLARIFY] Which format?", ["type:clarification"], body="Two REQs clash.")
    result = invoke(project, "proposal", "new", "--from", "7", "--retro", "--no-triage")
    assert result.exit_code == 0, result.output
    issue = forge.issues[8]
    assert issue["title"] == "Which format?"
    assert issue["labels"] == {"proposal", "retro"}
    assert "Two REQs clash." in issue["body"] and "Raised from #7." in issue["body"]
    assert invoke(project, "proposal", "new", "--no-triage").exit_code == 1


def test_triage_detects_overlap_and_unparks(
    project: Path, forge: FakeForge, monkeypatch: pytest.MonkeyPatch
) -> None:
    fill_vision(project)
    forge.add(3, "Other change", ["proposal"])
    forge.issues[3]["comments"].append(
        package_comment("x", package(proposal=3, touches={"req": Touch(change=["REQ-0142"])}))
    )
    forge.add(4, "This one", ["proposal", "parked"])
    fake_triage(monkeypatch, answer())
    result = invoke(project, "proposal", "triage", "4")
    assert result.exit_code == 0, result.output
    latest = parse_package(forge.issues[4]["comments"][0])
    assert latest is not None and latest.overlaps == ["PROP-3"]
    assert "parked" not in forge.issues[4]["labels"]


def test_triage_with_an_open_question_parks(
    project: Path, forge: FakeForge, monkeypatch: pytest.MonkeyPatch
) -> None:
    fill_vision(project)
    forge.add(2, "Vague", ["proposal"])
    fake_triage(monkeypatch, answer(open_question="Which platforms?"))
    assert invoke(project, "proposal", "triage", "2").exit_code == 0
    assert "parked" in forge.issues[2]["labels"]
    posted = parse_package(forge.issues[2]["comments"][0])
    assert posted is not None and posted.open_question == "Which platforms?"
    assert posted.route == "park"


def test_triage_rejects_a_plain_issue(project: Path, forge: FakeForge) -> None:
    forge.add(5, "Ticket", ["type:slice"])
    result = invoke(project, "proposal", "triage", "5")
    assert result.exit_code == 1 and "no `proposal` label" in result.output


def test_triage_refuses_a_rejected_proposal(project: Path, forge: FakeForge) -> None:
    forge.add(5, "Idea", ["proposal", "rejected"])
    result = invoke(project, "proposal", "triage", "5")
    assert result.exit_code == 1 and "is rejected" in result.output


def test_triage_dry_run_starts_nothing(project: Path, forge: FakeForge) -> None:
    forge.add(5, "Idea", ["proposal"])
    result = invoke(project, "proposal", "triage", "5", "--dry-run")
    assert result.exit_code == 0, result.output
    assert "DRY-RUN:" in result.output
    assert forge.issues[5]["comments"] == []
    assert load_ticket_metrics(project) == []


def test_triage_records_usage_in_main_checkout(
    project: Path, forge: FakeForge, monkeypatch: pytest.MonkeyPatch
) -> None:
    checkout = project.parent / "arbitrary-checkout"
    git(project, "worktree", "add", "--detach", str(checkout))
    fill_vision(checkout)
    forge.add(5, "Idea", ["proposal"])
    fake_triage(monkeypatch, answer())
    result = invoke(checkout, "proposal", "triage", "5")
    assert result.exit_code == 0, result.output
    assert load_ticket_metrics(checkout) == []
    (record,) = load_ticket_metrics(project)
    assert (record.issue_number, record.issue_title, record.outcome) == (
        "5",
        "discoverer/triage-proposal",
        "ok",
    )
    (step,) = record.steps
    assert (step.input_tokens, step.output_tokens, step.cost_usd) == (12, 4, 0.01)


def test_accept_writes_hlr_drafts_verbatim_on_a_branch(project: Path, forge: FakeForge) -> None:
    statement = "A user can compare two baselines: the diff shows what changed."
    pkg = package(
        proposal=1,
        route="shape",
        hlr_drafts=[{"id": None, "title": "Compare baselines", "statement": statement}],
        non_goals=["No merge UI"],
    )
    forge.add(1, "Compare two baselines", ["proposal"])
    forge.issues[1]["comments"].append(package_comment("Drafts.", pkg))
    result = invoke(project, "proposal", "accept", "1")
    assert result.exit_code == 0, result.output
    assert forge.issues[1]["labels"] == {"proposal", "accepted", "baseline-next"}
    branch = "proposal/1-compare-two-baselines"
    hlr = yaml.safe_load(git(project, "show", f"{branch}:specs/hlr.yaml"))
    assert hlr["hlr"] == [
        {
            "id": "HLR-0001",
            "title": "Compare baselines",
            "statement": statement,
            "source": ["PROP-1"],
        }
    ]
    assert hlr["non_goals"] == ["No merge UI"]
    message = git(project, "log", "-1", "--format=%B", branch)
    assert "Proposal: #1" in message and "Signed-off-by: Test User" in message
    assert git(project, "log", "-1", "--format=%an", branch).strip() == "Test User"
    assert "HLR-0001" not in (project / "specs/hlr.yaml").read_text(encoding="utf-8")
    assert git(project, "branch", "--show-current").strip() == "main"
    assert git(project, "worktree", "list").count("\n") == 1


def test_accept_rewrites_an_hlr_the_package_declares_as_changed(
    project: Path, forge: FakeForge
) -> None:
    first = "Compare two baselines."
    forge.add(1, "Compare two baselines", ["proposal"])
    forge.issues[1]["comments"].append(
        package_comment(
            "x",
            package(
                proposal=1,
                route="shape",
                hlr_drafts=[{"id": None, "title": "Compare baselines", "statement": first}],
            ),
        )
    )
    assert invoke(project, "proposal", "accept", "1").exit_code == 0
    git(project, "merge", "-q", "--ff-only", "proposal/1-compare-two-baselines")
    second = "Compare two baselines and show the origin system."
    changed = {"hlr": {"add": [], "change": ["HLR-0001"]}}
    forge.add(2, "Show origin", ["proposal"])
    forge.issues[2]["comments"].append(
        package_comment(
            "y",
            package(
                proposal=2,
                route="shape",
                touches=changed,
                hlr_drafts=[{"id": "HLR-0001", "title": "Compare baselines", "statement": second}],
            ),
        )
    )
    result = invoke(project, "proposal", "accept", "2")
    assert result.exit_code == 0, result.output
    hlr = yaml.safe_load(git(project, "show", "proposal/2-show-origin:specs/hlr.yaml"))
    assert hlr["hlr"] == [
        {
            "id": "HLR-0001",
            "title": "Compare baselines",
            "statement": second,
            "source": ["PROP-1", "PROP-2"],
        }
    ]


def test_accept_without_contract_change_adds_only_accepted(project: Path, forge: FakeForge) -> None:
    forge.add(2, "Cache sources", ["proposal"])
    forge.issues[2]["comments"].append(
        package_comment(
            "x",
            package(
                proposal=2,
                levels=["ticket"],
                touches={},
                route="ticket",
                overlaps=[],
                non_goals=["Do not change the cache format."],
            ),
        )
    )
    assert invoke(project, "proposal", "accept", "2").exit_code == 0
    assert forge.issues[2]["labels"] == {"proposal", "accepted"}
    assert not git(project, "branch", "--list", "proposal/2-*")


@pytest.mark.parametrize("level", ["vision", "hlr"])
def test_accept_writes_explicit_contract_non_goals_without_hlr_drafts(
    project: Path, forge: FakeForge, level: str
) -> None:
    forge.add(2, "Update scope", ["proposal"])
    forge.issues[2]["comments"].append(
        package_comment(
            "Scope change.",
            package(
                proposal=2,
                levels=[level],
                touches={},
                route="shape",
                non_goals=["No merge UI"],
            ),
        )
    )
    result = invoke(project, "proposal", "accept", "2")
    assert forge.issues[2]["labels"] == {"proposal", "accepted", "baseline-next"}
    assert result.exit_code == 0, result.output
    hlr = yaml.safe_load(git(project, "show", "proposal/2-update-scope:specs/hlr.yaml"))
    assert hlr["non_goals"] == ["No merge UI"]


def test_accept_refuses_parked_and_package_less_proposals(project: Path, forge: FakeForge) -> None:
    forge.add(1, "No package", ["proposal"])
    forge.add(2, "Parked", ["proposal", "parked"])
    forge.issues[2]["comments"].append(package_comment("x", package(proposal=2)))
    assert "run triage first" in invoke(project, "proposal", "accept", "1").output
    assert "is parked" in invoke(project, "proposal", "accept", "2").output
    assert forge.issues[1]["labels"] == {"proposal"}


@pytest.mark.parametrize(("command", "option"), [("park", "--question"), ("reject", "--reason")])
def test_park_and_reject_require_a_reason(
    project: Path, forge: FakeForge, command: str, option: str
) -> None:
    forge.add(1, "Idea", ["proposal"])
    assert invoke(project, "proposal", command, "1").exit_code == 2
    assert invoke(project, "proposal", command, "1", option, "  ").exit_code == 2
    assert forge.issues[1]["comments"] == []
    assert invoke(project, "proposal", command, "1", option, "Because.").exit_code == 0
    assert "Because." in forge.issues[1]["comments"][0]


@pytest.mark.parametrize("old_labels", [[], ["parked"], ["accepted", "baseline-next"]])
def test_reject_closes_and_park_labels(
    project: Path, forge: FakeForge, old_labels: list[str]
) -> None:
    forge.add(1, "A", ["proposal", *old_labels])
    forge.add(2, "B", ["proposal"])
    result = invoke(project, "proposal", "reject", "1", "--reason", "Out of scope")
    assert result.exit_code == 0, result.output
    invoke(project, "proposal", "park", "2", "--question", "Who pays?")
    assert forge.issues[1]["labels"] == {"proposal", "rejected"}
    assert forge.issues[1]["state"] == "CLOSED"
    assert forge.issues[2]["labels"] == {"proposal", "parked"}


def test_reject_reports_label_edit_errors(
    project: Path, forge: FakeForge, monkeypatch: pytest.MonkeyPatch
) -> None:
    def reject_edit(args: list[str], cwd: Path, *, input_text: str | None = None) -> GhResult:
        if args[:2] == ["issue", "edit"]:
            return GhResult(False, "", "HTTP 403: permission denied")
        return forge(args, cwd, input_text=input_text)

    forge.add(1, "A", ["proposal", "parked"])
    monkeypatch.setattr("leitwerk.github._run_gh", reject_edit)
    result = invoke(project, "proposal", "reject", "1", "--reason", "Out of scope")
    assert result.exit_code == 1
    assert "cannot edit labels of issue #1: HTTP 403: permission denied" in result.output
    assert forge.issues[1]["state"] == "OPEN"


def test_list_orders_by_state_with_route(project: Path, forge: FakeForge) -> None:
    forge.add(1, "Rejected one", ["proposal", "rejected"])
    forge.add(2, "Open one", ["proposal"])
    forge.issues[2]["comments"].append(package_comment("x", package(proposal=2)))
    forge.add(3, "Parked one", ["proposal", "parked"])
    forge.add(4, "Not a proposal", ["type:slice"])
    lines = invoke(project, "proposal", "list").output.splitlines()
    assert [line.split()[1] for line in lines] == ["open", "parked", "rejected"]
    assert "shape" in lines[0] and "Open one" in lines[0]
    assert "Parked one" in invoke(project, "proposal", "list", "--state", "parked").output
    assert invoke(project, "proposal", "list", "--state", "nope").exit_code == 2


def test_package_command_recomputes_route_and_overlaps(
    project: Path, forge: FakeForge, tmp_path: Path
) -> None:
    forge.add(1, "First", ["proposal"])
    forge.add(2, "Second", ["proposal"])
    forge.issues[2]["comments"].append(
        package_comment("x", package(proposal=2, touches={"hlr": Touch(change=["HLR-0007"])}))
    )
    source = tmp_path / "package.yaml"
    source.write_text(
        yaml.safe_dump(
            {
                "proposal": 1,
                "levels": ["hlr"],
                "touches": {"hlr": {"add": 1, "change": ["HLR-0007"]}},
                "route": "ticket",
                "hlr_drafts": [{"title": "A goal", "statement": "Users can reach the goal."}],
            }
        ),
        encoding="utf-8",
    )
    result = invoke(project, "proposal", "package", "1", "--file", str(source))
    assert result.exit_code == 0, result.output
    posted = parse_package(forge.issues[1]["comments"][0])
    assert posted is not None
    assert (posted.route, posted.overlaps) == ("shape", ["PROP-2"])
    wrong = invoke(project, "proposal", "package", "2", "--file", str(source))
    assert wrong.exit_code == 1 and "for proposal #1" in wrong.output


# Discover and roles


@pytest.mark.parametrize(
    ("spec", "binary"),
    [
        ("google:gemini-4-neon@xhigh/agy", "agy"),
        ("anthropic:claude-opus-5-5@high/claude", "claude"),
        ("openai:gpt-6.2-astra@high/codex", "codex"),
    ],
)
def test_discover_dry_run_builds_the_session_command(project: Path, spec: str, binary: str) -> None:
    roles = project / ".leitwerk/config/roles.toml"
    text = roles.read_text(encoding="utf-8")
    start = text.index("[roles.discoverer]")
    roles.write_text(
        text[:start]
        + f'[roles.discoverer]\nspec = "{spec}"\ntimeout_seconds = 600\n'
        + text[text.index("\n[roles.discovery-auditor]") :],
        encoding="utf-8",
    )
    result = invoke(project, "discover", "--proposal", "3", "--catch-up", "--dry-run")
    assert result.exit_code == 0, result.output
    assert result.output.startswith(f"DRY-RUN: {binary} ")
    for word in (
        "grilling",
        "event-storming",
        "gh issue view 3 --json",
        "Catch-up mode",
        "discovery/vision.md",
        "discovery/events.yaml",
        "Only ask about gaps",
        "confirm",
        "Leave specs/hlr.yaml and specs/glossary.yaml unchanged",
        "leitwerk proposal triage 3",
    ):
        assert word in result.output
    assert "Baseline 1" not in result.output
    assert "4 to 8" not in result.output
    assert "leitwerk proposal package" not in result.output


def test_discover_greenfield_dry_run_keeps_the_scope_cut(project: Path) -> None:
    result = invoke(project, "discover", "--proposal", "3", "--dry-run")
    assert result.exit_code == 0, result.output
    assert "gh issue view 3 --json" in result.output
    assert "Baseline 1 scope cut" in result.output
    assert "draft 4 to 8 HLRs" in result.output
    assert "leitwerk proposal package 3" in result.output
    assert load_ticket_metrics(project) == []


@pytest.mark.parametrize("exit_code", [0, 7])
def test_discover_records_interactive_outcome(
    project: Path, monkeypatch: pytest.MonkeyPatch, exit_code: int
) -> None:
    def run_session(cmd: list[str], cwd: Path) -> int:
        assert cmd[0] == "agy"
        assert cwd == project
        return exit_code

    monkeypatch.setattr("leitwerk.proposalcli.run_session", run_session)
    result = invoke(project, "discover", "--catch-up", "--proposal", "3")
    assert result.exit_code == exit_code, result.output
    (record,) = load_ticket_metrics(project)
    (step,) = record.steps
    assert (record.issue_number, record.issue_title, step.role, step.adapter) == (
        "3",
        "discoverer/discover",
        "discoverer",
        "agy",
    )
    assert record.outcome == step.status == ("error" if exit_code else "ok")
    assert step.elapsed_seconds >= 0
    assert not step.usage_available and step.cache_hit_rate is None


def test_discover_can_catch_up_without_a_proposal(project: Path) -> None:
    result = invoke(project, "discover", "--catch-up", "--dry-run")
    assert result.exit_code == 0, result.output
    assert "Catch-up mode" in result.output
    assert "leitwerk proposal new" not in result.output
    assert "leitwerk proposal triage" not in result.output


def test_discover_without_the_role_points_to_upgrade(project: Path) -> None:
    roles = project / ".leitwerk/config/roles.toml"
    text = roles.read_text(encoding="utf-8")
    roles.write_text(text[: text.index("[roles.discoverer]")], encoding="utf-8")
    result = invoke(project, "discover", "--dry-run")
    assert result.exit_code == 1 and "leitwerk upgrade" in result.output


def test_ensure_discovery_roles_migrates_an_old_roles_file(project: Path) -> None:
    roles = project / ".leitwerk/config/roles.toml"
    text = roles.read_text(encoding="utf-8")
    old = text[: text.index("[roles.discoverer]")].replace(
        '  ["discoverer", "discovery-auditor"],\n', ""
    )
    roles.write_text(old, encoding="utf-8")
    assert ensure_discovery_roles(project) is True
    assert ensure_discovery_roles(project) is False
    assert ensure_researcher_role(project) is True
    assert ensure_researcher_role(project) is False
    config = load_project_roles_config(project)
    assert ("discoverer", "discovery-auditor") in config.distinct_pairs
    assert {"discoverer", "discovery-auditor"} <= set(config.roles)
    assert validate_repo(project).ok


def test_discoverer_and_auditor_must_differ(project: Path) -> None:
    config = load_project_roles_config(project)
    assert config.independence_errors() == []
    same = RolesConfig(
        distinct_pairs=[("discoverer", "discovery-auditor")],
        roles={
            "discoverer": config.roles["discoverer"],
            "discovery-auditor": config.roles["discoverer"],
        },
    )
    assert any("discoverer" in e for e in same.independence_errors())


def test_profile_without_researcher_keeps_the_project_model(project: Path) -> None:
    profiles = project / ".leitwerk/config/model-profiles.toml"
    profiles.write_text(
        "\n".join(
            line
            for line in profiles.read_text("utf-8").splitlines()
            if not line.startswith("researcher")
        ),
        encoding="utf-8",
    )
    from leitwerk.modelprofile import load_profiles

    project_roles = load_project_roles_config(project)
    for name in load_profiles(project / ".leitwerk")["profiles"]:
        effective = effective_roles_config(
            project_roles, load_profiles(project / ".leitwerk"), name
        )
        assert effective.roles["researcher"] == project_roles.roles["researcher"], name
    assert validate_repo(project).ok


def test_profiles_predating_the_discovery_roles_stay_valid(project: Path) -> None:
    older = ("researcher", "discoverer", "discovery-auditor")
    profiles = project / ".leitwerk/config/model-profiles.toml"
    profiles.write_text(
        "\n".join(
            line for line in profiles.read_text("utf-8").splitlines() if not line.startswith(older)
        ),
        encoding="utf-8",
    )
    project_roles = load_project_roles_config(project)
    data = load_profiles(project / ".leitwerk")
    assert data["profiles"]
    for name in data["profiles"]:
        effective = effective_roles_config(project_roles, data, name)
        for role in older:
            assert effective.roles[role] == project_roles.roles[role], (name, role)
    assert validate_repo(project).ok


def test_fallback_that_breaks_independence_still_errors(project: Path) -> None:
    profiles = project / ".leitwerk/config/model-profiles.toml"
    profiles.write_text(
        "\n".join(
            line
            for line in profiles.read_text("utf-8").splitlines()
            if not line.startswith(("discoverer", "discovery-auditor"))
        ),
        encoding="utf-8",
    )
    roles = project / ".leitwerk/config/roles.toml"
    text = roles.read_text("utf-8")
    discoverer = re.search(r'\[roles\.discoverer\]\s*spec = "([^"]+)"', text)
    assert discoverer
    text = re.sub(
        r'(\[roles\.discovery-auditor\]\s*spec = )"[^"]+"', rf'\1"{discoverer.group(1)}"', text
    )
    roles.write_text(text, encoding="utf-8")
    result = validate_repo(project)
    assert not result.ok
    assert any("independence" in e for e in result.errors)


def test_every_profile_keeps_discoverer_and_auditor_apart(project: Path) -> None:
    from leitwerk.modelprofile import load_profiles

    profiles = load_profiles(project / ".leitwerk")["profiles"]
    assert profiles
    for name, body in profiles.items():
        assert body["discoverer"] != body["discovery-auditor"], name


def test_accept_keeps_the_origins_of_a_draft_and_adds_the_proposal(
    project: Path, forge: FakeForge
) -> None:
    pkg = ChangePackage(
        proposal=2,
        levels=["hlr"],
        route="shape",
        hlr_drafts=[
            {  # type: ignore[list-item]
                "title": "Compare baselines",
                "statement": "A user can compare two baselines.",
                "source": ["VIS-G1", "PROP-2"],
            }
        ],
    )
    forge.add(2, "Compare", ["proposal"])
    forge.issues[2]["comments"].append(package_comment("Drafts.", pkg))
    assert invoke(project, "proposal", "accept", "2").exit_code == 0
    hlr = yaml.safe_load(git(project, "show", "proposal/2-compare:specs/hlr.yaml"))
    assert hlr["hlr"][0]["source"] == ["VIS-G1", "PROP-2"]


@pytest.mark.parametrize(
    ("failure", "exit_code", "step_status"),
    [("stopped", 1, "error"), ("preflight", 1, None), ("auth", 4, "auth"), ("quota", 3, "paused")],
)
def test_triage_accounts_for_started_failures(
    project: Path,
    forge: FakeForge,
    monkeypatch: pytest.MonkeyPatch,
    failure: str,
    exit_code: int,
    step_status: str | None,
) -> None:
    from leitwerk.adapters import AuthExpiredError, QuotaExceededError, UsageMetrics
    from leitwerk.fasttrack import AgentStoppedError

    forge.add(5, "Idea", ["proposal"])

    def fail(_root: Path, *_args: str, **_kwargs: object) -> None:
        raise {
            "stopped": AgentStoppedError("bad output", usage=UsageMetrics(input_tokens=42)),
            "preflight": RuntimeError("runtime not installed"),
            "auth": AuthExpiredError("please log in"),
            "quota": QuotaExceededError("usage limit reached", "claude"),
        }[failure]

    monkeypatch.setattr("leitwerk.cli._run_role", fail)
    result = invoke(project, "proposal", "triage", "5")
    assert result.exit_code == exit_code, result.output
    records = load_ticket_metrics(project)
    if step_status is None:
        assert records == []
    else:
        (record,) = records
        (step,) = record.steps
        assert (record.issue_title, step.role, step.status) == (
            "discoverer/triage-proposal",
            "discoverer",
            step_status,
        )
        assert step.usage_available == (failure == "stopped")
        assert step.input_tokens == (42 if failure == "stopped" else 0)


def test_accept_changes_only_the_lines_of_new_and_changed_hlrs(tmp_path: Path) -> None:
    from leitwerk.proposal import ChangePackage, _hlr_text

    path = tmp_path / "hlr.yaml"
    before = (
        "# Maintained by humans.\n\n"
        "hlr:\n"
        "  - id: HLR-0001\n"
        "    title: Keep\n"
        "    statement: >-\n"
        "      A wrapped statement\n"
        "      that stays as it is.\n"
        "\n"
        "  - id: HLR-0002\n"
        "    title: Change\n"
        "    statement: Old words.\n"
        "\n"
        "non_goals:\n"
        "  - No server, a long line that nobody wraps, whatever width the dumper would use.\n"
    )
    path.write_text(before, encoding="utf-8")
    pkg = ChangePackage.model_validate(
        package(
            proposal=7,
            route="shape",
            touches={"hlr": {"add": ["New"], "change": ["HLR-0002"]}},
            hlr_drafts=[
                {"id": "HLR-0002", "title": "Change", "statement": "New words."},
                {"id": None, "title": "New", "statement": "A user can: " + "act, " * 40 + "end."},
            ],
            non_goals=["No sync"],
        )
    )
    after = _hlr_text(path, pkg)
    removed = [line for line in before.splitlines() if line not in after.splitlines()]
    assert removed == ["    statement: Old words."]
    data = yaml.safe_load(after)
    assert [h["id"] for h in data["hlr"]] == ["HLR-0001", "HLR-0002", "HLR-0003"]
    assert data["hlr"][1]["statement"] == "New words."
    assert data["hlr"][2]["source"] == ["PROP-7"]
    assert data["non_goals"][-1] == "No sync"
