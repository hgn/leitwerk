"""Find the pull request of a ticket whose code is done and only the agent review is missing.

A quota or auth pause during the review leaves a pushed PR with a failed or absent
`leitwerk/review` status. Running the ticket again must review that commit, not plan and
implement the ticket a second time.
"""

from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from leitwerk.github import _run_gh
from leitwerk.mergegate import REVIEW_CONTEXT, _review_state
from leitwerk.testfirst import closing_issue

# The review descriptions that mean "the review did not run to a verdict".
_UNFINISHED = "Agent review failed"
_BAD_OUTCOMES = {
    "FAILURE",
    "ERROR",
    "CANCELLED",
    "TIMED_OUT",
    "ACTION_REQUIRED",
    "STARTUP_FAILURE",
}


@dataclass(frozen=True)
class ReviewOnlyPR:
    number: str
    url: str
    branch: str
    head_sha: str


def _other_check_failed(rollup: list[dict[str, Any]]) -> bool:
    for item in rollup:
        name = item.get("name") or item.get("context")
        if name == REVIEW_CONTEXT:
            continue
        if str(item.get("conclusion") or item.get("state") or "").upper() in _BAD_OUTCOMES:
            return True
    return False


def _local_branch_has_unpushed_work(root: Path, branch: str, head_sha: str) -> bool:
    ref = f"refs/heads/{branch}"
    if subprocess.run(
        ["git", "-C", str(root), "rev-parse", "--verify", "-q", ref], capture_output=True
    ).returncode:
        return False
    subprocess.run(
        ["git", "-C", str(root), "fetch", "--quiet", "origin", branch],
        capture_output=True,
        check=False,
    )
    # A local branch that the PR head contains has nothing to add. Anything else is newer work.
    contained = subprocess.run(
        ["git", "-C", str(root), "merge-base", "--is-ancestor", ref, head_sha],
        capture_output=True,
        check=False,
    )
    return contained.returncode != 0


def find_review_only_pr(root: Path, issue: str) -> ReviewOnlyPR | None:
    """The open, ready PR of the issue when nothing but the agent review is missing, else None.

    None also covers every case the normal ticket run has to handle: no PR, a draft, another
    failing check, a review that found problems, an approved review, or newer local work.
    Raises RuntimeError when GitHub cannot be read.
    """
    res = _run_gh(
        [
            "pr",
            "list",
            "--state",
            "open",
            "--limit",
            "100",
            "--json",
            "number,url,headRefName,headRefOid,isDraft,body,statusCheckRollup",
        ],
        cwd=root,
    )
    if not res.ok:
        msg = f"gh pr list failed: {res.stderr.strip()}"
        raise RuntimeError(msg)
    prs: list[dict[str, Any]] = json.loads(res.stdout or "[]")
    mine = [
        pr
        for pr in prs
        if not pr.get("isDraft")
        and (
            pr.get("headRefName") == f"ticket/gh-{issue}"
            or closing_issue(pr.get("body") or "") == issue
        )
    ]
    if not mine:
        return None
    pr = max(mine, key=lambda item: int(item["number"]))
    if _other_check_failed(pr.get("statusCheckRollup") or []):
        return None
    sha = str(pr["headRefOid"])
    state = _review_state(root, sha)
    if state is not None:
        outcome, description = state
        if outcome == "success":
            return None
        if outcome == "failure" and not description.startswith(_UNFINISHED):
            return None
    branch = str(pr["headRefName"])
    if _local_branch_has_unpushed_work(root, branch, sha):
        return None
    return ReviewOnlyPR(str(pr["number"]), str(pr["url"]), branch, sha)
