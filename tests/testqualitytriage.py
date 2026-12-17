"""Quality check triage: evidence, test maturity rating in batches, and what a rating decides."""
# ruff: noqa: F811

from __future__ import annotations

import datetime as dt
import itertools
import subprocess
from pathlib import Path

import pytest
from testleitwerk import (  # noqa: F401  (autouse fixtures keep gh and the cache offline)
    _patch_ticket_github,
    demo_project,
    isolate_leitwerk_cache,
    no_network_gh,
    no_shell_model_profile,
)
from testphasechecks import (  # noqa: F401
    FakeGh,
    Roles,
    _built,
    _git,
    contract,
    gh,
    maintain_repo,
)

from leitwerk import phasechecks as pc
from leitwerk.models import PhaseConfig
from leitwerk.phasesummary import summary_lines
from leitwerk.qualitycheck import ensure_quality_check, quality_scope
from leitwerk.qualityrating import collect_evidence, excerpt


@pytest.fixture(autouse=True)
def distinct_branch_names(monkeypatch: pytest.MonkeyPatch) -> None:
    """Check branches are named by the second: two runs in one test need two names."""
    ticks = itertools.count()

    class Clock:
        @staticmethod
        def now() -> dt.datetime:
            return dt.datetime(2026, 12, 17, 23, 0, 0) + dt.timedelta(seconds=next(ticks))

    monkeypatch.setattr("leitwerk.checkflow.datetime", Clock)


def _say(_text: str) -> None:
    return None


def _run(repo: Path, roles: Roles) -> list[str]:
    return ensure_quality_check(repo, target="maintain", runner=roles, say=_say).lines


def _many_reqs(repo: Path, count: int) -> list[str]:
    """Replace the contract by `count` REQs, record and push it (a new maintain baseline)."""
    ids = [f"REQ-{n:04d}" for n in range(1, count + 1)]
    rows = "".join(
        f"  - id: {rid}\n    parent_id: HLR-0001\n    title: Thing {rid}\n"
        f"    statement: The tool does {rid}.\n    verification: component\n"
        f"    criterion: Thing {rid} works.\n"
        for rid in ids
    )
    (repo / "specs/requirements.yaml").write_text(f"requirements:\n{rows}", encoding="utf-8")
    pc.save_phase_checks(repo, pc.seed_record(repo))
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "many", "--no-gpg-sign")
    _git(repo, "push", "origin", "main")
    return ids


def _record_on_branch(repo: Path, gh: FakeGh) -> str:
    return _git(repo, "show", f"origin/{gh.created_prs[-1]['branch']}:.leitwerk/phase-checks.yaml")


def _merge_record(repo: Path, gh: FakeGh) -> None:
    branch = gh.created_prs[-1]["branch"]
    _git(repo, "fetch", "origin", branch)
    _git(repo, "merge", "--ff-only", "FETCH_HEAD")
    _git(repo, "push", "origin", "main")
    gh.open_prs.clear()


