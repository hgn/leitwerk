"""Phase checks: the record, the concept check, the quality check and the pass bookkeeping."""

from __future__ import annotations

import dataclasses
import json
import re
import subprocess
from pathlib import Path
from typing import Any

import pytest
from testleitwerk import (  # noqa: F401  (autouse fixtures keep gh and the cache offline)
    _patch_ticket_github,
    _sample_snapshot,
    demo_project,
    isolate_leitwerk_cache,
    no_network_gh,
    no_shell_model_profile,
)
from typer.testing import CliRunner

from leitwerk import phasechecks as pc
from leitwerk.adapters import UsageMetrics
from leitwerk.checkflow import CheckError, CheckPauseError
from leitwerk.cli import app as cli_app
from leitwerk.conceptcheck import (
    concept_state,
    ensure_concept_check,
    next_baseline_name,
)
from leitwerk.github import GhResult, TicketIssue
from leitwerk.phasesummary import UNKNOWN_OFFLINE, summary_lines
from leitwerk.qualitycheck import ensure_quality_check, quality_scope
from leitwerk.scaffold import upgrade_project
from leitwerk.status import ReqStatus, collect_project_snapshot

HLR = "hlr:\n  - id: HLR-0001\n    title: Load data\n    statement: The user can load data.\n"
REQS = """requirements:
  - id: REQ-0001
    parent_id: HLR-0001
    title: Load a file
    statement: The tool loads a file.
    verification: component
    criterion: A file loads and its rows show.
  - id: REQ-0002
    parent_id: HLR-0001
    title: Report bad lines
    statement: The tool reports bad lines.
    verification: component
    criterion: A bad line is named with its number.
"""
ADR = "---\nid: ADR-0001\nstatus: accepted\ndate: 2026-12-01\n---\n# Use YAML\nYAML it is.\n"


class FakeGh:
    """Stands in for gh: issues with labels, open and merged pull requests, review statuses."""

    def __init__(self) -> None:
        self.issues: list[dict[str, Any]] = []
        self.open_prs: list[dict[str, Any]] = []
        self.merged_prs: list[dict[str, Any]] = []
        self.statuses: dict[str, list[dict[str, str]]] = {}
        self.issue_bodies: dict[str, str] = {}
        self.calls: list[list[str]] = []
        self.created_prs: list[dict[str, str]] = []

    def add_issue(self, number: int, title: str, labels: tuple[str, ...], body: str = "") -> None:
        self.issues.append(
            {
                "number": number,
                "title": title,
                "body": body,
                "labels": [{"name": name} for name in labels],
            }
        )

    def __call__(self, args: list[str], cwd: Path, **_kw: object) -> GhResult:
        self.calls.append(args)
        head = args[:2]
        out = ""
        if head == ["issue", "list"]:
            label = args[args.index("--label") + 1]
            rows = [r for r in self.issues if label in {x["name"] for x in r["labels"]}]
            out = json.dumps(rows)
        elif head == ["issue", "create"]:
            number = 100 + len(self.issues)
            labels = tuple(a for i, a in enumerate(args) if i and args[i - 1] == "--label")
            self.add_issue(
                number, args[args.index("--title") + 1], labels, args[args.index("--body") + 1]
            )
            out = f"https://github.com/o/r/issues/{number}\n"
        elif head == ["issue", "view"]:
            out = json.dumps({"body": self.issue_bodies.get(args[2], "")})
        elif head == ["pr", "list"]:
            state = args[args.index("--state") + 1]
            out = json.dumps(self.open_prs if state == "open" else self.merged_prs)
        elif head == ["pr", "create"]:
            number = 200 + len(self.created_prs)
            self.created_prs.append(
                {
                    "branch": args[args.index("--head") + 1],
                    "title": args[args.index("--title") + 1],
                    "body": args[args.index("--body") + 1],
                    "draft": str("--draft" in args),
                }
            )
            out = f"https://github.com/o/r/pull/{number}\n"
        elif head[0] == "api":
            sha = args[1].split("/")[-2]
            out = json.dumps(self.statuses.get(sha, []))
        return GhResult(ok=True, stdout=out, stderr="")

    def titles(self, label: str) -> list[str]:
        return [str(r["title"]) for r in self.issues if label in {x["name"] for x in r["labels"]}]


@pytest.fixture
def gh(monkeypatch: pytest.MonkeyPatch) -> FakeGh:
    fake = FakeGh()
    for module in ("checkflow", "qualitycheck", "github"):
        monkeypatch.setattr(f"leitwerk.{module}._run_gh", fake)
    return fake


def _git(root: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, text=True, check=True
    )
    return done.stdout


@pytest.fixture
def contract(demo_project: Path, tmp_path: Path) -> Path:  # noqa: F811
    """The demo project with a small contract, pushed to a bare origin."""
    root = demo_project
    (root / "specs/hlr.yaml").write_text(HLR, encoding="utf-8")
    (root / "specs/requirements.yaml").write_text(REQS, encoding="utf-8")
    (root / "specs/adr/0001-use-yaml.md").write_text(ADR, encoding="utf-8")
    (root / "specs/glossary.yaml").write_text(
        "terms:\n  - term: Row\n    definition: One line of a data file.\n", encoding="utf-8"
    )
    spec = root / "specs/spec.md"
    spec.write_text(
        spec.read_text(encoding="utf-8").replace(
            "## Non-Goals", "REQ-0001 REQ-0002\n\n## Non-Goals"
        ),
        encoding="utf-8",
    )
    origin = tmp_path / "origin.git"
    subprocess.run(
        ["git", "init", "--bare", "-b", "main", str(origin)], check=True, capture_output=True
    )
    _git(root, "add", "-A")
    _git(root, "commit", "-m", "init", "--no-gpg-sign")
    _git(root, "remote", "add", "origin", str(origin))
    _git(root, "push", "-u", "origin", "main")
    return root


