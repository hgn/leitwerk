"""GitHub merge gate: the leitwerk/review commit status and default branch protection.

The host holds the GitHub token; agents never set statuses. Every gh failure here degrades to a
warning or a plain result, never to a failed review.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TypedDict

from leitwerk.config import factory_state_dir, load_budgets_config, load_role_cards
from leitwerk.github import GhResult, _run_gh, update_pr_body
from leitwerk.testfirst import closing_issue, pr_blocker
from leitwerk.validate import is_path_allowed_for_role

REVIEW_CONTEXT = "leitwerk/review"
NO_REVIEW_NEEDED = "No implementation change, agent review not required"
_MAX_DESCRIPTION = 140
_REVIEWED_PREFIXES = ("implementation", "tests/component", "tests/scenarios")


def _warn(message: str) -> None:
    print(f"WARNING: {message}", file=sys.stderr)


def _git(root: Path, args: list[str]) -> str | None:
    proc = subprocess.run(
        ["git", "-C", str(root), *args],
        capture_output=True,
        text=True,
        check=False,
        env={**os.environ, "LC_ALL": "C"},
    )
    return proc.stdout.strip() if proc.returncode == 0 else None


def head_sha(root: Path) -> str | None:
    return _git(root, ["rev-parse", "HEAD"])


def set_commit_status(
    root: Path, sha: str, state: str, description: str, target_url: str | None = None
) -> GhResult:
    link = ["-f", f"target_url={target_url}"] if target_url else []
    return _run_gh(
        [
            "api",
            "--method",
            "POST",
            f"repos/{{owner}}/{{repo}}/statuses/{sha}",
            "-f",
            f"state={state}",
            "-f",
            f"context={REVIEW_CONTEXT}",
            "-f",
            f"description={description[:_MAX_DESCRIPTION]}",
            *link,
        ],
        cwd=root,
    )


class OpenReviewPR(TypedDict):
    url: str
    headRefOid: str


def open_review_pr(root: Path, branch: str) -> OpenReviewPR | None:
    res = _run_gh(
        ["pr", "list", "--head", branch, "--state", "open", "--json", "url,headRefOid"],
        cwd=root,
    )
    if not res.ok:
        _warn(f"gh pr list failed: {res.stderr.strip()}")
        return None
    prs: list[OpenReviewPR] = json.loads(res.stdout or "[]")
    return prs[0] if prs else None


def _post(root: Path, sha: str, state: str, description: str) -> None:
    res = set_commit_status(root, sha, state, description)
    if not res.ok:
        _warn(f"could not set {REVIEW_CONTEXT}={state} on {sha[:12]}: {res.stderr.strip()}")


class ReviewGate:
    """Publishes the review outcome as a commit status on the commit that was reviewed."""

    def __init__(
        self, root: Path, model: str, sha: str | None, branch: str | None, phase: str = ""
    ) -> None:
        self.root = root
        self.model = model
        self.sha = sha
        self.branch = branch
        # The phase the PR is reviewed in is recorded in every verdict description.
        self.phase = phase

    @property
    def _who(self) -> str:
        return f"{self.model}, phase {self.phase}" if self.phase else self.model

    @classmethod
    def start(
        cls, root: Path, model: str, *, branch: str | None = None, phase: str = ""
    ) -> ReviewGate:
        branch = branch or _git(root, ["rev-parse", "--abbrev-ref", "HEAD"])
        gate = cls(root, model, head_sha(root), branch, phase)
        try:
            gate._start()
        except (OSError, ValueError) as exc:
            _warn(f"{REVIEW_CONTEXT} not updated: {exc}")
            gate.sha = None
        return gate

    def _dirty(self) -> bool:
        return bool(_git(self.root, ["status", "--porcelain", "--untracked-files=no"]))

    def _start(self) -> None:
        if self.sha is None or self.branch is None or self.branch == "HEAD":
            self.sha = None
            _warn(f"{REVIEW_CONTEXT} not set: no branch checked out")
            return
        if self._dirty():
            # The review sees uncommitted files, so HEAD would not be the reviewed commit.
            self.sha = None
            _warn(f"{REVIEW_CONTEXT} not set: working tree has uncommitted changes")
            return
        if open_review_pr(self.root, self.branch) is None:
            _warn(f"{REVIEW_CONTEXT} pending not set: no open pull request for {self.branch}")
            return
        _post(self.root, self.sha, "pending", "Agent review running")

    def fail(self, reason: str) -> None:
        line = (reason.splitlines() or ["unknown error"])[0]
        self._publish("failure", f"Agent review failed ({self._who}): {line}")

    def finish(self, payload: dict[str, object], blocker: str = "") -> None:
        """Publish the verdict; a merge-gate `blocker` turns an approval into a failure."""
        status = str(payload.get("status", "error"))
        approved = (
            status == "ok"
            and payload.get("stage1_spec_ok") is True
            and payload.get("stage2_quality_ok") is True
        )
        if approved and blocker:
            self._publish("failure", blocker)
        elif approved:
            self._publish("success", f"Agent review approved ({self._who})")
        elif status == "halt":
            self._publish("failure", f"Agent review halted ({self._who})")
        else:
            self._publish("failure", f"Agent review requested changes ({self._who})")

    def _publish(self, state: str, description: str) -> None:
        if self.sha is None or self.branch is None:
            return
        try:
            now = head_sha(self.root)
            if now != self.sha:
                _warn(f"HEAD moved during the review; status goes to reviewed {self.sha[:12]}")
            if open_review_pr(self.root, self.branch) is None:
                _warn(f"{REVIEW_CONTEXT}={state} not set: no open pull request for {self.branch}")
                return
            _post(self.root, self.sha, state, description)
        except (OSError, ValueError) as exc:
            _warn(f"{REVIEW_CONTEXT} not updated: {exc}")


def blind_test_blocker(
    root: Path, *, issue: str | None = None, pr: str | None = None, base: str, head: str
) -> str:
    """Test-first merge gate: failure text, or "" when fine, not applicable or unreadable.

    The issue is given directly or read from the "Closes #N" line of the PR.
    """
    try:
        number = issue or closing_issue(fetch_pull_request(root, pr).body)
        return pr_blocker(root, number, base=base, head=head) if number else ""
    except (RuntimeError, OSError, ValueError, KeyError) as exc:
        _warn(f"test-first gate skipped: {exc}")
        return ""


def review_required(root: Path, changed_files: list[str]) -> bool:
    """True when the diff touches anything an agent review covers."""
    covered = _covered_paths(root)
    return any(is_path_allowed_for_role(rel, covered) for rel in changed_files)


def _covered_paths(root: Path) -> list[str]:
    covered = list(_REVIEWED_PREFIXES)
    cards = load_role_cards(root)
    if "implementer" in cards:
        covered.extend(cards["implementer"].mount_rw)
    return covered


def mark_review_not_required(root: Path, base: str, head: str) -> str:
    """PR gate step: set leitwerk/review to success when the diff needs no agent review."""
    diff = _git(root, ["diff", "--name-only", f"{base}...{head}"])
    if diff is None:
        msg = f"git diff {base}...{head} failed"
        raise RuntimeError(msg)
    changed = [line for line in diff.splitlines() if line]
    if review_required(root, changed):
        return "required"
    # An agent reviewed this commit anyway and refused it: that verdict outranks the exemption.
    current = _review_state(root, head)
    if current is not None and current[0] == "failure" and current[1].startswith("Agent review"):
        return "refused"
    res = set_commit_status(root, head, "success", NO_REVIEW_NEEDED)
    if not res.ok:
        msg = f"could not set {REVIEW_CONTEXT}: {res.stderr.strip()}"
        raise RuntimeError(msg)
    return "not-required"


def change_fingerprint(root: Path, base: str, sha: str, paths: list[str]) -> str | None:
    """Stable patch-id of the PR's own reviewable change at sha, or None if there is none.

    The diff starts at the merge base with base, so merging main into the branch does not
    change it. Only an identical own change gives an identical fingerprint.
    """
    mb = _git(root, ["merge-base", base, sha])
    if not mb:
        return None
    diff = subprocess.run(
        ["git", "-C", str(root), "diff", "--no-ext-diff", f"{mb}..{sha}", "--", *paths],
        capture_output=True,
        check=False,
        env={**os.environ, "LC_ALL": "C"},
    )
    if diff.returncode != 0 or not diff.stdout:
        return None
    pid = subprocess.run(
        ["git", "-C", str(root), "patch-id", "--stable"],
        input=diff.stdout,
        capture_output=True,
        check=False,
        env={**os.environ, "LC_ALL": "C"},
    )
    fields = pid.stdout.split()
    return fields[0].decode() if pid.returncode == 0 and fields else None


def _review_state(root: Path, sha: str) -> tuple[str, str] | None:
    """(state, description) of leitwerk/review on sha, None when the status is missing."""
    res = _run_gh(["api", f"repos/{{owner}}/{{repo}}/commits/{sha}/status"], cwd=root)
    if not res.ok:
        msg = f"could not read commit status of {sha[:12]}: {res.stderr.strip()}"
        raise RuntimeError(msg)
    for item in json.loads(res.stdout).get("statuses", []):
        if item.get("context") == REVIEW_CONTEXT:
            return str(item["state"]), str(item.get("description", ""))
    return None


def _pr_commits(root: Path, pr: str) -> list[str]:
    res = _run_gh(
        ["api", "--paginate", f"repos/{{owner}}/{{repo}}/pulls/{pr}/commits", "--jq", ".[].sha"],
        cwd=root,
    )
    if not res.ok:
        msg = f"could not list the commits of PR #{pr}: {res.stderr.strip()}"
        raise RuntimeError(msg)
    return res.stdout.split()


def carry_over_review(root: Path, base: str, head: str, pr: str) -> str:
    """Copy a success of leitwerk/review to head when the PR's own change is unchanged.

    Strict branch protection forces "update branch" merges of main into the PR. These give a
    new head without a status. The review covered the own change, and an equal patch-id proves
    that this change is the same. Returns "carried" or a reason why not.
    """
    if _review_state(root, head) is not None:
        return "kept: head already has a review status"
    reviewed = None
    for sha in reversed(_pr_commits(root, pr)):
        if sha == head:
            continue
        state = _review_state(root, sha)
        if state is not None and state[0] == "success":
            reviewed = sha
            break
    if reviewed is None:
        return "not carried: no earlier commit of the PR has a successful review"
    paths = _covered_paths(root)
    old = change_fingerprint(root, base, reviewed, paths)
    new = change_fingerprint(root, base, head, paths)
    if old is None or old != new:
        return f"not carried: own change differs from the reviewed {reviewed[:12]}"
    res = set_commit_status(
        root, head, "success", f"carried over from {reviewed[:7]}: own change unchanged"
    )
    if not res.ok:
        msg = f"could not set {REVIEW_CONTEXT}: {res.stderr.strip()}"
        raise RuntimeError(msg)
    return "carried"


# Descriptions of statuses that stand for a real approval. Carried-over statuses are followed
# back to one of these, so a chain never rests on a commit that was not approved.
_APPROVAL_PREFIXES = ("Agent review approved", "Human override", NO_REVIEW_NEEDED)
_CARRIED_FROM = re.compile(r"carried over from ([0-9a-f]{7,40})", re.IGNORECASE)
_MAX_CARRY_DEPTH = 25


def _review_status(root: Path, sha: str) -> dict[str, Any] | None:
    """The leitwerk/review status object of sha (state, description, target_url), or None."""
    res = _run_gh(["api", f"repos/{{owner}}/{{repo}}/commits/{sha}/status"], cwd=root)
    if not res.ok:
        msg = f"could not read commit status of {sha[:12]}: {res.stderr.strip()}"
        raise RuntimeError(msg)
    for item in json.loads(res.stdout).get("statuses", []):
        if item.get("context") == REVIEW_CONTEXT:
            found: dict[str, Any] = item
            return found
    return None


def _approval_origin(root: Path, sha: str, depth: int = _MAX_CARRY_DEPTH) -> dict[str, Any] | None:
    """The status of a real approval that the success on sha rests on, or None."""
    item = _review_status(root, sha)
    if item is None or item.get("state") != "success":
        return None
    description = str(item.get("description", ""))
    if description.startswith(_APPROVAL_PREFIXES):
        return item
    match = _CARRIED_FROM.search(description)
    if match is None or depth <= 0:
        return None
    full = _git(root, ["rev-parse", "--verify", "--quiet", f"{match.group(1)}^{{commit}}"])
    return _approval_origin(root, full, depth - 1) if full else None


def is_clean_merge_of(root: Path, head: str, first: str, second: str) -> bool:
    """True when head is exactly the conflict-free merge of its two parents, plus nothing.

    `git merge-tree --write-tree` redoes the merge without touching the work tree. A head tree
    that differs from the result holds an extra edit or a hand-resolved conflict.
    """
    proc = subprocess.run(
        ["git", "-C", str(root), "merge-tree", "--write-tree", first, second],
        capture_output=True,
        text=True,
        check=False,
        env={**os.environ, "LC_ALL": "C"},
    )
    if proc.returncode != 0 or not proc.stdout.strip():
        return False
    return proc.stdout.splitlines()[0].strip() == _git(root, ["rev-parse", f"{head}^{{tree}}"])


def _is_ancestor(root: Path, commit: str, ref: str) -> bool:
    proc = subprocess.run(
        ["git", "-C", str(root), "merge-base", "--is-ancestor", commit, ref],
        capture_output=True,
        check=False,
    )
    return proc.returncode == 0


def carry_over_merge_review(root: Path, base: str, head: str) -> str:
    """Copy an approval to head when head only merges the base branch into an approved commit.

    Updating a PR branch from main gives a new head without a status, although nothing
    reviewable changed. All of these must hold: head has exactly two parents, the first parent
    carries a success that goes back to a real approval, the second parent is already in base,
    and the merge is clean and adds nothing. Returns "carried" or a reason why not.
    """
    line = _git(root, ["rev-list", "--parents", "-n", "1", head])
    parents = line.split()[1:] if line else []
    if len(parents) != 2:
        return "not carried: head is not a merge commit with two parents"
    first, second = parents
    if _review_status(root, head) is not None:
        return "kept: head already has a review status"
    if not _is_ancestor(root, second, base):
        return "not carried: second parent is not part of the base branch"
    origin = _approval_origin(root, first)
    if origin is None:
        return f"not carried: first parent {first[:7]} has no approval"
    if not is_clean_merge_of(root, head, first, second):
        return "not carried: head holds more than a clean merge"
    res = set_commit_status(
        root,
        head,
        "success",
        f"Approval carried over from {first[:7]}: clean merge of base",
        target_url=str(origin.get("target_url") or "") or None,
    )
    if not res.ok:
        msg = f"could not set {REVIEW_CONTEXT}: {res.stderr.strip()}"
        raise RuntimeError(msg)
    return "carried"


@dataclass(frozen=True)
class PullRequest:
    number: str
    head_sha: str
    body: str
    url: str


def fetch_pull_request(root: Path, number: str | None) -> PullRequest:
    args = ["pr", "view"]
    if number:
        args.append(number)
    res = _run_gh([*args, "--json", "number,headRefOid,body,url"], cwd=root)
    if not res.ok:
        msg = f"gh pr view failed: {res.stderr.strip()}"
        raise RuntimeError(msg)
    data: dict[str, Any] = json.loads(res.stdout)
    return PullRequest(
        number=str(data["number"]),
        head_sha=str(data["headRefOid"]),
        body=str(data.get("body") or ""),
        url=str(data["url"]),
    )


def approve_by_human(root: Path, pr: PullRequest, reason: str) -> None:
    """Set success on the PR head and leave an audit trail in the PR body."""
    res = set_commit_status(root, pr.head_sha, "success", f"Human override: {reason}")
    if not res.ok:
        msg = f"could not set {REVIEW_CONTEXT}: {res.stderr.strip()}"
        raise RuntimeError(msg)
    note = f"\n\n> Human review override on `{pr.head_sha[:12]}`: {reason}\n"
    update_pr_body(root, pr.url, pr.body.rstrip() + note)


def show_review_status(root: Path, sha: str) -> str:
    res = _run_gh(["api", f"repos/{{owner}}/{{repo}}/commits/{sha}/status"], cwd=root)
    if not res.ok:
        msg = f"could not read commit status: {res.stderr.strip()}"
        raise RuntimeError(msg)
    statuses: list[dict[str, Any]] = json.loads(res.stdout).get("statuses", [])
    for item in statuses:
        if item.get("context") == REVIEW_CONTEXT:
            return f"{REVIEW_CONTEXT}: {item['state']} ({item.get('description', '')}) {sha[:12]}"
    return f"{REVIEW_CONTEXT}: not set on {sha[:12]} (merge stays blocked once protected)"


def forge_is_github(root: Path) -> bool:
    version = factory_state_dir(root) / "version.toml"
    if not version.is_file():
        return True
    meta = tomllib.loads(version.read_text(encoding="utf-8"))
    return str(meta.get("forge", "github")) == "github"


def required_checks(root: Path) -> list[str]:
    configured = load_budgets_config(root).github.required_checks
    return [*configured, REVIEW_CONTEXT]


def protection_payload(checks: list[str]) -> dict[str, Any]:
    return {
        "required_status_checks": {"strict": True, "contexts": sorted(set(checks))},
        "enforce_admins": True,
        # Zero approvals: the agent review is the gate and a solo owner cannot approve own PRs.
        "required_pull_request_reviews": {
            "required_approving_review_count": 0,
            "dismiss_stale_reviews": False,
            "require_code_owner_reviews": False,
        },
        "restrictions": None,
        "allow_force_pushes": False,
        "allow_deletions": False,
    }


def default_branch(root: Path) -> str:
    res = _run_gh(
        ["repo", "view", "--json", "defaultBranchRef", "--jq", ".defaultBranchRef.name"], cwd=root
    )
    name = res.stdout.strip()
    if not res.ok or not name:
        msg = f"could not determine the default branch: {res.stderr.strip()}"
        raise RuntimeError(msg)
    return name


def apply_protection(root: Path, branch: str) -> None:
    payload = json.dumps(protection_payload(required_checks(root)))
    endpoint = f"repos/{{owner}}/{{repo}}/branches/{branch}/protection"
    res = _run_gh(
        ["api", "--method", "PUT", endpoint, "--input", "-"],
        cwd=root,
        input_text=payload,
    )
    if not res.ok:
        msg = f"could not protect branch '{branch}': {res.stderr.strip() or res.stdout.strip()}"
        raise RuntimeError(msg)


def fetch_protection(root: Path, branch: str) -> dict[str, Any] | None:
    """Current protection, or None when the branch is unprotected."""
    res = _run_gh(["api", f"repos/{{owner}}/{{repo}}/branches/{branch}/protection"], cwd=root)
    if res.ok:
        data: dict[str, Any] = json.loads(res.stdout)
        return data
    if "not protected" in (res.stderr + res.stdout).lower():
        return None
    msg = f"could not read protection of '{branch}': {res.stderr.strip()}"
    raise RuntimeError(msg)


def protection_problems(protection: dict[str, Any] | None, checks: list[str]) -> list[str]:
    if protection is None:
        return ["not protected"]
    problems: list[str] = []
    status_checks = protection.get("required_status_checks") or {}
    have = set(status_checks.get("contexts", []))
    missing = sorted(set(checks) - have)
    if missing:
        problems.append("missing required checks: " + ", ".join(missing))
    if not protection.get("required_pull_request_reviews"):
        problems.append("pull request not required")
    if not (protection.get("enforce_admins") or {}).get("enabled"):
        problems.append("admins not enforced")
    return problems


def protection_report(root: Path) -> tuple[bool, str]:
    """Doctor check: (ok, detail) for the default branch, never raising."""
    try:
        branch = default_branch(root)
        problems = protection_problems(fetch_protection(root, branch), required_checks(root))
    except (OSError, RuntimeError, ValueError) as exc:
        return False, f"unknown ({str(exc).splitlines()[0][:80]})"
    if problems:
        return False, f"'{branch}': " + "; ".join(problems)
    return True, f"'{branch}' protected, review gate enforced"
