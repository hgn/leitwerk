"""Append-only operator journal stored in the project's `.leitwerk` directory."""

from __future__ import annotations

import getpass
import json
import os
import subprocess
import uuid
from datetime import UTC, datetime
from pathlib import Path

from leitwerk.config import load_budgets_config
from leitwerk.github import DataError
from leitwerk.modelprofile import active_profile_name
from leitwerk.phase import phase_label
from leitwerk.workmode import get_work_mode

JOURNAL_RELATIVE_PATH = ".leitwerk/orchestrator.jsonl"
GITATTRIBUTES_LINE = ".leitwerk/orchestrator.jsonl merge=union"


def journal_path(root: Path) -> Path:
    return root / JOURNAL_RELATIVE_PATH


def _git_value(root: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, text=True, check=False
    )
    return proc.stdout.strip() if proc.returncode == 0 else ""


def _last_lines(path: Path, count: int) -> list[bytes]:
    """Read at most the requested tail, without loading a long journal into memory."""
    if count <= 0 or not path.is_file():
        return []
    with path.open("rb") as stream:
        stream.seek(0, os.SEEK_END)
        position = stream.tell()
        chunks: list[bytes] = []
        newlines = 0
        while position and newlines <= count:
            size = min(4096, position)
            position -= size
            stream.seek(position)
            chunk = stream.read(size)
            chunks.append(chunk)
            newlines += chunk.count(b"\n")
        return b"".join(reversed(chunks)).splitlines()[-count:]


def read_entries(root: Path, limit: int = 3) -> list[dict[str, object]]:
    """Return the last valid entries, skipping malformed lines in the bounded tail."""
    if limit < 1:
        return []
    entries = []
    for raw in _last_lines(journal_path(root), max(limit, 0) * 2 + 8):
        try:
            value = json.loads(raw)
        except (json.JSONDecodeError, UnicodeDecodeError):
            continue
        if isinstance(value, dict):
            entries.append(value)
    return entries[-limit:]


def read_all_entries(root: Path) -> list[dict[str, object]]:
    """Every journal entry in file order; an unreadable line is an error, not a skip."""
    path = journal_path(root)
    if not path.is_file():
        return []
    entries: list[dict[str, object]] = []
    for number, raw in enumerate(path.read_bytes().splitlines(), start=1):
        if not raw.strip():
            continue
        try:
            value = json.loads(raw)
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise DataError("Journal", f"{path}:{number} is not valid JSON") from exc
        if not isinstance(value, dict):
            raise DataError("Journal", f"{path}:{number} is not a JSON object")
        entries.append(value)
    return entries


def append_entry(
    root: Path,
    *,
    goal: str,
    work: str,
    result: str,
    next_step: str,
    blockers: str = "",
) -> dict[str, object]:
    """Append one complete operator entry with a single O_APPEND write."""
    mode = get_work_mode(root)
    operator = _git_value(root, "config", "user.name") or getpass.getuser()
    budgets = load_budgets_config(root)
    entry: dict[str, object] = {
        "id": str(uuid.uuid4()),
        "timestamp": datetime.now(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z"),
        "operator": operator,
        "branch": _git_value(root, "branch", "--show-current"),
        "revision": _git_value(root, "rev-parse", "HEAD"),
        "phase": phase_label(root),
        "flight_level": budgets.flight.level,
        "auto_merge": budgets.flight.auto_merge,
        "max_parallel": budgets.flight.max_parallel,
        "work_mode": mode,
        "model_profile": active_profile_name(root / ".leitwerk"),
        "runtime": budgets.container.runtime,
        "goal": goal,
        "work": work,
        "result": result,
        "next": next_step,
        "blockers": blockers,
    }
    path = journal_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = (json.dumps(entry, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
    descriptor = os.open(path, os.O_APPEND | os.O_CREAT | os.O_WRONLY, 0o666)
    try:
        written = os.write(descriptor, data)
        if written != len(data):
            raise OSError("short write while appending operator journal entry")
    finally:
        os.close(descriptor)
    return entry


def ensure_journal_files(root: Path) -> list[str]:
    """Create the journal and union merge rule without replacing project data."""
    created = []
    path = journal_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        path.touch()
        created.append(JOURNAL_RELATIVE_PATH)
    attributes = root / ".gitattributes"
    text = attributes.read_text(encoding="utf-8") if attributes.is_file() else ""
    if GITATTRIBUTES_LINE not in text.splitlines():
        separator = "" if not text or text.endswith("\n") else "\n"
        with attributes.open("a", encoding="utf-8") as stream:
            stream.write(f"{separator}{GITATTRIBUTES_LINE}\n")
        created.append(".gitattributes")
    return created
