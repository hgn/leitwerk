"""Compact excerpt of a long build or test log, small enough to hand to an agent."""

from __future__ import annotations

import re

MAX_EXCERPT_CHARS = 4096
CONTEXT_LINES = 6
TAIL_LINES = 40
_MAX_LINE_CHARS = 200
_ERROR_BUDGET_CHARS = 2600

_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
_ERROR = re.compile(r"error\[|error:|FAILED|panicked|\[FAIL")
_UNUSED_WARNING = re.compile(r"warning: unused")
_STAGE_MARKER = re.compile(r"^==> \[([^\]]+)\]")


def failing_stage(log: str) -> str:
    """Stage named by the last `==> [stage]` marker of the container runner, or empty."""
    stage = ""
    for line in log.splitlines():
        found = _STAGE_MARKER.match(line)
        if found:
            stage = found.group(1)
    return stage


def _clip(line: str) -> str:
    line = line.rstrip()
    if len(line) <= _MAX_LINE_CHARS:
        return line
    return line[: _MAX_LINE_CHARS - 3] + "..."


def last_output_line(log: str) -> str:
    lines = _ANSI.sub("", log).splitlines()
    return next((_clip(line.strip()) for line in reversed(lines) if line.strip()), "")


def build_excerpt(log: str, *, deny_warnings: bool = False) -> str:
    """Error lines with context, deduplicated, then the last lines, capped at about 4 KB.

    `warning: unused` counts as an error line only when the build denies warnings.
    """
    lines = [_clip(ln) for ln in _ANSI.sub("", log).splitlines()]
    while lines and not lines[-1]:
        lines.pop()
    if not lines:
        return ""

    hits = _ERROR
    if deny_warnings:
        hits = re.compile(f"{_ERROR.pattern}|{_UNUSED_WARNING.pattern}")

    blocks: list[str] = []
    seen_heads: set[str] = set()
    covered = 0  # lines below this index already sit in an earlier block
    size = 0
    for idx, line in enumerate(lines):
        if idx < covered or not hits.search(line):
            continue
        head = line.strip()
        if head in seen_heads:
            continue
        seen_heads.add(head)
        block = "\n".join(lines[idx : idx + CONTEXT_LINES + 1])
        covered = idx + CONTEXT_LINES + 1
        if size + len(block) > _ERROR_BUDGET_CHARS:
            break
        blocks.append(block)
        size += len(block) + 2

    parts = []
    if blocks:
        parts.append("Error lines with context:\n" + "\n\n".join(blocks))
    tail = "\n".join(lines[-TAIL_LINES:])
    room = MAX_EXCERPT_CHARS - sum(len(p) + 2 for p in parts) - len("Last lines:\n")
    if len(tail) > room:
        tail = tail[len(tail) - max(room, 0) :]
    if tail:
        parts.append("Last lines:\n" + tail)
    return "\n\n".join(parts)[:MAX_EXCERPT_CHARS]
