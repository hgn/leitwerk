"""Step 3 of the discovery design: links into the contract, lock origin, entry checks, the
proposal guard, and the discovery numbers of status and the dashboard."""

from __future__ import annotations

import json
import os
import subprocess
from datetime import date
from pathlib import Path

import pytest
import yaml
from testleitwerk import demo_project  # noqa: F401
from typer.testing import CliRunner

from leitwerk.cli import app
from leitwerk.config import load_budgets_config
from leitwerk.dashboard import render_dashboard_html
from leitwerk.discovery import hotspots_touching, load_event_model, vision_goal_ids
from leitwerk.discoverystats import DiscoveryStats, affected_parked, format_lines, with_proposals
from leitwerk.gates import run_entry_gate
from leitwerk.github import GhResult, IssueThread
from leitwerk.models import HlrFile, RequirementsFile
from leitwerk.proposal import ChangePackage, Touch, package_comment
from leitwerk.proposalgate import is_contract_path, referenced_proposals
from leitwerk.status import collect_project_snapshot, format_status_text
from leitwerk.validate import validate_repo

runner = CliRunner()

HLR = """hlr:
  - id: HLR-0001
    title: Compare baselines
    statement: A user can compare two baselines.
{extra}"""
REQ = """requirements:
  - id: REQ-0001
    parent_id: HLR-0001
    title: Show the diff
    statement: The tool shows the diff of two baselines.
    verification: unit
    criterion: The diff lists every changed file.
{extra}"""
VISION = """# Vision

## Problem

Teams cannot see what changed.

## Goals

- VIS-G1: Compare baselines
- VIS-G2: Trace requirements

## Non-goals

None.
"""
EVENTS = """commands:
  - {id: CMD-CompareBaselines, name: Compare baselines}
events:
  - {id: EVT-BaselinesCompared, name: Baselines compared, command: CMD-CompareBaselines}
"""
SPOT = """hotspots:
  - {id: HS-1, question: "What happens to HLR-0001 with two frozen baselines?", refs: []}
"""


def git(root: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(root), *args], check=True, capture_output=True, text=True
    )
    return done.stdout


def write_contract(root: Path, *, hlr_extra: str = "", req_extra: str = "") -> None:
    (root / "specs/hlr.yaml").write_text(HLR.format(extra=hlr_extra), encoding="utf-8")
    (root / "specs/requirements.yaml").write_text(REQ.format(extra=req_extra), encoding="utf-8")
    (root / "specs/spec.md").write_text(
        "# Spec\n\nREQ-0001 is a unit test seam.\n\n## Open Questions\n\nNone.\n",
        encoding="utf-8",
    )


def write_discovery(root: Path, *, vision: str = VISION, events: str = EVENTS) -> None:
    (root / "discovery/vision.md").write_text(vision, encoding="utf-8")
    (root / "discovery/events.yaml").write_text(events, encoding="utf-8")


@pytest.fixture()
def project(demo_project: Path) -> Path:  # noqa: F811
    write_discovery(demo_project)
    write_contract(demo_project, hlr_extra="    source: [VIS-G1, PROP-3]\n")
    return demo_project


def set_phase(root: Path, phase: str) -> None:
    """The phase of this checkout. The environment wins over local.toml; the conftest
    fixture undoes the change after the test."""
    os.environ["LEITWERK_PHASE"] = phase


# links into the contract


def test_links_resolve(project: Path) -> None:
    write_contract(
        project,
        hlr_extra="    source: [VIS-G2, PROP-12, INIT-compare]\n",
        req_extra="    domain_ref: [CMD-CompareBaselines, EVT-BaselinesCompared]\n",
    )
    (project / "discovery/initiatives").mkdir(exist_ok=True)
    (project / "discovery/initiatives/compare.md").write_text("x\n", encoding="utf-8")
    report = validate_repo(project)
    assert not any("source" in e or "domain_ref" in e for e in report.errors)


