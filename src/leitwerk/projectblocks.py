"""Project-owned parts of managed Markdown files, kept across `leitwerk upgrade`.

Two mechanisms exist. A protected block holds free text between two marker lines.
In role cards, the keys `project_mount_ro`, `project_mount_rw`, `project_hidden` and
`project_skills` hold extra list entries. The managed hash of a file ignores both.
"""

from __future__ import annotations

import re

import yaml

BEGIN = "<!-- leitwerk:project-begin -->"
END = "<!-- leitwerk:project-end -->"
EMPTY_BLOCK = f"{BEGIN}\n{END}\n"

# The factory part of AGENTS.md (everything outside the project blocks) has its own budget,
# checked by a test, so projects keep room for their blocks.
FACTORY_AGENTS_MD_LINES = 80

LIST_KEYS = ("mount_ro", "mount_rw", "hidden", "skills")
PROJECT_KEYS = tuple(f"project_{key}" for key in LIST_KEYS)

_BLOCK = re.compile(rf"^{re.escape(BEGIN)}\n(.*?)^{re.escape(END)}$", flags=re.M | re.S)
_BLOCK_WITH_EOL = re.compile(rf"^{re.escape(BEGIN)}\n.*?^{re.escape(END)}$\n?", flags=re.M | re.S)
_LAYOUT_HEADING = "## Layout and Boundaries"


def count_lines(text: str) -> int:
    """Line count for the line caps: marker lines are factory overhead, not content."""
    return sum(1 for line in text.splitlines() if line not in (BEGIN, END))


def project_block_lines(text: str) -> int:
    """Content lines of all project blocks together, markers not counted."""
    return sum(len(content.splitlines()) for content in block_contents(text))


def _frontmatter_span(lines: list[str]) -> int | None:
    """Index of the closing `---` line, or None when the text has no front matter."""
    if not lines or lines[0] != "---":
        return None
    for index in range(1, len(lines)):
        if lines[index] == "---":
            return index
    return None


def _is_project_key_line(line: str) -> bool:
    return any(line.startswith(f"{key}:") for key in PROJECT_KEYS)


def project_key_lines(text: str) -> list[str]:
    """The `project_*` lines of the front matter, verbatim and in file order."""
    lines = text.split("\n")
    end = _frontmatter_span(lines)
    if end is None:
        return []
    return [line for line in lines[1:end] if _is_project_key_line(line)]


def canonical(text: str) -> str:
    """The text without project blocks and project keys: what the manifest hash covers."""
    lines = text.split("\n")
    end = _frontmatter_span(lines)
    if end is not None:
        head = [ln for ln in lines[1:end] if not _is_project_key_line(ln)]
        lines = [lines[0], *head, *lines[end:]]
    text = "\n".join(lines)
    stripped = _BLOCK_WITH_EOL.sub("", text)
    if stripped == text:
        return text
    # Templates end with a blank line before a trailing block: drop it with the block.
    return stripped.rstrip("\n") + "\n"


def block_contents(text: str) -> list[str]:
    return [m.group(1) for m in _BLOCK.finditer(text)]


def merge_project_parts(new_text: str, current_text: str, seed: str = "") -> str | None:
    """Render new_text with the project blocks and keys of current_text.

    Blocks pair up by position. Returns None when the project file has blocks but their
    number differs from the template, because then the pairing would be a guess. The
    seed text goes into the first block when the project file has no blocks at all.
    """
    contents = block_contents(current_text)
    template_blocks = len(block_contents(new_text))
    if contents and len(contents) != template_blocks:
        return None
    if not contents and seed and template_blocks:
        contents = [seed]
    filled = iter(contents)

    def fill(match: re.Match[str]) -> str:
        content = next(filled, "")
        return f"{BEGIN}\n{content}{END}"

    merged = _BLOCK.sub(fill, new_text)
    key_lines = project_key_lines(current_text)
    if not key_lines:
        return merged
    lines = merged.split("\n")
    end = _frontmatter_span(lines)
    if end is None:
        return merged
    return "\n".join(lines[:end] + key_lines + lines[end:])


def _list_line(key: str, values: list[str]) -> str:
    return f"{key}: [{', '.join(values)}]"


