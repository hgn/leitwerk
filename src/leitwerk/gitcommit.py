from __future__ import annotations

import os
import subprocess
from datetime import datetime, timedelta
from pathlib import Path

from leitwerk.config import load_budgets_config

WORK_START_HOUR = 7
WORK_END_HOUR = 21


def _in_work_hours(moment: datetime) -> bool:
    return moment.weekday() < 5 and WORK_START_HOUR <= moment.hour < WORK_END_HOUR


def _evening(moment: datetime) -> datetime:
    return moment.replace(hour=WORK_END_HOUR, minute=0, second=0, microsecond=0)


def off_hours_stamp(now: datetime, previous: datetime | None) -> datetime | None:
    """Return the commit time to use, or None when the real time is fine.

    Weekday commits inside 07:00-21:00 move to 21:00 of the same day. The result is always
    strictly later than the previous commit (previous + 1s, rolling over past midnight), and
    never lands inside weekday working hours.
    """
    candidate = now.replace(microsecond=0)
    if _in_work_hours(candidate):
        candidate = _evening(candidate)
    if previous is not None:
        prev_local = previous.astimezone(now.tzinfo)
        if candidate <= prev_local:
            candidate = prev_local + timedelta(seconds=1)
            if _in_work_hours(candidate):
                candidate = _evening(candidate)
    return None if candidate == now else candidate


def _previous_commit_time(repo_dir: Path) -> datetime | None:
    proc = subprocess.run(
        ["git", "-C", str(repo_dir), "log", "-1", "--format=%cI"],
        capture_output=True,
        text=True,
        check=False,
    )
    text = proc.stdout.strip()
    if proc.returncode != 0 or not text:
        return None
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return None


def off_hours_enabled(repo_root: Path) -> bool:
    try:
        return load_budgets_config(repo_root).git.off_hours
    except (OSError, ValueError):
        return False


def commit_env(
    repo_dir: Path, *, off_hours: bool, now: datetime | None = None
) -> dict[str, str] | None:
    """Environment with off-hours author and committer dates, or None to keep the real time."""
    if not off_hours:
        return None
    local_now = now or datetime.now().astimezone()
    stamp = off_hours_stamp(local_now, _previous_commit_time(repo_dir))
    if stamp is None:
        return None
    iso = stamp.isoformat(timespec="seconds")
    return {**os.environ, "GIT_AUTHOR_DATE": iso, "GIT_COMMITTER_DATE": iso}


def git_commit(
    repo_dir: Path,
    args: list[str],
    *,
    off_hours: bool,
    now: datetime | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run `git commit <args>` in repo_dir; every Leitwerk commit goes through here."""
    return subprocess.run(
        ["git", "-C", str(repo_dir), "commit", *args],
        env=commit_env(repo_dir, off_hours=off_hours, now=now),
        check=True,
        capture_output=True,
        text=True,
    )