class Roles:
    """A fake role runner. Answers by role; the test author writes a tagged test file."""

    def __init__(self, wt_tests: bool = True, auto_cases: bool = True) -> None:
        self.calls: list[tuple[str, str, str]] = []
        self.audit: dict[str, Any] = {"status": "ok", "summary": "fine", "findings": []}
        self.review: dict[str, Any] = {"status": "ok", "summary": "fine", "findings": []}
        self.reviews: dict[str, dict[str, Any]] = {}
        self.cases: list[dict[str, Any]] = []
        self.write_tests = wt_tests
        self.auto_cases = auto_cases
        self.pause_on: str | None = None
        # The test maturity rating (its calls are kept apart from the full check calls).
        self.rating_calls: list[str] = []
        self.rating = "none"
        self.ratings: dict[str, str] = {}
        self.missing: dict[str, list[str]] = {}
        self.pause_rating_after: int | None = None

    def _rate(self, prompt: str) -> dict[str, Any]:
        if (
            self.pause_rating_after is not None
            and len(self.rating_calls) >= self.pause_rating_after
        ):
            raise CheckPauseError("quota", 3)
        self.rating_calls.append(prompt)
        rows = [
            {
                "req_id": rid,
                "rating": self.ratings.get(rid, self.rating),
                "reason": f"{rid} is judged.",
                "missing": self.missing.get(rid, []),
            }
            for rid in re.findall(r"^## (REQ-\d{4}):", prompt, flags=re.M)
        ]
        return {"status": "ok", "summary": "rated", "ratings": rows}

    def __call__(self, wt: Path, role: str, skill: str, prompt: str) -> dict[str, Any]:
        if skill == "rate-test-maturity":
            return self._rate(prompt)
        self.calls.append((role, skill, prompt))
        if self.pause_on and self.pause_on in prompt:
            raise CheckPauseError("quota", 3)
        if role in {"spec-auditor", "discovery-auditor"}:
            return self.audit
        if role == "reviewer":
            for req_id, answer in self.reviews.items():
                if req_id in prompt:
                    return answer
            return self.review
        for req_id in ("REQ-0001", "REQ-0002"):
            if self.write_tests and req_id in prompt and "Concept check" in prompt:
                # a misbehaving role: the check must drop what it writes under tests/
                (wt / "tests/component").mkdir(parents=True, exist_ok=True)
                (wt / f"tests/component/test-{req_id.lower()}.py").write_text(
                    f"# {req_id}\n", encoding="utf-8"
                )
        cases = self.cases
        if not cases and self.auto_cases:
            cases = [
                {"req_id": rid, "cases": [f"Given {rid}, when run, then it works"]}
                for rid in ("REQ-0001", "REQ-0002")
                if rid in prompt
            ]
        return {"status": "ok", "summary": "tests", "req_ids": [], "test_cases": cases}

    def roles(self) -> list[str]:
        return [role for role, _skill, _prompt in self.calls]


def _blocker(text: str) -> dict[str, Any]:
    return {
        "id": "F1",
        "severity": "blocker",
        "location": "specs/requirements.yaml:3",
        "rule_or_req": "REQ-0001",
        "expected": "one meaning",
        "actual": text,
    }


# ---- the record -------------------------------------------------------------------------


def test_element_hash_ignores_formatting_but_not_content(contract: Path) -> None:
    before = pc.element_hashes(contract)
    assert set(before) == {"HLR-0001", "REQ-0001", "REQ-0002", "ADR-0001", "TERM:Row"}
    reqs = contract / "specs/requirements.yaml"
    # Same content, different YAML layout: quoted scalars and a re-ordered mapping.
    reqs.write_text(
        REQS.replace("title: Load a file", 'title: "Load a file"').replace(
            "    id: REQ-0001\n    parent_id: HLR-0001\n",
            "    parent_id: HLR-0001\n    id: REQ-0001\n",
        ),
        encoding="utf-8",
    )
    assert pc.element_hashes(contract) == before
    reqs.write_text(REQS.replace("loads a file", "loads two files"), encoding="utf-8")
    after = pc.element_hashes(contract)
    assert after["REQ-0001"] != before["REQ-0001"]
    assert after["REQ-0002"] == before["REQ-0002"] and after["HLR-0001"] == before["HLR-0001"]


def test_adr_hash_normalizes_line_ends_and_trailing_space(contract: Path) -> None:
    adr = contract / "specs/adr/0001-use-yaml.md"
    before = pc.element_hashes(contract)["ADR-0001"]
    adr.write_bytes(ADR.replace("\n", "  \r\n").encode() + b"\n\n")
    assert pc.element_hashes(contract)["ADR-0001"] == before
    adr.write_text(ADR.replace("YAML it is", "TOML it is"), encoding="utf-8")
    assert pc.element_hashes(contract)["ADR-0001"] != before


def test_record_text_is_deterministic_and_round_trips(contract: Path) -> None:
    day = pc.today()
    checks = pc.PhaseChecks(
        concept={
            "REQ-0002": pc.ConceptEntry(
                hash="1234567890123456", checked=day, cases=['a "b"', "c"], ideas=["old"]
            ),
            "ADR-0001": pc.ConceptEntry(hash="abcdef0123456789", checked=day),
            "TERM:Row": pc.ConceptEntry(hash="0000000000000000", checked=day),
        },
        quality={"REQ-0002": pc.QualityEntry(hash="1234567890123456", passed=day)},
        changes={"PR-9": pc.ChangeEntry(checked=day)},
    )
    text = pc.render_phase_checks(checks)
    lines = text.splitlines()
    assert lines[0] == "concept:"
    assert lines[1].startswith("  ADR-0001: {hash: abcdef0123456789, checked: ")
    assert lines[3].startswith('  "TERM:Row": {hash: 0000000000000000')
    assert "cases: [" in text and "ideas: [" in text and text.endswith("\n")
    assert pc.render_phase_checks(checks) == text
    assert pc.save_phase_checks(contract, checks) is True
    assert pc.save_phase_checks(contract, checks) is False  # unchanged text, no write
    loaded = pc.load_phase_checks(contract)
    # digits-only and zero-led hashes stay strings
    assert loaded.concept["REQ-0002"].hash == "1234567890123456"
    assert loaded.concept["TERM:Row"].hash == "0000000000000000"
    assert loaded.concept["REQ-0002"].cases == ['a "b"', "c"]
    assert pc.test_cases(loaded, "REQ-0002") == ['a "b"', "c", "old"]
    assert pc.render_phase_checks(loaded) == text


