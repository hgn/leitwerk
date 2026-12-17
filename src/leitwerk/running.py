"""Work that is in flight: the phase of a checkout must not change underneath it."""

from __future__ import annotations

import fcntl
import json
import subprocess
from pathlib import Path
from typing import Any

from leitwerk.github import get_authenticated_login, run_gh
from leitwerk.workmode import get_work_mode

RUNNING_LABELS = ("status:in-progress", "status:in-review")
LEITWERK_BRANCH_PREFIXES = ("ticket/", "task/")
_LIST_LIMIT = "200"


class RunningWorkError(RuntimeError):
    """The running work could not be determined, so a switch must not pass silently."""


def _names(item: dict[str, Any], key: str) -> list[str]:
    value = item.get(key)
    if isinstance(value, dict):
        return [str(value.get("login", ""))]
    if isinstance(value, list):
        return [str(entry.get("login", "")) for entry in value if isinstance(entry, dict)]
    return []


def _owned(item: dict[str, Any], login: str) -> bool:
    """Issues belong to their assignees, else to their author, as in Leitwerk's work mode."""
    owners = _names(item, "assignees") or _names(item, "author")
    return any(owner.casefold() == login.casefold() for owner in owners)


def _gh_list(root: Path, args: list[str]) -> list[dict[str, Any]]:
    try:
        rows = json.loads(run_gh(args, root) or "[]")
    except json.JSONDecodeError as exc:
        raise RunningWorkError(
            f"GitHub answered `gh {' '.join(args[:2])}` with invalid JSON"
        ) from exc
    except RuntimeError as exc:
        raise RunningWorkError(str(exc)) from exc
    return [row for row in rows if isinstance(row, dict)]


def _held_ticket_locks(root: Path) -> list[str]:
    """Issue numbers whose ticket lock is held by a running `ticket` or `fly` process."""
    proc = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "--path-format=absolute", "--git-common-dir"],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        return []
    lock_dir = Path(proc.stdout.strip()) / "leitwerk-locks"
    held: list[str] = []
    for lock in sorted(lock_dir.glob("gh-*.lock")):
        with lock.open("a+", encoding="utf-8") as handle:
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                held.append(lock.name.removeprefix("gh-").removesuffix(".lock"))
            else:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    return held


def running_work(root: Path) -> list[str]:
    """One line per item of running work. Raises RunningWorkError without GitHub access.

    In work mode `individual` only the items of the authenticated user count. A running
    `task` holds no lock, so it shows up through its open task/* pull request only.
    """
    login = get_authenticated_login(root) if get_work_mode(root) == "individual" else ""
    lines: list[str] = []
    for label in RUNNING_LABELS:
        issues = _gh_list(
            root,
            [
                "issue",
                "list",
                "--state",
                "open",
                "--label",
                label,
                "--json",
                "number,title,assignees,author",
                "--limit",
                _LIST_LIMIT,
            ],
        )
        lines.extend(
            f"issue #{row['number']} is {label}: {row.get('title', '')}"
            for row in issues
            if not login or _owned(row, login)
        )
    pulls = _gh_list(
        root,
        [
            "pr",
            "list",
            "--state",
            "open",
            "--json",
            "number,title,headRefName,author",
            "--limit",
            _LIST_LIMIT,
        ],
    )
    lines.extend(
        f"pull request #{row['number']} ({row['headRefName']}) is open: {row.get('title', '')}"
        for row in pulls
        if str(row.get("headRefName", "")).startswith(LEITWERK_BRANCH_PREFIXES)
        and (not login or _owned(row, login))
    )
    lines.extend(f"ticket #{number} is running (lock held)" for number in _held_ticket_locks(root))
    return lines
