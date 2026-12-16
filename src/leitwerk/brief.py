"""Initiative briefs: the result of `leitwerk shape`, one file per shaped proposal."""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path

import yaml

from leitwerk.config import parse_yaml_frontmatter
from leitwerk.discovery import (
    INITIATIVES_DIR,
    OPEN_MARKER,
    RESEARCH_DIR,
    fill_template,
    read_template,
)
from leitwerk.proposal import (
    PACKAGE_MARKER,
    ROUTES,
    ChangePackage,
    ProposalError,
    parse_package,
    render_package,
)

SECTIONS: tuple[str, ...] = (
    "Source",
    "Frame",
    "Placement",
    "Impact",
    "Slices",
    "Cost",
    "Evidence",
    "Recommendation",
    "Change package",
)
RECOMMENDATIONS: tuple[str, ...] = (
    "go",
    "go with slice 1",
    "spike first",
    "more discovery",
    "park",
    "no",
)
MIN_SLICES, MAX_SLICES = 2, 5
_HEADING = re.compile(r"^## (.+?)\s*$", re.MULTILINE)
_SLICE_HEADING = re.compile(r"^### ", re.MULTILINE)
_RESEARCH_LINK = re.compile(r"research/([A-Za-z0-9][A-Za-z0-9-]*)\.md")
_PACKAGE_BLOCK = re.compile(r"```yaml\n" + re.escape(PACKAGE_MARKER) + r"\n.*?```", re.DOTALL)


def render_brief(*, proposal: int, title: str, created: date, package: ChangePackage) -> str:
    """The skeleton of a brief: every section is an open marker, the package is pre-filled."""
    block = render_package(package)
    inner = block.removeprefix("```yaml\n" + PACKAGE_MARKER + "\n").removesuffix("```").rstrip()
    return fill_template(
        read_template("initiative.md"),
        {
            "proposal": str(proposal),
            "title": title,
            "created": created.isoformat(),
            "change_package": inner,
        },
    )


def replace_package_block(text: str, package: ChangePackage) -> str:
    """Put a recomputed package (route, overlaps) back into the brief."""
    return _PACKAGE_BLOCK.sub(lambda _m: render_package(package), text, count=1)


def split_sections(text: str) -> dict[str, str]:
    """Body of every level-2 section by heading; the frontmatter and title are skipped."""
    matches = list(_HEADING.finditer(text))
    sections: dict[str, str] = {}
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        sections.setdefault(match.group(1), text[match.end() : end])
    return sections


def recommendation_of(section: str) -> str:
    """The first non-empty line of the Recommendation section, without markup."""
    for line in section.splitlines():
        stripped = line.strip()
        if stripped:
            return stripped.strip("`*_ ").lower()
    return ""


def brief_package(text: str) -> ChangePackage | None:
    return parse_package(split_sections(text).get("Change package", ""))


def validate_brief(root: Path, path: Path) -> list[str]:
    """Every problem of one brief, each naming the file and the section."""
    name = path.relative_to(root).as_posix()
    try:
        frontmatter, _body = parse_yaml_frontmatter(path)
    except (ValueError, yaml.YAMLError) as exc:
        return [f"{name}: {exc}"]
    errors: list[str] = []
    proposal = frontmatter.get("proposal")
    if not isinstance(proposal, int) or isinstance(proposal, bool):
        errors.append(f"{name}: frontmatter needs `proposal: <issue number>`")
    text = path.read_text(encoding="utf-8")
    sections = split_sections(text)
    errors.extend(f"{name}: missing section '## {s}'" for s in SECTIONS if s not in sections)
    left = text.count(OPEN_MARKER)
    if left:
        errors.append(f"{name}: {left} {OPEN_MARKER} marker(s) left, answer or mark as unknown")
    if "Slices" in sections:
        count = len(_SLICE_HEADING.findall(sections["Slices"]))
        if not MIN_SLICES <= count <= MAX_SLICES:
            errors.append(
                f"{name}: Slices has {count} slice(s) (### headings), need {MIN_SLICES} to "
                f"{MAX_SLICES}"
            )
    if "Recommendation" in sections:
        value = recommendation_of(sections["Recommendation"])
        if value not in RECOMMENDATIONS:
            allowed = ", ".join(RECOMMENDATIONS)
            errors.append(
                f"{name}: Recommendation must start with exactly one of: {allowed} (got '{value}')"
            )
    for topic in sorted(set(_RESEARCH_LINK.findall(sections.get("Evidence", "")))):
        if not (root / RESEARCH_DIR / f"{topic}.md").is_file():
            errors.append(f"{name}: Evidence links {RESEARCH_DIR}/{topic}.md, which does not exist")
    if "Change package" in sections:
        errors.extend(_package_errors(name, sections["Change package"], proposal))
    return errors


def _package_errors(name: str, section: str, proposal: object) -> list[str]:
    try:
        package = parse_package(section)
    except ProposalError as exc:
        return [f"{name}: {exc}"]
    if package is None:
        return [f"{name}: Change package has no `{PACKAGE_MARKER}` yaml block"]
    errors: list[str] = []
    if isinstance(proposal, int) and package.proposal != proposal:
        errors.append(
            f"{name}: change package is for proposal #{package.proposal}, the brief for #{proposal}"
        )
    if package.route not in ROUTES:
        errors.append(f"{name}: change package route '{package.route}' is not one of {ROUTES}")
    return errors


def validate_briefs(root: Path) -> list[str]:
    base = root / INITIATIVES_DIR
    if not base.is_dir():
        return []
    errors: list[str] = []
    for path in sorted(base.glob("*.md")):
        errors.extend(validate_brief(root, path))
    return errors