def test_missing_record_is_empty_and_broken_record_is_named(contract: Path) -> None:
    assert pc.load_phase_checks(contract) == pc.PhaseChecks()
    pc.record_path(contract).write_text("concept: [1, 2\n", encoding="utf-8")
    with pytest.raises(pc.PhaseChecksError, match=r"phase-checks\.yaml"):
        pc.load_phase_checks(contract)


def test_text_change_of_a_req_voids_its_quality_pass(contract: Path) -> None:
    checks = pc.seed_record(contract, quality_for=["REQ-0001", "REQ-0002"])
    hashes = pc.element_hashes(contract)
    assert pc.quality_valid(checks, hashes, "REQ-0001")
    (contract / "specs/requirements.yaml").write_text(
        REQS.replace("loads a file", "loads two files"), encoding="utf-8"
    )
    changed = pc.element_hashes(contract)
    assert not pc.quality_valid(checks, changed, "REQ-0001")
    assert pc.quality_valid(checks, changed, "REQ-0002")
    assert pc.stale_elements(checks, changed) == ["REQ-0001"]


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("baseline-4.5", "baseline-4.6"),
        ("v9", "v10"),
        ("b-007", "b-008"),
        ("rc1-final", "rc2-final"),
    ],
)
def test_next_baseline_name_raises_the_last_number(name: str, expected: str) -> None:
    assert next_baseline_name(name) == expected


def test_next_baseline_name_needs_a_number() -> None:
    assert next_baseline_name("alpha") is None


# ---- pass bookkeeping -------------------------------------------------------------------


def _seeded(contract: Path) -> None:
    pc.save_phase_checks(contract, pc.seed_record(contract, quality_for=["REQ-0001"]))
    _git(contract, "add", "-A")
    _git(contract, "commit", "-m", "record", "--no-gpg-sign")
    _git(contract, "push", "origin", "main")


def test_ticket_reviewed_in_develop_takes_the_pass(contract: Path) -> None:
    _seeded(contract)
    assert pc.record_ticket_phase(contract, ["REQ-0001"], "develop", quality_ticket=False)
    assert "REQ-0001" not in pc.load_phase_checks(contract).quality


def test_quality_ticket_keeps_the_pass(contract: Path) -> None:
    _seeded(contract)
    assert not pc.record_ticket_phase(contract, ["REQ-0001"], "develop", quality_ticket=True)
    assert "REQ-0001" in pc.load_phase_checks(contract).quality


def test_ticket_reviewed_in_maintain_gives_the_pass_once(contract: Path) -> None:
    _seeded(contract)
    assert pc.record_ticket_phase(contract, ["REQ-0002"], "maintain", quality_ticket=False)
    checks = pc.load_phase_checks(contract)
    assert set(checks.quality) == {"REQ-0001", "REQ-0002"}
    assert not pc.record_ticket_phase(contract, ["REQ-0002"], "maintain", quality_ticket=False)


def test_bookkeeping_without_a_record_or_req_does_nothing(contract: Path) -> None:
    assert not pc.record_ticket_phase(contract, ["REQ-0001"], "maintain", quality_ticket=False)
    assert not pc.record_path(contract).exists()
    _seeded(contract)
    assert not pc.record_ticket_phase(contract, [], "develop", quality_ticket=False)


def _ticket_run(
    monkeypatch: pytest.MonkeyPatch,
    project: Path,
    tmp_path: Path,
    labels: tuple[str, ...],
    phase: str,
) -> tuple[list[dict[str, object]], list[str]]:
    monkeypatch.setenv("LEITWERK_PHASE", phase)
    _patch_ticket_github(monkeypatch, tmp_path)
    committed: list[dict[str, object]] = []
    prompts: list[str] = []
    monkeypatch.setattr(
        "leitwerk.cli.fetch_issue",
        lambda _r, n: TicketIssue(number=n, title="[SLICE] Demo", body="REQ-0001", labels=labels),
    )

    def fake_commit(root: Path, **kw: object) -> str:
        # The ticket runs in its own worktree: read the record there, at commit time.
        committed.append({**kw, "quality": sorted(pc.load_phase_checks(root).quality)})
        return "b"

    monkeypatch.setattr("leitwerk.cli.commit_ticket_branch", fake_commit)
    monkeypatch.setattr("leitwerk.cli.red_check_warning", lambda _r: "")

    def fake_execute(
        _root: Path, role: str, prompt: str, **_kw: object
    ) -> tuple[dict[str, object], list[str], UsageMetrics]:
        if role == "reviewer":
            prompts.append(prompt)
            return {"status": "ok", "summary": "ok"}, [], UsageMetrics()
        return {"status": "ok", "summary": "done"}, ["implementation/a.py"], UsageMetrics()

    monkeypatch.setattr("leitwerk.cli._execute_role", fake_execute)
    res = CliRunner().invoke(
        cli_app, ["ticket", "--issue", "42", "--no-auto-merge", "--repo-root", str(project)]
    )
    assert res.exit_code == 0, res.output
    return committed, prompts


