"""Proposals: change packages, routing, overlaps and the accepted HLR drafts.

A proposal is a GitHub issue with the label `proposal`. Triage answers one question per level
and ends in a change package, posted as an issue comment with a machine-readable YAML block.
"""

from __future__ import annotations

import re
import subprocess
import tempfile
import textwrap
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

import yaml
from pydantic import Field, ValidationError

from leitwerk.gitcommit import git_commit, off_hours_enabled
from leitwerk.github import IssueThread
from leitwerk.models import HighLevelRequirement, HlrFile, StrictModel

PACKAGE_MARKER = "# leitwerk:change-package"
_PACKAGE_RE = re.compile(r"```yaml\n" + re.escape(PACKAGE_MARKER) + r"\n(.*?)```", re.DOTALL)

# Order of the eight level questions of the triage.
LEVELS: tuple[str, ...] = ("vision", "hlr", "req", "spec", "adr", "glossary", "events", "ticket")
# Levels that live in the contract or the vision. A change there waits for the next freeze.
CONTRACT_LEVELS: frozenset[str] = frozenset({"vision", "hlr", "req", "spec", "adr", "glossary"})
ROUTES: tuple[str, ...] = ("discover", "shape", "baseline", "ticket", "park")
SHAPE_REQ_LIMIT = 3

ROUTE_HINTS: dict[str, str] = {
    "shape": "large change: `leitwerk shape {n}` writes the brief, then the baseline candidate",
    "baseline": "baseline candidate: `leitwerk proposal accept {n}`, the specifier takes it",
    "ticket": "contract unchanged: `leitwerk proposal accept {n}`, then `leitwerk task`",
    "park": "parked on an open question: answer it, then `leitwerk proposal triage {n}`",
}


class ProposalError(RuntimeError):
    """A proposal command cannot continue; the message says what to do."""


def discover_command(root: Path, number: int) -> str:
    """Choose catch-up when the empty vision already has a contract to draw from."""
    path = root / "specs/hlr.yaml"
    try:
        hlrs = HlrFile.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")) or {})
    except (OSError, yaml.YAMLError, ValueError):
        hlrs = HlrFile()
    mode = " --catch-up" if hlrs.hlr else ""
    return f"leitwerk discover{mode} --proposal {number}"


class Touch(StrictModel):
    # `add` is a count or the names of the new items (new glossary terms, for example).
    add: int | list[str] = 0
    change: list[str] = Field(default_factory=list)


class HlrDraft(StrictModel):
    id: str | None = None
    title: str = Field(min_length=3)
    statement: str = Field(min_length=5)
    # Further origins (VIS-G<n>, INIT-<slug>); accept always adds PROP-<proposal>.
    source: list[str] = Field(default_factory=list)


class ChangePackage(StrictModel):
    proposal: int
    levels: list[str] = Field(default_factory=list)
    touches: dict[str, Touch] = Field(default_factory=dict)
    route: str
    overlaps: list[str] = Field(default_factory=list)  # PROP-N of open proposals on the same IDs
    hlr_drafts: list[HlrDraft] = Field(default_factory=list)
    non_goals: list[str] = Field(default_factory=list)
    open_question: str = ""

    @property
    def touches_contract(self) -> bool:
        return bool(CONTRACT_LEVELS & set(self.levels)) or bool(self.hlr_drafts)

    def touched(self) -> set[str]:
        """IDs and (level, name) pairs of new items this package touches, for overlap checks."""
        found: set[str] = set()
        for level, touch in self.touches.items():
            found.update(touch.change)
            if isinstance(touch.add, list):
                found.update(f"{level}:{name}" for name in touch.add)
        found.update(draft.id for draft in self.hlr_drafts if draft.id)
        return found


def _count(touch: Touch) -> int:
    return (touch.add if isinstance(touch.add, int) else len(touch.add)) + len(touch.change)


