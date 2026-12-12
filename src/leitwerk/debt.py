"""Shortcut ledger: every deliberate shortcut is a code comment `shortcut: <limit>, <upgrade>`."""

from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

NO_TRIGGER = "no-trigger"
_GREP_PATTERN = r"(//|#|/\*|--)[[:space:]]*shortcut:"
_COMMENT_RE = re.compile(r"(?://|#|/\*|--)\s*shortcut:\s*(.*)")
# Agent rules and specs describe the comment format, they do not carry markers.
_EXCLUDED = (":(exclude).agents", ":(exclude).leitwerk", ":(exclude)specs", ":(exclude)*.md")


@dataclass(frozen=True)
class Shortcut:
    path: str
    line: int
    ceiling: str
    upgrade: str  # empty when the marker names no trigger

    @property
    def has_trigger(self) -> bool:
        return bool(self.upgrade)

    def format_row(self) -> str:
        return (
            f"{self.path}:{self.line}, ceiling: {self.ceiling}, "
            f"upgrade: {self.upgrade or NO_TRIGGER}"
        )


def parse_marker(text: str) -> tuple[str, str] | None:
    """(ceiling, upgrade) of a line that holds a shortcut comment, else None."""
    found = _COMMENT_RE.search(text)
    if found is None:
        return None
    body = found.group(1).replace("*/", "").strip()
    ceiling, _, upgrade = body.partition(",")  # the first comma ends the limit
    return ceiling.strip(), upgrade.strip()


def collect_shortcuts(root: Path) -> list[Shortcut]:
    """All shortcut comments of tracked files, sorted by file and line."""
    proc = subprocess.run(
        [
            "git",
            "-C",
            str(root),
            "grep",
            "-n",
            "-I",
            "-E",
            "-e",
            _GREP_PATTERN,
            "--",
            ".",
            *_EXCLUDED,
        ],
        capture_output=True,
        text=True,
        check=False,
        env={**os.environ, "LC_ALL": "C"},
    )
    if proc.returncode not in (0, 1):
        raise RuntimeError(f"git grep failed: {proc.stderr.strip()}")
    rows = []
    for raw in proc.stdout.splitlines():
        path, _, rest = raw.partition(":")
        number, _, text = rest.partition(":")
        parsed = parse_marker(text)
        if parsed is not None and number.isdigit():
            rows.append(Shortcut(path, int(number), *parsed))
    return sorted(rows, key=lambda r: (r.path, r.line))


def format_ledger(shortcuts: list[Shortcut]) -> list[str]:
    """One row per marker, then the count line."""
    loose = sum(1 for s in shortcuts if not s.has_trigger)
    return [
        *(s.format_row() for s in shortcuts),
        f"{len(shortcuts)} markers, {loose} with no trigger.",
    ]