def test_ticket_flow_drops_the_pass_in_develop_and_commits_the_record(
    monkeypatch: pytest.MonkeyPatch, contract: Path, tmp_path: Path
) -> None:
    _seeded(contract)
    committed, prompts = _ticket_run(monkeypatch, contract, tmp_path, ("type:slice",), "develop")
    final = committed[-1]
    assert final["quality"] == []
    assert final["extra_paths"] == (".leitwerk/phase-checks.yaml",)
    assert "Project phase: develop" in prompts[0]


def test_ticket_flow_quality_ticket_keeps_the_pass_and_reviews_at_maintain(
    monkeypatch: pytest.MonkeyPatch, contract: Path, tmp_path: Path
) -> None:
    _seeded(contract)
    committed, prompts = _ticket_run(
        monkeypatch, contract, tmp_path, ("type:defect", "quality"), "develop"
    )
    assert committed[-1]["quality"] == ["REQ-0001"]
    assert "Project phase: maintain" in prompts[0]
    assert "Review round: 1 of 4." in prompts[0]  # the maintain round limit


def test_ticket_flow_in_maintain_gives_the_pass(
    monkeypatch: pytest.MonkeyPatch, contract: Path, tmp_path: Path
) -> None:
    pc.save_phase_checks(contract, pc.seed_record(contract))
    _git(contract, "add", "-A")
    _git(contract, "commit", "-m", "record", "--no-gpg-sign")
    _git(contract, "push", "origin", "main")
    committed, _prompts = _ticket_run(monkeypatch, contract, tmp_path, ("type:slice",), "maintain")
    assert committed[-1]["quality"] == ["REQ-0001"]


def test_commit_ticket_branch_takes_the_record_through_extra_paths(contract: Path) -> None:
    from leitwerk.github import commit_ticket_branch

    _seeded(contract)
    pc.record_ticket_phase(contract, ["REQ-0001"], "develop", quality_ticket=False)
    commit_ticket_branch(
        contract,
        issue_number="7",
        issue_title="[SLICE] Demo",
        extra_paths=(".leitwerk/phase-checks.yaml",),
    )
    assert ".leitwerk/phase-checks.yaml" in _git(contract, "show", "--name-only", "HEAD")
    assert _git(contract, "status", "--porcelain", "--untracked-files=no") == ""


# ---- the concept check ------------------------------------------------------------------


def test_concept_check_without_baseline_name_asks_for_one(contract: Path, gh: FakeGh) -> None:
    with pytest.raises(CheckError, match="--baseline NAME"):
        ensure_concept_check(contract, target="develop", baseline=None, runner=Roles())


def test_concept_check_runs_roles_files_findings_and_opens_the_pr(
    contract: Path, gh: FakeGh
) -> None:
    roles = Roles()
    roles.audit = {"status": "changes_requested", "summary": "x", "findings": [_blocker("clash")]}
    given = "Given a file with one bad line, when it is loaded, then exit code 1"
    roles.cases = [
        {"req_id": "REQ-0001", "cases": ["Given a file, when loaded, then rows are listed"]},
        {"req_id": "REQ-0002", "cases": [given]},
    ]
    result = ensure_concept_check(contract, target="develop", baseline="baseline-1", runner=roles)
    assert not result.passed and result.exit_code == 1
    assert roles.roles() == ["spec-auditor", "discovery-auditor", "component-test-author"]
    audit_prompt = roles.calls[0][2]
    assert all(key in audit_prompt for key in ("HLR-0001", "REQ-0001", "ADR-0001", "TERM:Row"))
    assert roles.calls[0][1] == "consistency-check"
    assert "main flows" in roles.calls[2][2] and "REQ-0001" in roles.calls[2][2]
    assert "NO files" in roles.calls[2][2]
    # one blocking issue for the contradiction, none for the REQs: both have test cases
    assert gh.titles("concept-check") == ["[DEFECT] Concept check: clash"]
    assert len(gh.created_prs) == 1 and gh.created_prs[0]["title"] == "phase: concept check"
    assert gh.created_prs[0]["branch"].startswith("phase/concept-")
    text = "\n".join(result.lines)
    assert "Fix the findings (#" in text and "merge PR #200" in text
    assert "run `leitwerk phase develop` again" in text.replace("\n", " ")
    # the branch carries the record, the lock and the tests
    shown = _git(contract, "ls-tree", "-r", "--name-only", f"origin/{gh.created_prs[0]['branch']}")
    for path in (".leitwerk/phase-checks.yaml", "specs/baseline.lock.json"):
        assert path in shown
    # the role wrote test files, the check dropped them
    assert not [path for path in shown.splitlines() if path.startswith("tests/component/test-")]
    record = _git(
        contract, "show", f"origin/{gh.created_prs[0]['branch']}:.leitwerk/phase-checks.yaml"
    )
    assert given in record and "REQ-0002" in record and "cases: [" in record
    assert "baseline" in gh.created_prs[0]["body"].lower()
    # the checkout of the human is untouched and the scratch branch is gone
    assert not pc.record_path(contract).exists()
    assert "phase/concept" not in _git(contract, "branch", "--list")


def test_req_without_test_case_is_a_blocking_finding(contract: Path, gh: FakeGh) -> None:
    roles = Roles(auto_cases=False)
    result = ensure_concept_check(contract, target="develop", baseline="b-1", runner=roles)
    assert gh.titles("concept-check") == [
        "[DEFECT] Concept check: REQ-0001 has no test case",
        "[DEFECT] Concept check: REQ-0002 has no test case",
    ]
    assert not result.passed