@pytest.mark.parametrize(
    ("hlr_extra", "req_extra", "message"),
    [
        ("    source: [VIS-G9]\n", "", "HLR-0001: source 'VIS-G9' has no anchor"),
        ("    source: [INIT-missing]\n", "", "HLR-0001: source 'INIT-missing' has no brief"),
        ("    source: [PROP-x]\n", "", "HLR-0001: source 'PROP-x' must be VIS-G<n>"),
        ("    source: [random]\n", "", "HLR-0001: source 'random' must be VIS-G<n>"),
        ("", "    domain_ref: [CMD-Gone]\n", "REQ-0001: domain_ref 'CMD-Gone' is not in"),
        ("", "    domain_ref: [HS-1]\n", "REQ-0001: domain_ref 'HS-1' must be CMD-<name>"),
    ],
)
def test_dangling_link_fails_precisely(
    project: Path, hlr_extra: str, req_extra: str, message: str
) -> None:
    write_contract(project, hlr_extra=hlr_extra, req_extra=req_extra)
    errors = validate_repo(project).errors
    assert any(message in e for e in errors), errors


def test_absent_links_pass(project: Path) -> None:
    write_contract(project)
    assert validate_repo(project).ok


def test_goal_anchors_come_from_the_goals_section_only(tmp_path: Path) -> None:
    (tmp_path / "discovery").mkdir()
    (tmp_path / "discovery/vision.md").write_text(
        "# V\n\n## Problem\n\nVIS-G7 is not a goal.\n\n## Goals\n\n- VIS-G1: a\n", encoding="utf-8"
    )
    assert vision_goal_ids(tmp_path) == {"VIS-G1"}


# lock origin and the entry gate


def commit_all(root: Path, message: str = "x") -> None:
    git(root, "add", "-A")
    git(root, "-c", "user.name=T", "-c", "user.email=t@e", "commit", "-q", "-m", message)


def test_entry_gate_writes_discovery_tree(project: Path) -> None:
    commit_all(project)
    (project / "discovery/vision.md").write_text(VISION + "\nMore.\n", encoding="utf-8")
    res = run_entry_gate(project, "baseline-1")
    assert res.ok, res.messages
    lock = json.loads((project / "specs/baseline.lock.json").read_text(encoding="utf-8"))
    tree = lock["discovery_tree"]
    assert len(tree) == 40
    # The working copy was edited after the commit, so the hash differs from HEAD's tree.
    assert tree != git(project, "rev-parse", "HEAD:discovery").strip()
    assert git(project, "status", "--porcelain", "discovery").strip().startswith("M")
    commit_all(project)
    run_entry_gate(project, "baseline-1")
    lock = json.loads((project / "specs/baseline.lock.json").read_text(encoding="utf-8"))
    assert lock["discovery_tree"] == git(project, "rev-parse", "HEAD:discovery").strip()


def test_discovery_tree_fits_sha256_repositories(tmp_path: Path) -> None:
    root = tmp_path / "r"
    root.mkdir()
    git(root, "init", "-q", "--object-format=sha256")
    (root / "discovery").mkdir()
    (root / "discovery/vision.md").write_text("# V\n", encoding="utf-8")
    from leitwerk.discoverygate import discovery_tree

    tree = discovery_tree(root)
    assert tree is not None and len(tree) == 64


def test_no_lock_tree_without_a_git_repository(tmp_path: Path) -> None:
    (tmp_path / "discovery").mkdir()
    (tmp_path / "discovery/vision.md").write_text("# V\n", encoding="utf-8")
    from leitwerk.discoverygate import discovery_tree

    assert discovery_tree(tmp_path) is None


def dirty_discovery(root: Path) -> None:
    """One open marker, one hotspot touching HLR-0001, a new HLR without source."""
    write_discovery(root, vision=VISION.replace("None.", "[OPEN]"), events=EVENTS + SPOT)
    write_contract(root)


def test_develop_reports_discovery_findings_as_warnings(project: Path) -> None:
    dirty_discovery(project)
    res = run_entry_gate(project, "baseline-1")
    assert res.ok
    joined = "\n".join(res.warnings)
    assert "1 [OPEN] marker" in joined
    assert "HLR-0001 is touched by open hotspot(s) HS-1" in joined
    assert "HLR-0001 is new in this baseline and has no `source`" in joined


def test_concept_reports_discovery_findings_as_warnings(project: Path) -> None:
    dirty_discovery(project)
    set_phase(project, "concept")
    res = run_entry_gate(project, "baseline-1")
    assert res.ok and len(res.warnings) == 3


def test_maintain_turns_the_same_findings_into_errors(project: Path) -> None:
    dirty_discovery(project)
    set_phase(project, "maintain")
    res = run_entry_gate(project, "baseline-1")
    assert not res.ok
    assert len(res.messages) == 3
    assert not (project / "specs/baseline.lock.json").exists()


