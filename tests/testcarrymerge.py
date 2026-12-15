from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from leitwerk import mergegate
from leitwerk.cli import app
from leitwerk.github import GhResult

APPROVED = "Agent review approved (a/b)"


def git(root: Path, *args: str, check: bool = True) -> str:
    proc = subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-C", str(root), *args],
        capture_output=True,
        text=True,
        check=check,
    )
    return proc.stdout.strip()


def commit(root: Path, name: str, text: str, message: str) -> str:
    (root / name).write_text(text, encoding="utf-8")
    git(root, "add", "-A")
    git(root, "commit", "-qm", message)
    return git(root, "rev-parse", "HEAD")


class StatusApi:
    """Mock of the commit status API: sha -> (state, description, target_url)."""

    def __init__(self) -> None:
        self.statuses: dict[str, tuple[str, str, str]] = {}
        self.posted: list[tuple[str, str, str, str]] = []

    def __call__(self, args: list[str], cwd: Path, *, input_text: str | None = None) -> GhResult:
        if args[:3] == ["api", "--method", "POST"]:
            sha = args[3].rsplit("/", 1)[1]
            fields = dict(a.split("=", 1) for a in args if "=" in a)
            self.posted.append(
                (sha, fields["state"], fields["description"], fields.get("target_url", ""))
            )
            return GhResult(True, "{}", "")
        sha = args[1].split("/")[-2]
        found = self.statuses.get(sha)
        body: dict[str, list[dict[str, str]]] = {"statuses": []}
        if found:
            body = {
                "statuses": [
                    {
                        "context": "leitwerk/review",
                        "state": found[0],
                        "description": found[1],
                        "target_url": found[2],
                    }
                ]
            }
        return GhResult(True, json.dumps(body), "")


@pytest.fixture
def api(monkeypatch: pytest.MonkeyPatch) -> StatusApi:
    fake = StatusApi()
    monkeypatch.setattr(mergegate, "_run_gh", fake)
    return fake