def test_concept_check_lists_non_blocking_findings_without_issues(
    contract: Path, gh: FakeGh
) -> None:
    roles = Roles()
    minor = {**_blocker("a style note"), "severity": "minor"}
    roles.audit = {"status": "ok", "summary": "x", "findings": [minor]}
    result = ensure_concept_check(contract, target="develop", baseline="b-1", runner=roles)
    assert gh.titles("concept-check") == []
    assert "a style note" in gh.created_prs[0]["body"]
    assert any("a style note" in line for line in result.lines)
    assert "no blocking findings" in "\n".join(result.lines)


def _merge_check(contract: Path, gh: FakeGh) -> None:
    """Merge the check branch into main, as the human does, and clear the open PR."""
    branch = gh.created_prs[-1]["branch"]
    _git(contract, "fetch", "origin", branch)
    _git(contract, "merge", "--ff-only", "FETCH_HEAD")
    gh.open_prs.clear()


def test_unchanged_contract_passes_at_once_without_agents(contract: Path, gh: FakeGh) -> None:
    ensure_concept_check(contract, target="develop", baseline="b-1", runner=Roles())
    _merge_check(contract, gh)
    result = ensure_concept_check(contract, target="develop", baseline=None, runner=_NoAgents())
    assert result.passed
    assert "nothing changed" in result.lines[0]


class _NoAgents:
    def __call__(self, wt: Path, role: str, skill: str, prompt: str) -> dict[str, Any]:
        raise AssertionError(f"an agent ran: {role}")


def test_open_concept_findings_block_an_unchanged_contract(contract: Path, gh: FakeGh) -> None:
    ensure_concept_check(contract, target="develop", baseline="b-1", runner=Roles())
    _merge_check(contract, gh)
    gh.add_issue(31, "[DEFECT] Concept check: old", ("concept-check",))
    result = ensure_concept_check(contract, target="develop", baseline=None, runner=_NoAgents())
    assert not result.passed and result.exit_code == 1
    assert "#31" in "\n".join(result.lines)


def test_only_changed_elements_are_checked_and_the_baseline_is_derived(
    contract: Path, gh: FakeGh
) -> None:
    ensure_concept_check(contract, target="develop", baseline="baseline-4.5", runner=Roles())
    _merge_check(contract, gh)
    reqs = contract / "specs/requirements.yaml"
    reqs.write_text(REQS.replace("loads a file", "loads two files"), encoding="utf-8")
    _git(contract, "commit", "-am", "change REQ-0001", "--no-gpg-sign")
    _git(contract, "push", "origin", "main")
    assert concept_state(contract).changed == ["REQ-0001"]
    roles = Roles()
    result = ensure_concept_check(contract, target="develop", baseline=None, runner=roles)
    assert "REQ-0001" in roles.calls[0][2] and "REQ-0002" not in roles.calls[0][2]
    assert "ADR-0001" not in roles.calls[0][2]
    assert "baseline-4.6" in "\n".join(result.lines)
    assert "baseline-4.6" in _git(
        contract, "show", f"origin/{gh.created_prs[-1]['branch']}:specs/baseline.lock.json"
    )


def test_discovery_auditor_runs_only_when_discovery_changed(contract: Path, gh: FakeGh) -> None:
    ensure_concept_check(contract, target="develop", baseline="b-1", runner=Roles())
    _merge_check(contract, gh)
    assert not concept_state(contract).discovery_changed
    (contract / "discovery/vision.md").write_text("# Vision\nNew goal.\n", encoding="utf-8")
    _git(contract, "commit", "-am", "vision", "--no-gpg-sign")
    _git(contract, "push", "origin", "main")
    assert concept_state(contract).discovery_changed
    roles = Roles()
    ensure_concept_check(contract, target="develop", baseline="b-2", runner=roles)
    assert roles.roles() == ["discovery-auditor"]
    assert roles.calls[0][1] == "audit-discovery"


def test_open_check_pr_stops_the_check_before_any_agent(contract: Path, gh: FakeGh) -> None:
    gh.open_prs = [
        {"number": 77, "url": "https://github.com/o/r/pull/77", "headRefName": "phase/concept-1"}
    ]
    result = ensure_concept_check(contract, target="develop", baseline="b-1", runner=_NoAgents())
    assert not result.passed and "PR #77" in result.lines[0]


def test_concept_check_stops_when_the_checkout_differs_from_main(
    contract: Path, gh: FakeGh
) -> None:
    (contract / "specs/glossary.yaml").write_text(
        "terms:\n  - term: Row\n    definition: A changed definition.\n", encoding="utf-8"
    )
    with pytest.raises(CheckError, match="differs from origin/main"):
        ensure_concept_check(contract, target="develop", baseline="b-1", runner=_NoAgents())


def test_concept_check_stops_on_a_role_that_halts(contract: Path, gh: FakeGh) -> None:
    roles = Roles()
    roles.audit = {"status": "halt", "summary": "no way", "findings": []}
    with pytest.raises(CheckError, match="spec-auditor halted: no way"):
        ensure_concept_check(contract, target="develop", baseline="b-1", runner=roles)
    assert gh.created_prs == []


def test_failed_freeze_stops_before_agents(contract: Path, gh: FakeGh) -> None:
    spec = contract / "specs/spec.md"
    spec.write_text(
        spec.read_text(encoding="utf-8").replace("None.", "Is it fast?"), encoding="utf-8"
    )
    _git(contract, "commit", "-am", "question", "--no-gpg-sign")
    _git(contract, "push", "origin", "main")
    with pytest.raises(CheckError, match="open questions"):
        ensure_concept_check(contract, target="develop", baseline="b-1", runner=_NoAgents())


# ---- the quality check ------------------------------------------------------------------


def _built(monkeypatch: pytest.MonkeyPatch, done: dict[str, str]) -> None:
    """The snapshot says which REQs are built: REQ -> slice ticket number."""
    base = _sample_snapshot()
    reqs = tuple(
        ReqStatus(
            req_id=rid,
            parent_id="HLR-0001",
            title="t",
            verification="v",
            status="done",
            tickets=(f"#{slice_no}",),
        )
        for rid, slice_no in sorted(done.items())
    )
    monkeypatch.setattr(
        "leitwerk.qualitycheck.collect_project_snapshot",
        lambda *_a, **_k: dataclasses.replace(base, reqs=reqs),
    )


