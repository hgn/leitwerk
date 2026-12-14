"""Stand-ins for GitHub data in dashboard tests."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from leitwerk.github import GhResult, GithubData


def fake_pull(number: int, state: str, body: str = "", head: str = "") -> dict[str, Any]:
    return {
        "number": number,
        "title": f"PR {number}",
        "state": "open" if state == "open" else "closed",
        "merged_at": "2026-12-01T00:00:00Z" if state == "merged" else None,
        "head": {"ref": head},
        "html_url": f"https://github.com/o/r/pull/{number}",
        "body": body,
        "milestone": None,
        "merge_commit_sha": "a" * 40 if state == "merged" else None,
    }


def fake_github_data(
    issues: list[dict[str, Any]],
    prs: list[tuple[int, str, str, str]] | list[tuple[int, str, str]] = (),  # type: ignore[assignment]
    milestones: list[dict[str, Any]] | None = None,
) -> GithubData:
    pulls = [fake_pull(*p) for p in prs]
    return GithubData(issues, pulls, milestones or [], len(issues), len(pulls), 1, 1, 1)


class FakeGh:
    """A `run_gh` that serves paged REST lists and the totals query, like the real gh."""

    def __init__(
        self,
        issues: list[dict[str, Any]],
        pulls: list[dict[str, Any]],
        milestones: list[dict[str, Any]],
        *,
        totals: tuple[int, int] | None = None,
    ) -> None:
        self.issues, self.pulls, self.milestones = issues, pulls, milestones
        self.totals = totals or (len(issues), len(pulls))
        self.calls: list[str] = []

    def __call__(self, args: list[str], cwd: Path) -> GhResult:
        self.calls.append(" ".join(args))
        if args[1] == "graphql":
            data = {
                "data": {
                    "repository": {
                        "issues": {"totalCount": self.totals[0]},
                        "pullRequests": {"totalCount": self.totals[1]},
                    }
                }
            }
            return GhResult(True, json.dumps(data), "")
        endpoint, query = args[1].split("?", 1)
        params = dict(p.split("=") for p in query.split("&"))
        page, per_page = int(params["page"]), int(params["per_page"])
        source = {"issues": self.issues, "pulls": self.pulls, "milestones": self.milestones}[
            endpoint.rsplit("/", 1)[1]
        ]
        return GhResult(True, json.dumps(source[(page - 1) * per_page : page * per_page]), "")