def _frontmatter_lists(text: str) -> dict[str, tuple[int, list[str]]]:
    """Map each list key present in the front matter to (line index, values)."""
    lines = text.split("\n")
    end = _frontmatter_span(lines)
    found: dict[str, tuple[int, list[str]]] = {}
    if end is None:
        return found
    for index in range(1, end):
        for key in LIST_KEYS:
            if lines[index].startswith(f"{key}:"):
                value = yaml.safe_load(lines[index])[key]
                found[key] = (index, [str(v) for v in value or []])
    return found


def migrate_role_card(
    current_text: str,
    new_text: str,
    *,
    strict: bool = True,
    retired_skills: frozenset[str] = frozenset(),
) -> tuple[str, dict[str, list[str]], list[str]] | None:
    """Move extra list entries of a role card into the project_* keys.

    A `skills` entry named in retired_skills was shipped by Leitwerk once and is gone from the
    template: it is dropped, not moved, because it is no project extra.

    A strict migration works only when the card equals the new template except for the four
    list lines and its project parts. A non-strict one ignores other differences, for a caller
    that replaces the body anyway. Returns the migrated card text and the moved entries per
    key and the dropped retired skills, or None when the card does not qualify or has neither.
    """
    current = _frontmatter_lists(current_text)
    template = _frontmatter_lists(new_text)
    extras: dict[str, list[str]] = {}
    dropped: list[str] = []
    for key in LIST_KEYS:
        if key not in current or key not in template:
            continue
        missing = [v for v in current[key][1] if v not in template[key][1]]
        if key == "skills":
            dropped = [v for v in missing if v in retired_skills]
            missing = [v for v in missing if v not in retired_skills]
        if missing:
            extras[key] = missing
    if not extras and not dropped:
        return None
    lines = current_text.split("\n")
    template_lines = new_text.split("\n")
    for key in LIST_KEYS:
        if key in current and key in template:
            lines[current[key][0]] = template_lines[template[key][0]]
    reset = "\n".join(lines)
    if strict and canonical(reset) != canonical(new_text):
        return None
    out = lines
    end = _frontmatter_span(out)
    kept = {ln.split(":", 1)[0]: ln for ln in out[1:end] if _is_project_key_line(ln)}
    for key, values in extras.items():
        name = f"project_{key}"
        old = yaml.safe_load(kept[name])[name] if name in kept else []
        merged = list(dict.fromkeys([*old, *values]))
        kept[name] = _list_line(name, merged)
    body = [ln for ln in out[1:end] if not _is_project_key_line(ln)]
    ordered = [kept[name] for name in PROJECT_KEYS if name in kept]
    migrated = "\n".join([out[0], *body, *ordered, *out[end:]])
    return migrated, extras, dropped


def extra_layout_lines(current_text: str, new_text: str) -> list[str]:
    """Non-blank lines of "Layout and Boundaries" that the template does not have."""
    template_lines = set(canonical(new_text).split("\n"))
    section = _layout_section(canonical(current_text).split("\n"))
    return [ln for ln in section if ln.strip() and ln not in template_lines]


def _layout_section(lines: list[str]) -> list[str]:
    try:
        start = lines.index(_LAYOUT_HEADING) + 1
    except ValueError:
        return []
    stop = next((i for i in range(start, len(lines)) if lines[i].startswith("## ")), len(lines))
    return lines[start:stop]


def adopt_layout_lines(current_text: str, new_text: str) -> tuple[str, str] | None:
    """Cut the extra layout lines out of the file. Returns (text, block seed) or None."""
    extras = extra_layout_lines(current_text, new_text)
    if not extras:
        return None
    pending = list(extras)
    kept = []
    outside_block = True
    for line in current_text.split("\n"):
        if line == BEGIN:
            outside_block = False
        elif line == END:
            outside_block = True
        if outside_block and line in pending:
            pending.remove(line)
            continue
        kept.append(line)
    text = "\n".join(kept)
    seed = "".join(f"{ln}\n" for ln in extras)
    if BEGIN not in kept:
        return text, seed
    # The file has blocks already: the lines join the first one.
    return text.replace(f"{BEGIN}\n", f"{BEGIN}\n{seed}", 1), ""