def test_clean_discovery_has_no_findings(project: Path) -> None:
    res = run_entry_gate(project, "baseline-1")
    assert res.ok and res.warnings == []


def test_old_hlrs_need_no_source_in_maintain(project: Path) -> None:
    write_contract(project)
    run_entry_gate(project, "baseline-1")  # develop freeze with warnings
    commit_all(project, "freeze")
    set_phase(project, "maintain")
    write_discovery(project)
    # HLR-0001 is part of the committed baseline, so it is not new.
    assert run_entry_gate(project, "baseline-2").ok


@pytest.mark.parametrize("phase", ["concept", "develop", "maintain"])
def test_invalid_events_always_fail(project: Path, phase: str) -> None:
    set_phase(project, phase)
    (project / "discovery/events.yaml").write_text(
        "events:\n  - {id: EVT-A, name: A}\n", encoding="utf-8"
    )
    res = run_entry_gate(project, "baseline-1")
    assert not res.ok and any("has no trigger" in m for m in res.messages)


def test_hotspot_touches_hlr_through_domain_ref(project: Path) -> None:
    write_contract(project, req_extra="    domain_ref: [CMD-CompareBaselines]\n")
    events = EVENTS + SPOT.replace("refs: []", "refs: [CMD-CompareBaselines]").replace(
        "HLR-0001", "it"
    )
    write_discovery(project, events=events)
    model = load_event_model(project)
    assert model is not None
    hlrs = HlrFile.model_validate(yaml.safe_load((project / "specs/hlr.yaml").read_text("utf-8")))
    reqs = RequirementsFile.model_validate(
        yaml.safe_load((project / "specs/requirements.yaml").read_text("utf-8"))
    )
    assert hotspots_touching(model, hlrs, reqs) == {"HLR-0001": ["HS-1"]}


# the proposal guard


class Forge:
    """`gh` for the guard: PR bodies, issues with labels, label events, write permissions."""

    def __init__(self) -> None:
        self.body = ""
        self.issues: dict[int, list[str]] = {}
        self.events: dict[int, list[dict[str, str]]] = {}
        self.writers = {"maintainer"}

    def accept(self, number: int, by: str = "maintainer") -> None:
        self.issues[number] = ["proposal", "accepted"]
        self.events[number] = [{"event": "labeled", "label": "accepted", "actor": by}]

    def __call__(self, args: list[str], cwd: Path, *, input_text: str | None = None) -> GhResult:
        if args[:2] == ["pr", "view"]:
            return GhResult(True, self.body, "")
        if args[:2] == ["issue", "view"]:
            number = int(args[2])
            if number not in self.issues:
                return GhResult(False, "", "not found")
            data = {
                "number": number,
                "title": "t",
                "body": "",
                "labels": [{"name": n} for n in self.issues[number]],
                "state": "OPEN",
                "comments": [],
            }
            return GhResult(True, json.dumps(data), "")
        if args[0] == "api" and args[1].endswith("/events"):
            number = int(args[1].split("/")[-2])
            lines = "\n".join(json.dumps(e) for e in self.events.get(number, []))
            return GhResult(True, lines, "")
        if args[0] == "api" and args[1].endswith("/permission"):
            login = args[1].split("/")[-2]
            return GhResult(True, "write\n" if login in self.writers else "read\n", "")
        return GhResult(False, "", f"unexpected gh call: {args}")


@pytest.fixture()
def forge(monkeypatch: pytest.MonkeyPatch) -> Forge:
    fake = Forge()
    monkeypatch.setattr("leitwerk.github._run_gh", fake)
    return fake


def guard(root: Path, base: str, *, mode: str = "enforce") -> tuple[int, str]:
    """Run the CLI on the diff base..HEAD; mode is stored in budgets.toml of `base`."""
    result = runner.invoke(
        app,
        ["proposal-guard", "--base", base, "--head", "HEAD", "--pr", "5", "--repo-root", str(root)],
    )
    return result.exit_code, result.output


@pytest.fixture()
def repo(project: Path) -> Path:
    commit_all(project, "base")
    git(project, "branch", "base")
    git(project, "checkout", "-q", "-b", "change")
    return project


def change_contract(root: Path, message: str = "specs: change") -> None:
    path = root / "specs/glossary.yaml"
    path.write_text(path.read_text(encoding="utf-8") + "# edit\n", encoding="utf-8")
    commit_all(root, message)


