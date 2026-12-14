"""Every metrics file that belongs to one project, merged, de-duplicated and counted.

Runs are recorded under the name of the directory they started in, so a git worktree writes to
its own folder. A file belongs to the project when its folder name is the project slug or
extends it (`<slug>-...`), when it is a live worktree of the repository, or when its records
point at the project's pull requests. Unreadable lines are an error, not a quiet skip.
"""

from __future__ import annotations

import json
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from leitwerk.github import DataError
from leitwerk.metrics import (
    FACTORY_METRICS_DIR,
    TicketRunMetric,
    _legacy_metrics_file,
    _repo_slug,
    metric_local_time,
)

_PR_REPO_RE = re.compile(r"github\.com/([^/\s]+/[^/\s]+)/pull/")


@dataclass(frozen=True)
class MetricsLoad:
    records: tuple[TicketRunMetric, ...] = ()
    files: tuple[Path, ...] = ()  # files that contributed
    duplicates: int = 0
    undated: int = 0  # records whose timestamp cannot be read (kept, shown as undated)
    skipped_files: tuple[Path, ...] = ()  # candidate files that belong to another project
    reasons: dict[str, str] = field(default_factory=dict)  # file name -> why it was included
    base: Path | None = None

    @property
    def newest(self) -> str:
        stamps = [r.timestamp for r in self.records if metric_local_time(r.timestamp, None)]
        return max(stamps, default="")


def _worktree_slugs(repo_root: Path) -> set[str]:
    proc = subprocess.run(
        ["git", "-C", str(repo_root), "worktree", "list", "--porcelain"],
        capture_output=True,
        text=True,
        check=False,
    )
    slugs: set[str] = set()
    for line in proc.stdout.splitlines() if proc.returncode == 0 else []:
        if line.startswith("worktree "):
            name = Path(line.removeprefix("worktree ")).name
            slugs.add("".join(c if c.isalnum() or c in "-_" else "-" for c in name))
    return slugs


def _read_file(path: Path, *, strict: bool = True) -> list[dict[str, Any]]:
    """Records of one file; `strict` turns a bad line into an error, else it is left out."""
    raws: list[dict[str, Any]] = []
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError) as exc:
        if strict:
            raise DataError("Metrics", f"cannot read {path}: {exc}") from exc
        return raws
    for number, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        try:
            raw = json.loads(line)
        except json.JSONDecodeError as exc:
            if strict:
                raise DataError(
                    "Metrics", f"{path}:{number} is not valid JSON ({exc.msg})"
                ) from exc
            continue
        if not isinstance(raw, dict):
            if strict:
                raise DataError("Metrics", f"{path}:{number} is not a JSON object")
            continue
        raws.append(raw)
    return raws


def _evidence(
    raws: list[dict[str, Any]], repo: str, titles: dict[str, str]
) -> tuple[bool | None, str]:
    """True: records belong to this repo, False: to another one, None: no evidence."""
    named = {m.group(1) for r in raws for m in [_PR_REPO_RE.search(str(r.get("pr_url", "")))] if m}
    if named:
        return (repo in named and len(named) == 1), "pull request links"
    known = [r for r in raws if str(r.get("issue_number", "")).isdigit()]
    if known and all(titles.get(str(r["issue_number"])) == r.get("issue_title") for r in known):
        return True, "issue titles"
    return None, ""


def load_repo_metrics(
    repo_root: Path,
    *,
    repo_url: str = "",
    issue_titles: dict[str, str] | None = None,
    metrics_dir: Path | None = None,
) -> MetricsLoad:
    """All metric records of the project; raises DataError on an unreadable file or line."""
    base = metrics_dir or FACTORY_METRICS_DIR
    slug = _repo_slug(repo_root)
    repo = repo_url.removeprefix("https://github.com/")
    titles = issue_titles or {}
    live = _worktree_slugs(repo_root)
    candidates: list[tuple[Path, str]] = []
    skipped: list[Path] = []
    folders = sorted(p for p in base.iterdir() if p.is_dir()) if base.is_dir() else []
    for folder in folders:
        path = folder / "metrics.jsonl"
        if not path.is_file():
            continue
        name = folder.name
        if name == slug or name in live or name.startswith(slug + "-"):
            candidates.append((path, "folder name"))
            continue
        raws = _read_file(path, strict=False)
        verdict, why = _evidence(raws, repo, titles) if repo else (None, "")
        if verdict:
            candidates.append((path, why))
        else:
            skipped.append(path)
    legacy = _legacy_metrics_file(repo_root, metrics_dir=metrics_dir)
    if legacy.is_file():
        candidates.append((legacy, "legacy file"))

    seen: set[str] = set()
    records: list[TicketRunMetric] = []
    used: list[Path] = []
    duplicates = 0
    reasons: dict[str, str] = {}
    for path, why in candidates:
        used.append(path)
        reasons[str(path)] = why
        for raw in _read_file(path):
            key = json.dumps(raw, sort_keys=True)
            if key in seen:
                duplicates += 1
                continue
            seen.add(key)
            try:
                records.append(TicketRunMetric.from_dict(raw))
            except (TypeError, ValueError) as exc:
                raise DataError("Metrics", f"{path} holds an invalid record ({exc})") from exc
    records.sort(key=lambda r: r.timestamp)
    undated = sum(1 for r in records if metric_local_time(r.timestamp, None) is None)
    return MetricsLoad(
        tuple(records), tuple(used), duplicates, undated, tuple(skipped), reasons, base
    )