class Repo:
    def __init__(self, root: Path) -> None:
        self.root = root
        git(root, "init", "-q", "-b", "main")
        self.root_commit = commit(root, "base.txt", "1\n2\n3\n", "base")
        git(root, "checkout", "-q", "-b", "feat")
        self.feat = commit(root, "feature.txt", "work\n", "feature")
        git(root, "checkout", "-q", "main")
        self.main = commit(root, "other.txt", "main change\n", "main moves")
        git(root, "checkout", "-q", "feat")

    def merge_main(self) -> str:
        git(self.root, "merge", "-q", "--no-ff", "-m", "Merge main", "main")
        return git(self.root, "rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path: Path) -> Repo:
    return Repo(tmp_path)


def test_clean_merge_carries_the_approval(repo: Repo, api: StatusApi) -> None:
    api.statuses[repo.feat] = ("success", APPROVED, "https://ci/run/1")
    head = repo.merge_main()
    assert mergegate.carry_over_merge_review(repo.root, repo.main, head) == "carried"
    sha, state, description, url = api.posted[0]
    assert (sha, state) == (head, "success")
    assert description == f"Approval carried over from {repo.feat[:7]}: clean merge of base"
    assert url == "https://ci/run/1"


def test_chain_of_carried_statuses_goes_back_to_the_real_approval(
    repo: Repo, api: StatusApi
) -> None:
    api.statuses[repo.feat] = ("success", APPROVED, "")
    first = repo.merge_main()
    api.statuses[first] = ("success", f"Approval carried over from {repo.feat[:7]}: x", "")
    git(repo.root, "checkout", "-q", "main")
    main2 = commit(repo.root, "more.txt", "m\n", "main again")
    git(repo.root, "checkout", "-q", "feat")
    git(repo.root, "merge", "-q", "--no-ff", "-m", "Merge main again", "main")
    head = git(repo.root, "rev-parse", "HEAD")
    assert mergegate.carry_over_merge_review(repo.root, main2, head) == "carried"


@pytest.mark.parametrize(
    "status",
    [
        None,
        ("failure", APPROVED, ""),
        ("pending", "Agent review running", ""),
        ("success", "something unrelated", ""),
    ],
)
def test_first_parent_without_real_approval_is_not_carried(
    repo: Repo, api: StatusApi, status: tuple[str, str, str] | None
) -> None:
    if status:
        api.statuses[repo.feat] = status
    head = repo.merge_main()
    assert mergegate.carry_over_merge_review(repo.root, repo.main, head).startswith("not carried")
    assert api.posted == []


def test_carried_chain_ending_in_a_non_approval_is_not_carried(repo: Repo, api: StatusApi) -> None:
    api.statuses[repo.feat] = ("failure", "Agent review requested changes", "")
    first = repo.merge_main()
    api.statuses[first] = ("success", f"carried over from {repo.feat[:7]}: x", "")
    git(repo.root, "checkout", "-q", "main")
    main2 = commit(repo.root, "more.txt", "m\n", "main again")
    git(repo.root, "checkout", "-q", "feat")
    git(repo.root, "merge", "-q", "--no-ff", "-m", "again", "main")
    head = git(repo.root, "rev-parse", "HEAD")
    assert mergegate.carry_over_merge_review(repo.root, main2, head).startswith("not carried")


def test_extra_change_in_the_merge_is_not_carried(repo: Repo, api: StatusApi) -> None:
    api.statuses[repo.feat] = ("success", APPROVED, "")
    git(repo.root, "merge", "-q", "--no-ff", "--no-commit", "main")
    (repo.root / "sneaky.txt").write_text("not from main\n", encoding="utf-8")
    git(repo.root, "add", "-A")
    git(repo.root, "commit", "-qm", "Merge main with a twist")
    head = git(repo.root, "rev-parse", "HEAD")
    result = mergegate.carry_over_merge_review(repo.root, repo.main, head)
    assert result == "not carried: head holds more than a clean merge"
    assert api.posted == []


def test_conflicting_merge_is_not_carried(tmp_path: Path, api: StatusApi) -> None:
    git(tmp_path, "init", "-q", "-b", "main")
    commit(tmp_path, "f.txt", "a\n", "base")
    git(tmp_path, "checkout", "-q", "-b", "feat")
    feat = commit(tmp_path, "f.txt", "feature\n", "feat edit")
    git(tmp_path, "checkout", "-q", "main")
    main = commit(tmp_path, "f.txt", "main\n", "main edit")
    git(tmp_path, "checkout", "-q", "feat")
    git(tmp_path, "merge", "--no-commit", "main", check=False)  # conflicts on purpose
    (tmp_path / "f.txt").write_text("feature\n", encoding="utf-8")  # hand-resolved
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-qm", "resolve")
    head = git(tmp_path, "rev-parse", "HEAD")
    api.statuses[feat] = ("success", APPROVED, "")
    assert not mergegate.is_clean_merge_of(tmp_path, head, feat, main)
    assert mergegate.carry_over_merge_review(tmp_path, main, head).startswith("not carried")


def test_second_parent_outside_base_is_not_carried(repo: Repo, api: StatusApi) -> None:
    api.statuses[repo.feat] = ("success", APPROVED, "")
    head = repo.merge_main()
    result = mergegate.carry_over_merge_review(repo.root, repo.root_commit, head)
    assert result == "not carried: second parent is not part of the base branch"


def test_plain_commit_and_existing_status_are_left_alone(repo: Repo, api: StatusApi) -> None:
    api.statuses[repo.feat] = ("success", APPROVED, "")
    plain = commit(repo.root, "x.txt", "x\n", "more work")
    assert "two parents" in mergegate.carry_over_merge_review(repo.root, repo.main, plain)
    head = repo.merge_main()
    api.statuses[head] = ("failure", "Agent review halted", "")
    assert mergegate.carry_over_merge_review(repo.root, repo.main, head).startswith("kept")
    assert api.posted == []


def test_cli_carry_merge_runs_before_patch_id_fallback(
    repo: Repo, api: StatusApi, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(mergegate, "review_required", lambda *_a: True)
    monkeypatch.setattr("leitwerk.cli.blind_test_blocker", lambda *_a, **_kw: "")
    api.statuses[repo.feat] = ("success", APPROVED, "")
    head = repo.merge_main()
    result = CliRunner().invoke(
        app,
        [
            "review-status", "--skip-unreviewed", "--carry-merge", "--base", repo.main,
            "--head", head, "--pr", "7", "--repo-root", str(repo.root),
        ],
    )  # fmt: skip
    assert result.exit_code == 0, result.output
    assert result.output.split()[-1] == "carried"