def choose_route(
    levels: list[str], touches: dict[str, Touch], *, model_empty: bool, open_question: str
) -> str:
    """The highest level touched and the size pick the path (design: Route)."""
    if model_empty:
        return "discover"
    if open_question.strip():
        return "park"
    touched = set(levels)
    req_size = _count(touches["req"]) if "req" in touches else 0
    if {"vision", "hlr", "adr"} & touched or req_size > SHAPE_REQ_LIMIT:
        return "shape"
    if {"req", "spec", "glossary", "events"} & touched:
        return "baseline"
    return "ticket"


def find_overlaps(package: ChangePackage, others: dict[int, ChangePackage]) -> list[str]:
    mine = package.touched()
    return [
        f"PROP-{number}"
        for number, other in sorted(others.items())
        if number != package.proposal and mine & other.touched()
    ]


def render_package(package: ChangePackage) -> str:
    """The fenced YAML block: short facts in flow style, the HLR drafts in block style."""

    def flow(value: Any) -> str:
        return yaml.safe_dump(
            value, default_flow_style=True, allow_unicode=True, width=10_000
        ).strip()

    lines = [
        f"proposal: {package.proposal}",
        f"levels: {flow(package.levels)}",
        "touches:" if package.touches else "touches: {}",
        *(
            f"  {level}: {flow(touch.model_dump(mode='json'))}"
            for level, touch in package.touches.items()
        ),
        f"route: {package.route}",
        f"overlaps: {flow(package.overlaps)}",
    ]
    text = "\n".join(lines) + "\n"
    extra: dict[str, Any] = {}
    if package.hlr_drafts:
        extra["hlr_drafts"] = [
            d.model_dump(mode="json", exclude_defaults=True) for d in package.hlr_drafts
        ]
    if package.non_goals:
        extra["non_goals"] = package.non_goals
    if package.open_question:
        extra["open_question"] = package.open_question
    if extra:
        text += yaml.safe_dump(extra, default_flow_style=False, sort_keys=False, allow_unicode=True)
    return f"```yaml\n{PACKAGE_MARKER}\n{text}```"


def parse_package(comment: str) -> ChangePackage | None:
    """The change package of a comment, or None when it carries no package block."""
    match = _PACKAGE_RE.search(comment)
    if match is None:
        return None
    try:
        return ChangePackage.model_validate(yaml.safe_load(match.group(1)))
    except (yaml.YAMLError, ValidationError) as exc:
        raise ProposalError(f"the change package block is invalid: {exc}") from None


def latest_package(thread: IssueThread) -> ChangePackage | None:
    """The newest valid package comment: a later triage replaces the earlier one."""
    for comment in reversed(thread.comments):
        package = parse_package(comment)
        if package is not None:
            return package
    return None


def package_comment(prose: str, package: ChangePackage) -> str:
    return f"{prose.strip()}\n\n{render_package(package)}\n"


def state_of(labels: Iterable[str], state: str) -> str:
    """open, parked, accepted, rejected or closed, from the labels and the issue state."""
    found = set(labels)
    for label in ("rejected", "accepted", "parked"):
        if label in found:
            return label
    return "closed" if state == "CLOSED" else "open"


def proposal_state(thread: IssueThread) -> str:
    return state_of(thread.labels, thread.state)


def slugify(title: str, limit: int = 40) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:limit].strip("-")
    return slug or "change"


def branch_name(thread: IssueThread) -> str:
    return f"proposal/{thread.number}-{slugify(thread.title)}"


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, text=True, check=False
    )


def _next_hlr_number(existing: list[str]) -> int:
    numbers = [int(i.split("-")[1]) for i in existing if re.fullmatch(r"HLR-\d{4}", i)]
    return max(numbers, default=0) + 1


def _scalar(text: str) -> str:
    """One plain or quoted YAML scalar on a single line."""
    dumped = yaml.safe_dump(text, allow_unicode=True, width=10**6)
    return dumped.removesuffix("...\n").strip()