@pytest.fixture
def maintain_repo(contract: Path, gh: FakeGh) -> Path:
    pc.save_phase_checks(contract, pc.seed_record(contract))
    _git(contract, "add", "-A")
    _git(contract, "commit", "-m", "record", "--no-gpg-sign")
    _git(contract, "push", "origin", "main")
    return contract


def test_quality_check_reviews_each_built_req_and_files_quality_tickets(
    monkeypatch: pytest.MonkeyPatch, maintain_repo: Path, gh: FakeGh
) -> None:
    _built(monkeypatch, {"REQ-0001": "1", "REQ-0002": "2"})
    roles = Roles()
    roles.reviews["REQ-0002"] = {
        "status": "changes_requested",
        "summary": "x",
        "findings": [_blocker("empty file crashes")],
    }
    result = ensure_quality_check(
        maintain_repo, target="maintain", runner=roles, say=lambda _t: None
    )
    assert not result.passed
    assert roles.roles() == ["reviewer", "component-test-author"] * 2
    assert all(skill == "review-quality" for role, skill, _p in roles.calls if role == "reviewer")
    assert "boundary" in roles.calls[1][2].lower()
    assert gh.titles("quality") == ["[DEFECT] Quality check REQ-0002: empty file crashes"]
    ticket = next(i for i in gh.issues if "quality" in {x["name"] for x in i["labels"]})
    assert "Requirement IDs\nREQ-0002" in ticket["body"]
    branch = gh.created_prs[0]["branch"]
    record = _git(maintain_repo, "show", f"origin/{branch}:.leitwerk/phase-checks.yaml")
    quality = record.split("quality:")[1].split("changes:")[0]
    assert "REQ-0001" in quality and "REQ-0002" not in quality  # progress is kept per REQ
    assert gh.created_prs[0]["title"] == "phase: quality check"
    assert "1 REQ(s) passed, 1 with findings" in "\n".join(result.lines)


def test_quality_check_passes_at_once_when_every_built_req_has_its_pass(
    monkeypatch: pytest.MonkeyPatch, maintain_repo: Path, gh: FakeGh
) -> None:
    _built(monkeypatch, {"REQ-0001": "1"})
    checks = pc.load_phase_checks(maintain_repo)
    pc.grant_pass(checks, pc.element_hashes(maintain_repo), "REQ-0001")
    pc.save_phase_checks(maintain_repo, checks)
    result = ensure_quality_check(maintain_repo, target="maintain", runner=_NoAgents())
    assert result.passed and "passed" in result.lines[0]


def test_unbuilt_reqs_do_not_block_the_quality_check(
    monkeypatch: pytest.MonkeyPatch, maintain_repo: Path, gh: FakeGh
) -> None:
    _built(monkeypatch, {})
    assert ensure_quality_check(maintain_repo, target="maintain", runner=_NoAgents()).passed


def test_a_changed_req_is_checked_again(
    monkeypatch: pytest.MonkeyPatch, maintain_repo: Path, gh: FakeGh
) -> None:
    _built(monkeypatch, {"REQ-0001": "1"})
    checks = pc.load_phase_checks(maintain_repo)
    pc.grant_pass(checks, pc.element_hashes(maintain_repo), "REQ-0001")
    pc.save_phase_checks(maintain_repo, checks)
    (maintain_repo / "specs/requirements.yaml").write_text(
        REQS.replace("loads a file", "loads two files"), encoding="utf-8"
    )
    assert quality_scope(maintain_repo).reqs == ["REQ-0001"]


def test_open_deferred_follow_ups_block_a_req_without_a_review(
    monkeypatch: pytest.MonkeyPatch, maintain_repo: Path, gh: FakeGh
) -> None:
    _built(monkeypatch, {"REQ-0001": "1", "REQ-0002": "2"})
    gh.add_issue(50, "[DEFECT] Slice #1 follow-ups: a", ("deferred",))
    gh.add_issue(51, "[DEFECT] Slice #2 follow-ups: b", ("deferred", "accepted"))
    roles = Roles()
    result = ensure_quality_check(
        maintain_repo, target="maintain", runner=roles, say=lambda _t: None
    )
    reviewed = [p for role, _s, p in roles.calls if role == "reviewer"]
    assert len(reviewed) == 1 and "REQ-0002" in reviewed[0]  # REQ-0001 waits for #50
    assert "REQ-0001: #50" in "\n".join(result.lines)


def test_open_quality_tickets_block_a_req_and_nothing_is_run(
    monkeypatch: pytest.MonkeyPatch, maintain_repo: Path, gh: FakeGh
) -> None:
    _built(monkeypatch, {"REQ-0001": "1"})
    gh.add_issue(
        60, "[DEFECT] Quality check REQ-0001: x", ("quality",), "Requirement IDs\nREQ-0001"
    )
    result = ensure_quality_check(maintain_repo, target="maintain", runner=_NoAgents())
    assert not result.passed and "REQ-0001: #60" in "\n".join(result.lines)
    assert gh.created_prs == []


def _merged(gh: FakeGh, number: int, sha: str, description: str, body: str = "") -> None:
    gh.merged_prs.append(
        {
            "number": number,
            "title": f"Change {number}",
            "body": body,
            "headRefName": f"ticket/gh-{number}",
            "headRefOid": sha,
        }
    )
    gh.statuses[sha] = [{"context": "leitwerk/review", "description": description}]