def _holdout_branch(repo: Path, manifest: str) -> None:
    done = subprocess.run(
        ["git", "-C", str(repo), "hash-object", "-w", "--stdin"],
        input=manifest,
        capture_output=True,
        text=True,
        check=True,
    )
    tree = subprocess.run(
        ["git", "-C", str(repo), "mktree"],
        input=f"100644 blob {done.stdout.strip()}\tmanifest.yaml\n",
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    commit = _git(repo, "commit-tree", tree, "-m", "holdout").strip()
    _git(repo, "update-ref", "refs/heads/holdout/main", commit)


def test_evidence_is_found_by_text_search_in_any_language(maintain_repo: Path) -> None:
    root = maintain_repo
    files = {
        "tests/component/load.sh": "# REQ-0001\nrun tool file.csv | grep rows\n",
        "tests/scenarios/acme/expected.txt": "REQ-0001 REQ-0002\nrows: 3\n",
        "implementation/src/main.c": "/* REQ-0001 */\n// shortcut: 10 rows, use a stream\nint x;\n",
        "implementation/src/other.c": "// shortcut: one thread, add a pool\nint y;\n",
        "implementation/unit/loader-test.rs": "// REQ-0001\nfn t() {}\n",
        "implementation/notes.md": "REQ-0002 is open\n",
    }
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    _holdout_branch(
        root,
        "tests:\n  - test_id: HO-1\n    req_ids: [REQ-0001]\n    description: holdout load\n",
    )
    _git(root, "add", "-A")
    _git(root, "commit", "-m", "tests", "--no-gpg-sign")
    found = collect_evidence(root, ["REQ-0001", "REQ-0002"], {"REQ-0002": ["#9"]})
    first, second = found["REQ-0001"], found["REQ-0002"]
    assert first.tests == [
        "implementation/unit/loader-test.rs",
        "tests/component/load.sh",
        "tests/scenarios/acme/expected.txt",
    ]
    assert first.sources == ["implementation/src/main.c"]
    assert first.holdout == ["HO-1"] and first.shortcuts == 1  # other.c names no REQ
    assert second.tests == ["tests/scenarios/acme/expected.txt"]
    assert second.deferred == ["#9"] and second.holdout == []
    assert found == collect_evidence(root, ["REQ-0001", "REQ-0002"], {"REQ-0002": ["#9"]})


def test_excerpt_cuts_deterministically_around_the_mentions() -> None:
    text = "\n".join(f"line {n}" for n in range(200)) + "\nREQ-0001\n"
    cut = excerpt(text, "REQ-0001", 80)
    assert cut == excerpt(text, "REQ-0001", 80) and "REQ-0001" in cut and len(cut) < 120
    assert excerpt("no tag here", "REQ-0001", 80) == ""


def test_45_reqs_are_rated_in_three_runs_of_20_20_and_5(
    monkeypatch: pytest.MonkeyPatch, maintain_repo: Path, gh: FakeGh
) -> None:
    ids = _many_reqs(maintain_repo, 45)
    _built(monkeypatch, {rid: str(n) for n, rid in enumerate(ids, 1)})
    roles = Roles()
    roles.rating = "sufficient"
    lines = _run(maintain_repo, roles)
    sizes = [
        prompt.count("\n## REQ-") + prompt.startswith("## REQ-") for prompt in roles.rating_calls
    ]
    assert sizes == [20, 20, 5]
    assert roles.calls == []  # all sufficient: no full check at all
    assert "45 REQ(s) passed" in lines[0]


def test_the_batch_size_is_configurable_and_old_configs_load() -> None:
    assert PhaseConfig().quality_batch_size == 20
    assert PhaseConfig.model_validate({"develop_review_rounds": 2}).quality_batch_size == 20
    assert PhaseConfig.model_validate({"quality_batch_size": 7}).quality_batch_size == 7


def test_sufficient_passes_without_a_full_check_and_keeps_the_reason(
    monkeypatch: pytest.MonkeyPatch, maintain_repo: Path, gh: FakeGh
) -> None:
    _built(monkeypatch, {"REQ-0001": "1", "REQ-0002": "2"})
    roles = Roles()
    roles.rating = "sufficient"
    lines = _run(maintain_repo, roles)
    assert roles.calls == [] and len(roles.rating_calls) == 1
    assert "2 REQ(s) passed" in lines[0] and "2 passed by rating" in "\n".join(lines)
    record = _record_on_branch(maintain_repo, gh)
    quality = record.split("quality:")[1].split("changes:")[0]
    assert "via: rating" in quality and 'reason: "REQ-0001 is judged."' in quality
    assert "rating: sufficient" in record.split("ratings:")[1]
    _merge_record(maintain_repo, gh)
    loaded = pc.load_phase_checks(maintain_repo)
    hashes = pc.element_hashes(maintain_repo)
    assert (
        pc.quality_valid(loaded, hashes, "REQ-0001") and loaded.quality["REQ-0001"].via == "rating"
    )


def test_gaps_get_the_full_check_with_the_missing_cases_in_the_prompts(
    monkeypatch: pytest.MonkeyPatch, maintain_repo: Path, gh: FakeGh
) -> None:
    _built(monkeypatch, {"REQ-0001": "1", "REQ-0002": "2"})
    roles = Roles()
    roles.ratings = {"REQ-0001": "sufficient", "REQ-0002": "gaps"}
    roles.missing = {"REQ-0002": ["Given an empty file, when loaded, then it says so"]}
    _run(maintain_repo, roles)
    assert roles.roles() == ["reviewer", "component-test-author"]
    review, tests = roles.calls[0][2], roles.calls[1][2]
    assert "REQ-0002" in review and "REQ-0001" not in review.split("Host evidence")[0]
    for prompt in (review, tests):
        assert "Given an empty file, when loaded, then it says so" in prompt
    quality = _record_on_branch(maintain_repo, gh).split("quality:")[1].split("changes:")[0]
    assert "REQ-0001" in quality and "REQ-0002" in quality  # a clean full review passes too
    assert (
        "via: rating" in quality.split("REQ-0002")[0] and "via" not in quality.split("REQ-0002")[1]
    )


def test_an_open_deferred_issue_blocks_the_pass_even_when_sufficient(
    monkeypatch: pytest.MonkeyPatch, maintain_repo: Path, gh: FakeGh
) -> None:
    _built(monkeypatch, {"REQ-0001": "1"})
    gh.add_issue(50, "[DEFECT] Slice #1 follow-ups: a", ("deferred",))
    roles = Roles()
    roles.rating = "sufficient"
    lines = _run(maintain_repo, roles)
    assert roles.calls == [] and "REQ-0001: #50" in "\n".join(lines)
    record = _record_on_branch(maintain_repo, gh)
    assert "rating: sufficient" in record and "deferred: 1" in record
    assert "REQ-0001" not in record.split("quality:")[1].split("changes:")[0]
    # once the issue is accepted, the recorded rating passes the REQ without another agent run
    _merge_record(maintain_repo, gh)
    gh.issues[0]["labels"].append({"name": "accepted"})
    again = Roles()
    _run(maintain_repo, again)
    assert again.rating_calls == [] and again.calls == []
    assert (
        "REQ-0001" in _record_on_branch(maintain_repo, gh).split("quality:")[1].split("changes:")[0]
    )


def test_a_rerun_rates_only_what_is_open(
    monkeypatch: pytest.MonkeyPatch, maintain_repo: Path, gh: FakeGh
) -> None:
    _built(monkeypatch, {"REQ-0001": "1", "REQ-0002": "2"})
    first = Roles()
    first.ratings = {"REQ-0001": "sufficient", "REQ-0002": "none"}
    first.review = {"status": "changes_requested", "summary": "x", "findings": []}
    _run(maintain_repo, first)
    assert len(first.rating_calls) == 1
    _merge_record(maintain_repo, gh)
    second = Roles()
    _run(maintain_repo, second)
    assert second.rating_calls == []  # REQ-0002 keeps its recorded rating "none"
    # a text change of the REQ voids its rating
    spec = maintain_repo / "specs/requirements.yaml"
    spec.write_text(spec.read_text(encoding="utf-8").replace("bad lines", "bad rows"), "utf-8")
    _git(maintain_repo, "commit", "-am", "reword", "--no-gpg-sign")
    _git(maintain_repo, "push", "origin", "main")
    third = Roles()
    _run(maintain_repo, third)
    assert len(third.rating_calls) == 1 and "REQ-0002" in third.rating_calls[0]
    assert "REQ-0001" not in third.rating_calls[0]


def test_a_quota_pause_keeps_the_finished_batches(
    monkeypatch: pytest.MonkeyPatch, maintain_repo: Path, gh: FakeGh
) -> None:
    ids = _many_reqs(maintain_repo, 45)
    _built(monkeypatch, {rid: str(n) for n, rid in enumerate(ids, 1)})
    roles = Roles()
    roles.rating = "sufficient"
    roles.pause_rating_after = 1
    result = ensure_quality_check(maintain_repo, target="maintain", runner=roles, say=_say)
    assert result.exit_code == 3 and "stopped early" in "\n".join(result.lines)
    assert roles.calls == []
    record = _record_on_branch(maintain_repo, gh)
    assert record.count("rating: sufficient") == 20
    assert record.split("quality:")[1].split("changes:")[0].count("via: rating") == 20
    _merge_record(maintain_repo, gh)
    rest = Roles()
    rest.rating = "sufficient"
    _run(maintain_repo, rest)
    assert [p.count("\n## REQ-") + p.startswith("## REQ-") for p in rest.rating_calls] == [20, 5]


def test_a_req_the_answer_leaves_out_gets_the_full_check_and_no_rating(
    monkeypatch: pytest.MonkeyPatch, maintain_repo: Path, gh: FakeGh
) -> None:
    _built(monkeypatch, {"REQ-0001": "1"})

    class Silent(Roles):
        def _rate(self, prompt: str) -> dict[str, object]:
            return {"status": "ok", "summary": "nothing", "ratings": []}

    roles = Silent()
    _run(maintain_repo, roles)
    assert roles.roles() == ["reviewer", "component-test-author"]
    assert "ratings:" not in _record_on_branch(maintain_repo, gh)


def test_the_summary_shows_the_rating_split(
    monkeypatch: pytest.MonkeyPatch, maintain_repo: Path, gh: FakeGh
) -> None:
    ids = _many_reqs(maintain_repo, 6)
    _built(monkeypatch, {rid: str(n) for n, rid in enumerate(ids, 1)})

    def texts() -> str:
        return "\n".join(
            summary_lines(
                maintain_repo,
                "develop",
                github=True,
                running_fn=lambda _r: [],
                scope_fn=quality_scope,
            )
        )

    assert "quality check open for 6 REQs, 0 changes without REQ" in texts()
    checks = pc.load_phase_checks(maintain_repo)
    hashes = pc.element_hashes(maintain_repo)
    for rid, rating in zip(ids, ["sufficient", "sufficient", "gaps", "none", "none"], strict=False):
        checks.ratings[rid] = pc.RatingEntry(hash=hashes[rid], rating=rating)
    pc.save_phase_checks(maintain_repo, checks)
    assert (
        "quality check open for 6 REQs (rated: 2 sufficient, 1 gaps, 2 none, 1 not rated; "
        "3 need a full check), 0 changes without REQ"
    ) in texts()


def test_a_ticket_in_develop_voids_the_rating_of_its_reqs(maintain_repo: Path) -> None:
    checks = pc.load_phase_checks(maintain_repo)
    hashes = pc.element_hashes(maintain_repo)
    checks.ratings["REQ-0001"] = pc.RatingEntry(hash=hashes["REQ-0001"], rating="sufficient")
    pc.grant_pass(checks, hashes, "REQ-0001", via="rating", reason="ok")
    pc.save_phase_checks(maintain_repo, checks)
    assert pc.record_ticket_phase(maintain_repo, ["REQ-0001"], "develop", quality_ticket=False)
    after = pc.load_phase_checks(maintain_repo)
    assert after.ratings == {} and after.quality == {}


def test_a_record_without_ratings_keeps_its_text(maintain_repo: Path) -> None:
    text = pc.record_path(maintain_repo).read_text(encoding="utf-8")
    assert "ratings" not in text
    checks = pc.load_phase_checks(maintain_repo)
    assert pc.render_phase_checks(checks) == text