def _render_hlr(entry: Mapping[str, Any], pad: str) -> list[str]:
    lines = [f"{pad}- id: {entry['id']}", f"{pad}  title: {_scalar(entry['title'])}"]
    lines.append(f"{pad}  statement: >-")
    lines += textwrap.wrap(
        entry["statement"],
        width=80,
        initial_indent=f"{pad}    ",
        subsequent_indent=f"{pad}    ",
        break_long_words=False,
        break_on_hyphens=False,
    )
    if entry.get("source"):
        lines.append(f"{pad}  source:")
        lines += [f"{pad}    - {_scalar(item)}" for item in entry["source"]]
    return lines


def _edit_in_place(
    raw: str,
    old: Sequence[HighLevelRequirement],
    entries: Sequence[Mapping[str, Any]],
    old_goals: Sequence[str],
    goals: Sequence[str],
) -> str | None:
    """Change only the lines of new or changed entries, so that the diff shows the contract
    change and nothing else. None when the layout is not a plain block list; the caller also
    compares the parsed result and falls back to a full dump."""
    root = yaml.compose(raw, Loader=yaml.SafeLoader)
    if not isinstance(root, yaml.MappingNode):
        return None
    lists = {key.value: node for key, node in root.value if isinstance(node, yaml.SequenceNode)}
    lines = raw.splitlines()

    def span(node: yaml.Node) -> tuple[int, int]:
        end = node.end_mark.line
        # A plain scalar ends inside its last line, a block ends where the next token starts.
        if end < len(lines) and lines[end][: node.end_mark.column].strip():
            end += 1
        while end > node.start_mark.line + 1 and (
            not lines[end - 1].strip() or lines[end - 1].lstrip().startswith("#")
        ):
            end -= 1
        return node.start_mark.line, end

    edits: list[tuple[int, int, list[str]]] = []
    hlrs = lists.get("hlr")
    if hlrs is None or hlrs.flow_style or not hlrs.value or len(hlrs.value) != len(old):
        return None
    first = lines[hlrs.value[0].start_mark.line]
    pad = first[: len(first) - len(first.lstrip())]
    spans = [span(node) for node in hlrs.value]
    for item, entry, (start, end) in zip(old, entries, spans, strict=False):
        if item.model_dump(exclude_defaults=True) != entry:
            edits.append((start, end, _render_hlr(entry, pad)))
    added: list[str] = []
    for entry in entries[len(old) :]:
        added += ["", *_render_hlr(entry, pad)]
    edits.append((spans[-1][1], spans[-1][1], added))

    new_goals = goals[len(old_goals) :]
    if new_goals:
        node = lists.get("non_goals")
        if node is None or node.flow_style or not node.value:
            if "non_goals" in {key.value for key, _ in root.value}:
                return None
            edits.append(
                (len(lines), len(lines), ["", "non_goals:", *(f"  - {_scalar(g)}" for g in goals)])
            )
        else:
            line = lines[node.value[0].start_mark.line]
            goal_pad = line[: len(line) - len(line.lstrip())]
            end = span(node.value[-1])[1]
            edits.append((end, end, [f"{goal_pad}- {_scalar(g)}" for g in new_goals]))
    for start, end, text in sorted(edits, key=lambda edit: edit[0], reverse=True):
        lines[start:end] = text
    return "\n".join(lines) + "\n"