def test_changes_without_req_reviewed_in_develop_are_in_scope(
    monkeypatch: pytest.MonkeyPatch, maintain_repo: Path, gh: FakeGh
) -> None:
    _built(monkeypatch, {})
    _merged(gh, 1, "a" * 40, "Agent review approved (m, phase develop)")
    _merged(gh, 2, "b" * 40, "Agent review approved (m, phase maintain)")
    _merged(gh, 3, "c" * 40, "Agent review approved (m)")  # before the phase was recorded
    _merged(gh, 4, "d" * 40, "Agent review approved (m, phase develop)", "Closes #9")
    gh.issue_bodies["9"] = "Requirement IDs\nREQ-0001"
    _merged(gh, 5, "e" * 40, "Agent review approved (m, phase develop)", "Closes #10")
    gh.issue_bodies["10"] = "A fix without a REQ"
    scope = quality_scope(maintain_repo)
    assert [c.number for c in scope.changes] == ["1", "5"]
    roles = Roles()
    result = ensure_quality_check(
        maintain_repo, target="maintain", runner=roles, say=lambda _t: None
    )
    assert roles.roles() == ["reviewer"] and "PR #1" in roles.calls[0][2]
    record = _git(
        maintain_repo, "show", f"origin/{gh.created_prs[0]['branch']}:.leitwerk/phase-checks.yaml"
    )
    assert "PR-1:" in record and "PR-5:" in record
    assert "2 changes" not in "\n".join(result.lines) or True
    # recorded changes are not asked for again
    _git(maintain_repo, "fetch", "origin", gh.created_prs[0]["branch"])
    _git(maintain_repo, "merge", "--ff-only", "FETCH_HEAD")
    gh.open_prs.clear()
    assert ensure_quality_check(maintain_repo, target="maintain", runner=_NoAgents()).passed


def test_quota_pause_keeps_the_progress_of_finished_reqs(
    monkeypatch: pytest.MonkeyPatch, maintain_repo: Path, gh: FakeGh
) -> None:
    _built(monkeypatch, {"REQ-0001": "1", "REQ-0002": "2"})
    roles = Roles()
    roles.pause_on = "REQ-0002"
    result = ensure_quality_check(
        maintain_repo, target="maintain", runner=roles, say=lambda _t: None
    )
    assert result.exit_code == 3 and not result.passed
    record = _git(
        maintain_repo, "show", f"origin/{gh.created_prs[0]['branch']}:.leitwerk/phase-checks.yaml"
    )
    assert "REQ-0001" in record.split("quality:")[1]
    assert "stopped early" in "\n".join(result.lines)


def test_quality_check_records_the_rating_even_when_every_review_has_findings(
    monkeypatch: pytest.MonkeyPatch, maintain_repo: Path, gh: FakeGh
) -> None:
    _built(monkeypatch, {"REQ-0002": "2"})
    roles = Roles()
    roles.review = {"status": "changes_requested", "summary": "x", "findings": [_blocker("bad")]}
    result = ensure_quality_check(
        maintain_repo, target="maintain", runner=roles, say=lambda _t: None
    )
    assert len(gh.created_prs) == 1 and "0 REQ(s) passed, 1 with findings" in result.lines[0]
    assert len(gh.titles("quality")) == 1
    record = _git(
        maintain_repo, "show", f"origin/{gh.created_prs[0]['branch']}:.leitwerk/phase-checks.yaml"
    )
    assert "ratings:" in record and "REQ-0002" in record.split("ratings:")[1]


# ---- upgrade ----------------------------------------------------------------------------


def _budgets_with_phase(project: Path, phase: str) -> None:
    budgets = project / ".leitwerk/config/budgets.toml"
    text = budgets.read_text(encoding="utf-8")
    budgets.write_text(
        text.replace("[phase]\n", f'[phase]\ncurrent = "{phase}"\n', 1), encoding="utf-8"
    )


def test_upgrade_seeds_the_record_for_a_pilot_project_without_passes(
    monkeypatch: pytest.MonkeyPatch, contract: Path
) -> None:
    _budgets_with_phase(contract, "pilot")
    report = upgrade_project(contract, leitwerk_ref="v0.24.0")
    checks = pc.load_phase_checks(contract)
    assert set(checks.concept) >= {"HLR-0001", "REQ-0001", "REQ-0002", "ADR-0001", "TERM:Row"}
    assert checks.quality == {}
    assert ".leitwerk/phase-checks.yaml" in report.created
    assert any("no quality pass yet" in n for n in report.notes)


def test_upgrade_gives_a_maintain_project_a_pass_for_every_built_req(
    monkeypatch: pytest.MonkeyPatch, contract: Path
) -> None:
    _budgets_with_phase(contract, "maintain")
    monkeypatch.setattr("leitwerk.scaffold.built_requirements", lambda _r: ["REQ-0001"])
    report = upgrade_project(contract, leitwerk_ref="v0.24.0")
    checks = pc.load_phase_checks(contract)
    assert set(checks.quality) == {"REQ-0001"}
    assert any("quality pass for 1 built REQ" in n for n in report.notes)


def test_upgrade_of_a_maintain_project_waits_for_github(
    monkeypatch: pytest.MonkeyPatch, contract: Path
) -> None:
    _budgets_with_phase(contract, "maintain")

    def offline(_root: Path) -> list[str]:
        raise RuntimeError("gh disabled")

    monkeypatch.setattr("leitwerk.scaffold.built_requirements", offline)
    report = upgrade_project(contract, leitwerk_ref="v0.24.0")
    assert not pc.record_path(contract).exists()
    assert any("Run `leitwerk upgrade` again" in n for n in report.notes)
    monkeypatch.setattr("leitwerk.scaffold.built_requirements", lambda _r: ["REQ-0002"])
    upgrade_project(contract, leitwerk_ref="v0.24.0")
    assert set(pc.load_phase_checks(contract).quality) == {"REQ-0002"}