def test_no_reference_fails(repo: Path, forge: Forge) -> None:
    change_contract(repo)
    code, out = guard(repo, "base")
    assert code == 1
    assert "names no proposal" in out and "specs/glossary.yaml" in out


@pytest.mark.parametrize("phase", ["concept", "develop", "maintain"])
def test_the_gate_enforces_in_every_phase(repo: Path, forge: Forge, phase: str) -> None:
    set_phase(repo, phase)
    change_contract(repo)
    code, out = guard(repo, "base")
    assert code == 1 and "names no proposal" in out


def test_issue_without_accepted_label_fails(repo: Path, forge: Forge) -> None:
    forge.issues[7] = ["proposal"]
    forge.body = "Proposal: #7"
    change_contract(repo)
    code, out = guard(repo, "base")
    assert code == 1 and "#7 does not carry the label `accepted`" in out


def test_label_set_by_a_non_member_does_not_count(repo: Path, forge: Forge) -> None:
    forge.accept(7, by="stranger")
    forge.body = "Proposal: #7"
    change_contract(repo)
    code, out = guard(repo, "base")
    assert code == 1 and "set by stranger, who has no write access" in out


def test_label_removed_again_does_not_count(repo: Path, forge: Forge) -> None:
    forge.accept(7)
    forge.events[7].append({"event": "unlabeled", "label": "accepted", "actor": "maintainer"})
    forge.issues[7] = ["proposal", "accepted"]
    forge.body = "Proposal: #7"
    change_contract(repo)
    assert guard(repo, "base")[0] == 1


def test_accepted_proposal_in_the_body_passes(repo: Path, forge: Forge) -> None:
    forge.accept(7)
    forge.body = "Adds a term.\n\nProposal: #7\n"
    change_contract(repo)
    code, out = guard(repo, "base")
    assert code == 0 and "OK: proposal gate passed" in out


def test_accepted_proposal_in_a_commit_message_passes(repo: Path, forge: Forge) -> None:
    forge.accept(7)
    change_contract(repo, "specs: add a term\n\nProposal: #7\n")
    assert guard(repo, "base")[0] == 0


def test_any_one_accepted_reference_is_enough(repo: Path, forge: Forge) -> None:
    forge.accept(8)
    forge.issues[7] = ["proposal"]
    forge.body = "Proposal: #7\nProposal: #8"
    change_contract(repo)
    assert guard(repo, "base")[0] == 0


def test_diff_outside_the_contract_passes(repo: Path, forge: Forge) -> None:
    (repo / "implementation").mkdir(exist_ok=True)
    (repo / "implementation/a.txt").write_text("a\n", encoding="utf-8")
    commit_all(repo)
    code, out = guard(repo, "base")
    assert code == 0 and "No contract file changed" in out


def test_lock_only_diff_passes(repo: Path, forge: Forge) -> None:
    (repo / "specs/baseline.lock.json").write_text('{"baseline": "b", "frozen_at": "x"}\n')
    commit_all(repo)
    assert guard(repo, "base")[0] == 0


def test_old_date_switch_keys_are_ignored(repo: Path, forge: Forge) -> None:
    path = repo / ".leitwerk/config/budgets.toml"
    path.write_text(
        path.read_text(encoding="utf-8").replace(
            "[discovery]\n",
            '[discovery]\nproposal_gate = "warn"\nproposal_gate_since = "2999-01-01"\n',
        ),
        encoding="utf-8",
    )
    assert load_budgets_config(repo).discovery.aggregates is False
    change_contract(repo)
    assert guard(repo, "base")[0] == 1


def test_unreadable_issue_fails_closed(repo: Path, forge: Forge) -> None:
    forge.body = "Proposal: #99"
    change_contract(repo)
    code, out = guard(repo, "base")
    assert code == 1 and "#99" in out


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("specs/hlr.yaml", True),
        ("specs/adr/0001-x.md", True),
        ("discovery/vision.md", True),
        ("specs/baseline.lock.json", False),
        ("discovery/events.yaml", False),
        ("implementation/a.py", False),
    ],
)
def test_contract_paths(path: str, expected: bool) -> None:
    assert is_contract_path(path) is expected


def test_references_are_read_from_line_starts() -> None:
    assert referenced_proposals("x\nProposal: #4\n  proposal: #2", "see Proposal: #9 inline") == [
        2,
        4,
    ]


def test_init_writes_no_gate_switch_day(project: Path) -> None:
    text = (project / ".leitwerk/config/budgets.toml").read_text(encoding="utf-8")
    assert "proposal_gate" not in text