def _hlr_text(path: Path, package: ChangePackage) -> str:
    """specs/hlr.yaml with the accepted drafts; the lines of all other entries stay as they are."""
    raw = path.read_text(encoding="utf-8")
    header = "".join(line + "\n" for line in raw.splitlines() if line.startswith("#"))
    current = HlrFile.model_validate(yaml.safe_load(raw) or {})
    taken = [item.id for item in current.hlr]
    entries = [item.model_dump(exclude_defaults=True) for item in current.hlr]
    number = _next_hlr_number(taken)
    hlr_touch = package.touches.get("hlr")
    changed = set(hlr_touch.change) if hlr_touch else set()
    origin = f"PROP-{package.proposal}"
    for draft in package.hlr_drafts:
        if draft.id is None:
            draft_id = f"HLR-{number:04d}"
            number += 1
        else:
            draft_id = draft.id
        if draft_id in taken and draft_id in changed:
            # A declared change rewrites the wording of the existing HLR and keeps its sources.
            entry = entries[taken.index(draft_id)]
            old_source = list(entry.get("source", []))
            entry["title"] = draft.title
            entry["statement"] = draft.statement
            entry["source"] = [
                *old_source,
                *(s for s in [*draft.source, origin] if s not in old_source),
            ]
            continue
        if draft_id in taken:
            raise ProposalError(f"{draft_id} of the draft already exists in specs/hlr.yaml")
        taken.append(draft_id)
        source = [*draft.source, *([] if origin in draft.source else [origin])]
        entries.append(
            {"id": draft_id, "title": draft.title, "statement": draft.statement, "source": source}
        )
    non_goals = [*current.non_goals, *(g for g in package.non_goals if g not in current.non_goals)]
    body: dict[str, Any] = {"hlr": entries}
    if non_goals:
        body["non_goals"] = non_goals
    HlrFile.model_validate(body)
    kept = _edit_in_place(raw, current.hlr, entries, current.non_goals, non_goals)
    if kept is not None and yaml.safe_load(kept) == body:
        return kept
    dumped = yaml.safe_dump(body, sort_keys=False, allow_unicode=True, width=100)
    return header + dumped


def add_branch_worktree(root: Path, branch: str, path: Path, *, detach: bool = False) -> None:
    """Check out the proposal branch in a new worktree; create it from origin/main if needed.

    With `detach` the worktree starts detached from the branch (or the base) and creates
    nothing in the repository, so whatever happens inside it can be thrown away.
    """
    exists = _git(root, "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}").returncode == 0
    has_origin_main = _git(root, "rev-parse", "--verify", "--quiet", "origin/main").returncode == 0
    base = branch if exists else ("origin/main" if has_origin_main else "HEAD")
    if detach:
        args = ["worktree", "add", "--detach", str(path), base]
    elif exists:
        args = ["worktree", "add", str(path), branch]
    else:
        args = ["worktree", "add", "-b", branch, str(path), base]
    result = _git(root, *args)
    if result.returncode:
        raise ProposalError(f"cannot create worktree for {branch}: {result.stderr.strip()}")


def write_hlr_drafts(root: Path, thread: IssueThread, package: ChangePackage) -> str:
    """Commit the accepted drafts verbatim on the proposal branch; return the branch name.

    The commit is made by the local Git user in a temporary worktree, so the checkout of the
    human stays where it is.
    """
    branch = branch_name(thread)
    with tempfile.TemporaryDirectory(prefix="leitwerk-proposal-") as tmp:
        wt = Path(tmp) / "wt"
        add_branch_worktree(root, branch, wt)
        try:
            hlr_path = wt / "specs/hlr.yaml"
            hlr_path.write_text(_hlr_text(hlr_path, package), encoding="utf-8")
            _git(wt, "add", "specs/hlr.yaml")
            message = (
                f"specs: add HLRs accepted in proposal #{thread.number}\n\n"
                "The human accepted the HLR drafts of the change package. The text is the\n"
                "accepted wording, typed by `leitwerk proposal accept`.\n\n"
                f"Proposal: #{thread.number}\n"
            )
            try:
                git_commit(wt, ["-s", "-m", message], off_hours=off_hours_enabled(root))
            except subprocess.CalledProcessError as exc:
                raise ProposalError(f"git commit failed: {exc.stderr.strip()}") from None
        finally:
            _git(root, "worktree", "remove", "--force", str(wt))
    return branch
