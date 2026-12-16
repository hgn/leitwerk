"""Research files: cited, expiring evidence under discovery/research/."""

from __future__ import annotations

import calendar
import json
import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

import yaml

from leitwerk.brief import split_sections
from leitwerk.config import parse_yaml_frontmatter
from leitwerk.discovery import RESEARCH_DIR, fill_template, read_template

SLUG = re.compile(r"[a-z0-9][a-z0-9-]*")
_URL = re.compile(r"https?://[^\s)>\]]+")
_ITEM = re.compile(r"^(?:- |\d+\. )", re.MULTILINE)
CONFIDENCES = ("high", "medium", "low")


@dataclass
class Inspection:
    """`status` is valid, expired, missing or invalid; `problems` explain invalid and expired."""

    status: str
    problems: list[str] = field(default_factory=list)
    question: str = ""
    expires: date | None = None


def add_months(start: date, months: int) -> date:
    """Calendar months later, clamped to the end of a shorter month."""
    index = start.month - 1 + months
    year, month = start.year + index // 12, index % 12 + 1
    return date(year, month, min(start.day, calendar.monthrange(year, month)[1]))


def research_path(root: Path, slug: str) -> Path:
    return root / RESEARCH_DIR / f"{slug}.md"


def _as_date(value: Any) -> date | None:
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value)
        except ValueError:
            return None
    return None


def _finding_items(section: str) -> list[str]:
    starts = [m.start() for m in _ITEM.finditer(section)]
    if not starts:
        return []
    return [
        section[start:end].strip()
        for start, end in zip(starts, [*starts[1:], len(section)], strict=True)
    ]


def inspect_research(path: Path, today: date) -> Inspection:
    """Classify a research file: valid, expired (a warning), missing or invalid."""
    if not path.is_file():
        return Inspection("missing")
    problems: list[str] = []
    try:
        frontmatter, _body = parse_yaml_frontmatter(path)
    except (ValueError, yaml.YAMLError) as exc:
        return Inspection("invalid", [str(exc)])
    question = frontmatter.get("question")
    if not isinstance(question, str) or not question.strip():
        problems.append("frontmatter needs a non-empty `question`")
    created = _as_date(frontmatter.get("created"))
    expires = _as_date(frontmatter.get("expires"))
    if created is None:
        problems.append("frontmatter needs `created: YYYY-MM-DD`")
    if expires is None:
        problems.append("frontmatter needs `expires: YYYY-MM-DD`")
    if created and expires and expires <= created:
        problems.append(f"`expires` {expires} is not after `created` {created}")
    topic = frontmatter.get("topic")
    if topic is not None and topic != path.stem:
        problems.append(f"`topic` '{topic}' does not match the file name '{path.stem}'")
    sections = split_sections(path.read_text(encoding="utf-8"))
    if "Findings" not in sections:
        problems.append("missing section '## Findings'")
    else:
        items = _finding_items(sections["Findings"])
        if not items:
            problems.append("section '## Findings' has no finding (list items)")
        problems.extend(
            f"finding {number} has no source URL (http or https)"
            for number, item in enumerate(items, start=1)
            if not _URL.search(item)
        )
    if problems:
        return Inspection("invalid", problems)
    assert isinstance(question, str)
    if expires is not None and expires < today:
        return Inspection("expired", [f"expired on {expires}"], question, expires)
    return Inspection("valid", [], question, expires)


def validate_research(root: Path, today: date) -> tuple[list[str], list[str]]:
    """(errors, warnings) for every file in discovery/research/; expired is a warning."""
    base = root / RESEARCH_DIR
    if not base.is_dir():
        return [], []
    errors: list[str] = []
    warnings: list[str] = []
    for path in sorted(base.glob("*.md")):
        name = path.relative_to(root).as_posix()
        found = inspect_research(path, today)
        if not SLUG.fullmatch(path.stem):
            errors.append(f"{name}: file name must be a lowercase hyphenated topic")
        errors.extend(f"{name}: {p}" for p in found.problems if found.status == "invalid")
        warnings.extend(f"{name}: {p}" for p in found.problems if found.status == "expired")
    return errors, warnings


def _one_line(text: str) -> str:
    return " ".join(text.split())


def render_findings(findings: list[dict[str, Any]], retrieved: date) -> str:
    items = [
        f"- **F{number}.** {_one_line(str(item['claim']))}\n"
        f"  - Source: {item['source'].strip()}\n"
        f'  - Quote: "{_one_line(str(item["quote"]))}"\n'
        f"  - Confidence: {item['confidence']}\n"
        f"  - Retrieved: {retrieved.isoformat()}"
        for number, item in enumerate(findings, start=1)
    ]
    return "\n".join(items)


def render_research(
    *,
    topic: str,
    question: str,
    created: date,
    expires: date,
    findings: list[dict[str, Any]],
    gaps: list[str],
) -> str:
    gap_lines = "\n".join(f"- {_one_line(gap)}" for gap in gaps) or "None reported."
    return fill_template(
        read_template("research.md"),
        {
            "topic": topic,
            "question_yaml": json.dumps(_one_line(question), ensure_ascii=False),
            "question": _one_line(question),
            "created": created.isoformat(),
            "expires": expires.isoformat(),
            "findings": render_findings(findings, created),
            "gaps": gap_lines,
        },
    )


def finding_problems(findings: list[dict[str, Any]]) -> list[str]:
    """Problems of the structured answer, before anything is written."""
    if not findings:
        return ["the researcher returned no findings"]
    problems = []
    for number, item in enumerate(findings, start=1):
        source = str(item.get("source", ""))
        if not re.fullmatch(_URL.pattern, source.strip()):
            problems.append(f"finding {number} has no http(s) source URL: '{source}'")
        if item.get("confidence") not in CONFIDENCES:
            problems.append(f"finding {number} has an unknown confidence")
        if not str(item.get("quote", "")).strip():
            problems.append(f"finding {number} has no quote")
    return problems