# status and dashboard


def package(number: int, route: str, **extra: object) -> str:
    pkg = ChangePackage(proposal=number, levels=["req"], route=route, **extra)  # type: ignore[arg-type]
    return package_comment("Triage.", pkg)


def thread(number: int, comment: str = "", body: str = "") -> IssueThread:
    return IssueThread(number, f"p{number}", body, ("proposal",), "OPEN", (comment,))


def test_local_numbers_in_status_and_dashboard(project: Path) -> None:
    write_contract(project)
    write_discovery(project, vision=VISION.replace("None.", "[OPEN]"), events=EVENTS + SPOT)
    snap = collect_project_snapshot(project, include_github=False)
    d = snap.discovery
    assert (d.present, d.open_markers, d.open_hotspots, d.hlrs_without_source) == (True, 1, 1, 1)
    text = format_status_text(snap)
    assert "Discovery: 1 open hotspot(s) | 1 [OPEN] marker(s) in the vision" in text
    assert "1 HLR(s) without source" in text
    html = render_dashboard_html(snap)
    assert "Discovery</h2>" in html and "HLRs without origin" in html
    assert "GitHub was not read" in html


def test_proposal_numbers_by_route_and_parked_affected(project: Path) -> None:
    write_discovery(
        project, events=EVENTS + SPOT.replace("refs: []", "status: resolved, resolution: x")
    )
    labels = frozenset({"proposal"})
    issues = {
        1: (labels, "OPEN"),
        2: (labels, "OPEN"),
        3: (labels, "OPEN"),
        4: (frozenset({"proposal", "parked"}), "OPEN"),
        5: (frozenset({"proposal", "retro"}), "OPEN"),
        6: (frozenset({"proposal", "retro", "rejected"}), "CLOSED"),
        7: (frozenset({"proposal", "accepted"}), "CLOSED"),
    }
    threads = {
        7: thread(7, package(7, "ticket")),
        1: thread(1, package(1, "shape")),
        2: thread(2, package(2, "baseline")),
        3: thread(3),
        4: IssueThread(4, "p4", "Blocked by HS-1", ("proposal", "parked"), "OPEN", ()),
    }
    from leitwerk.discoverystats import local_stats

    stats = with_proposals(project, local_stats(project, date(2026, 12, 16)), issues, threads)
    assert stats.open_by_route == (("baseline", 1), ("shape", 1), ("untriaged", 2))
    assert stats.routed_by_route == (("baseline", 1), ("shape", 1), ("ticket", 1))
    assert stats.parked == 1 and stats.parked_affected == (4,)
    assert stats.retro == 1
    lines = format_lines(stats)
    assert "4 open proposal(s) (baseline 1, shape 1, untriaged 2)" in lines[0]
    assert lines[1].startswith("Parked and affected by recent model changes: #4")


def test_parked_proposal_touching_a_new_glossary_term_is_affected(project: Path) -> None:
    (project / "specs/glossary.yaml").write_text(
        "terms:\n  - {term: baseline diff, definition: What changed between two baselines}\n",
        encoding="utf-8",
    )
    pkg = ChangePackage(
        proposal=9,
        levels=["glossary"],
        touches={"glossary": Touch(add=["Baseline Diff"])},
        route="park",
        open_question="What is a diff?",
    )
    parked = IssueThread(9, "p9", "", ("proposal", "parked"), "OPEN", (package_comment("x", pkg),))
    assert affected_parked(project, [parked]) == (9,)


def test_dashboard_tiles_with_proposals(project: Path) -> None:
    stats = DiscoveryStats(
        present=True,
        proposals_read=True,
        open_by_route=(("shape", 2),),
        parked=1,
        parked_affected=(4,),
        retro=3,
        expired_research=2,
    )
    snap = collect_project_snapshot(project, include_github=False)
    from dataclasses import replace

    html = render_dashboard_html(replace(snap, discovery=stats))
    assert "Open proposals" in html and "shape 2" in html
    assert "1 affected by model changes" in html and "Retro proposals" in html
    assert "Expired research" in html


def test_no_discovery_directory_means_no_discovery_output(project: Path) -> None:
    import shutil

    shutil.rmtree(project / "discovery")
    snap = collect_project_snapshot(project, include_github=False)
    assert not snap.discovery.present
    assert "Discovery:" not in format_status_text(snap)
    assert "Open hotspots" not in render_dashboard_html(snap)
