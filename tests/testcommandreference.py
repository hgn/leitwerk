"""doc/commands.md names every command of the CLI, and only commands that exist."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
import typer.main

from leitwerk.cli import app

PAGE = Path(__file__).resolve().parents[1] / "doc" / "commands.md"
INLINE_CODE = re.compile(r"`([^`\n]+)`")
FENCE = re.compile(r"^```[^\n]*\n(.*?)^```", re.M | re.S)
COMMAND_WORDS = re.compile(r"\bleitwerk ((?:[a-z][a-z-]*)(?: [a-z][a-z-]*)?)")


def _root() -> Any:
    return typer.main.get_command(app)


def _subcommands(cmd: Any) -> dict[str, Any]:
    """Subcommands of a command group, empty for a plain command."""
    return dict(getattr(cmd, "commands", {}))


def _visible_paths() -> list[str]:
    """Top-level commands, and `group sub` for each subcommand of a visible group."""
    paths: list[str] = []
    for name, cmd in sorted(_root().commands.items()):
        if cmd.hidden:
            continue
        subs = _subcommands(cmd)
        if subs:
            paths.extend(f"{name} {sub}" for sub in sorted(subs))
        else:
            paths.append(name)
    return paths


def _code_spans() -> list[str]:
    text = PAGE.read_text(encoding="utf-8")
    spans = INLINE_CODE.findall(FENCE.sub("", text))
    spans.extend(FENCE.findall(text))
    return spans


def _mentioned_commands() -> set[str]:
    found: set[str] = set()
    for span in _code_spans():
        for line in span.splitlines():
            found.update(m.group(1) for m in COMMAND_WORDS.finditer(line))
    return found


@pytest.mark.parametrize("path", _visible_paths())
def test_every_command_is_on_the_page(path: str) -> None:
    mentioned = _mentioned_commands()
    assert any(m == path or m.startswith(path + " ") for m in mentioned), (
        f"doc/commands.md does not mention `leitwerk {path}`"
    )


def test_the_page_names_no_unknown_command() -> None:
    root = _root()
    unknown = []
    for mention in sorted(_mentioned_commands()):
        first, _, rest = mention.partition(" ")
        cmd = root.commands.get(first)
        if cmd is None or (rest and _subcommands(cmd) and rest not in _subcommands(cmd)):
            unknown.append(f"leitwerk {mention}")
    assert not unknown, f"doc/commands.md names commands that do not exist: {unknown}"


def test_the_page_follows_the_prose_rules() -> None:
    text = PAGE.read_text(encoding="utf-8")
    assert "\u2014" not in text
    assert "\u2013" not in text
    too_long = [ln for ln in text.splitlines() if len(ln) > 100 and not ln.startswith(("|", "!["))]
    assert not too_long