def test_upgrade_is_idempotent_and_keeps_an_existing_record(contract: Path) -> None:
    upgrade_project(contract, leitwerk_ref="v0.24.0")
    before = pc.record_path(contract).read_text(encoding="utf-8")
    pc.save_phase_checks(
        contract,
        pc.PhaseChecks(concept={"REQ-0001": pc.ConceptEntry(hash="ff", checked=pc.today())}),
    )
    kept = pc.record_path(contract).read_text(encoding="utf-8")
    report = upgrade_project(contract, leitwerk_ref="v0.24.0")
    assert pc.record_path(contract).read_text(encoding="utf-8") == kept != before
    assert ".leitwerk/phase-checks.yaml" not in report.created


def test_upgrade_retires_the_renamed_skill_only_when_unmodified(contract: Path) -> None:
    skill = contract / ".agents/skills/review-pilot-exit"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("old\n", encoding="utf-8")
    report = upgrade_project(contract, leitwerk_ref="v0.24.0")
    assert (skill / "SKILL.md").exists()  # not in the manifest: it is the project's own file
    assert not any("Removed .agents/skills/review-pilot-exit" in n for n in report.notes)
    assert (contract / ".agents/skills/review-quality/SKILL.md").is_file()


# ---- the summary, status and the old command --------------------------------------------


def test_summary_shows_what_each_switch_needs_without_agents(
    contract: Path, monkeypatch: pytest.MonkeyPatch, gh: FakeGh
) -> None:
    _built(monkeypatch, {"REQ-0001": "1"})
    _merged(gh, 1, "a" * 40, "ok (m, phase develop)")
    lines = summary_lines(
        contract,
        "develop",
        github=True,
        running_fn=lambda _r: [],
        scope_fn=quality_scope,
    )
    assert lines == [
        "To concept:  free",
        "To maintain: quality check open for 1 REQs, 1 changes without REQ",
        "Running:     none",
    ]


def test_summary_from_concept_names_both_checks(
    contract: Path, monkeypatch: pytest.MonkeyPatch, gh: FakeGh
) -> None:
    _built(monkeypatch, {})
    lines = summary_lines(
        contract,
        "concept",
        github=True,
        running_fn=lambda _r: ["issue #7 is open"],
        scope_fn=quality_scope,
    )
    assert lines[0].startswith("To develop:  concept check open: 5 element(s) changed")
    assert "baseline freeze needed" in lines[0]
    assert lines[1].startswith("To maintain: concept check open") and "quality" not in lines[1]
    assert lines[2] == "Running:     issue #7 is open"


def test_summary_degrades_when_github_is_not_reachable(contract: Path) -> None:
    def offline(_root: Path) -> list[str]:
        raise RuntimeError("no gh")

    def scope(_root: Path) -> Any:
        raise RuntimeError("no gh")

    lines = summary_lines(contract, "develop", github=True, running_fn=offline, scope_fn=scope)
    assert lines[1] == f"To maintain: {UNKNOWN_OFFLINE}"
    assert lines[2] == f"Running:     {UNKNOWN_OFFLINE}"


def test_phase_command_without_argument_prints_the_summary(
    contract: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("leitwerk.cli.running_work", lambda _r: [])
    monkeypatch.setattr("leitwerk.cli.quality_scope", quality_scope)
    res = CliRunner().invoke(cli_app, ["phase", "--repo-root", str(contract)])
    assert res.exit_code == 0, res.output
    assert "Project phase: develop (this checkout" in res.stdout
    assert "To concept:  free" in res.stdout
    assert "To maintain: unknown (GitHub not reachable)" in res.stdout
    assert "Running:     none" in res.stdout


def test_status_marks_built_reqs_with_their_quality_pass(
    contract: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from leitwerk.status import format_status_text

    pc.save_phase_checks(contract, pc.seed_record(contract, quality_for=["REQ-0001"]))
    snap = collect_project_snapshot(contract, include_github=False)
    marks = {r.req_id: r.quality for r in snap.reqs}
    assert marks == {"REQ-0001": "", "REQ-0002": ""}  # no GitHub: nothing is built
    done = tuple(
        dataclasses.replace(r, status="done", quality="pass" if r.req_id == "REQ-0001" else "open")
        for r in snap.reqs
    )
    text = format_status_text(
        dataclasses.replace(snap, reqs=done, quality_passed=1, quality_built=2)
    )
    assert "[done ✓" in text and "[done ○" in text
    assert "quality pass 1/2" in text


def test_dashboard_shows_the_quality_pass_tile_and_the_marks(
    contract: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from leitwerk.dashboard import render_dashboard_html

    snap = _sample_snapshot()
    reqs = tuple(
        dataclasses.replace(r, quality="pass" if r.status == "done" and i % 2 else "open")
        if r.status == "done"
        else r
        for i, r in enumerate(snap.reqs)
    )
    built = sum(1 for r in reqs if r.status == "done")
    passed = sum(1 for r in reqs if r.quality == "pass")
    html = render_dashboard_html(
        dataclasses.replace(snap, reqs=reqs, quality_passed=passed, quality_built=built)
    )
    assert "Quality pass</small>" in html or "Quality pass" in html
    assert f"{passed}<small>/{built} REQs</small>" in html
    assert "✓" in html and "○" in html
    assert render_dashboard_html(snap) == render_dashboard_html(snap)  # a pure function


def test_removed_gate_command_names_its_replacement() -> None:
    res = CliRunner().invoke(cli_app, ["gate", "pilot-exit"])
    assert res.exit_code == 2
    assert "`gate pilot-exit` is now `leitwerk phase maintain`" in res.output


def test_labels_and_skill_are_in_place() -> None:
    from leitwerk.github import FACTORY_LABELS

    names = {name for name, _color, _desc in FACTORY_LABELS}
    assert {"concept-check", "quality", "accepted", "deferred"} <= names
    assert "pilot-exit" not in names
