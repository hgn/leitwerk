"""Triage of the quality check: evidence per REQ and the test maturity rating in batches.

The evidence is plain text search and counting, no agent. The rating is one agent run per batch of
REQs (skill `rate-test-maturity`). Leitwerk knows no language: a test is any file under
`tests/component`, `tests/scenarios` or `implementation/` that names the exact REQ ID.
"""

from __future__ import annotations

import subprocess
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from leitwerk import phasechecks as pc
from leitwerk.checkflow import CheckError, RoleRunner
from leitwerk.debt import collect_shortcuts
from leitwerk.models import DerivedRequirement, HoldoutManifest
from leitwerk.testfirst import REQ_ID_RE

TEST_DIRS = ("tests/component", "tests/scenarios")
SOURCE_DIR = "implementation"
MAX_FILE_BYTES = 1_000_000
CONTEXT_BEFORE = 2  # lines above a mention of the REQ ID (the tag sits above its test)
CONTEXT_AFTER = 24
EXCERPT_LIMIT = 4000  # characters of excerpts per REQ
FILE_EXCERPT_LIMIT = 1500  # characters of excerpts per file


@dataclass
class Evidence:
    """What the text search finds for one REQ."""

    tests: list[str] = field(default_factory=list)  # test files naming the REQ
    sources: list[str] = field(default_factory=list)  # other files under implementation/
    holdout: list[str] = field(default_factory=list)  # holdout test IDs
    deferred: list[str] = field(default_factory=list)  # open `deferred` issues, "#12"
    shortcuts: int = 0
    excerpts: list[tuple[str, str]] = field(default_factory=list)  # (path, text)


def _is_test_path(path: str) -> bool:
    """True for files of the test directories, and for files under implementation/ that carry
    `test` in a directory or file name (the one naming habit that holds across languages)."""
    return path.startswith(TEST_DIRS) or "test" in path.lower()


def _tracked_files(root: Path) -> list[str]:
    proc = subprocess.run(
        ["git", "-C", str(root), "ls-files", "-z", "--", *TEST_DIRS, SOURCE_DIR],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise CheckError(f"git ls-files failed: {proc.stderr.strip()}")
    return sorted(name for name in proc.stdout.split("\0") if name)


def _read_text(path: Path) -> str | None:
    """File text, or None for a missing, huge or binary file."""
    try:
        if path.stat().st_size > MAX_FILE_BYTES:
            return None
        data = path.read_bytes()
    except OSError:
        return None
    return None if b"\0" in data[:8192] else data.decode("utf-8", errors="replace")


def excerpt(text: str, req_id: str, limit: int) -> str:
    """Lines around each mention of the REQ ID, merged, cut at `limit` characters."""
    lines = text.splitlines()
    spans: list[list[int]] = []
    for index, line in enumerate(lines):
        if req_id not in line:
            continue
        start, end = max(0, index - CONTEXT_BEFORE), min(len(lines), index + CONTEXT_AFTER + 1)
        if spans and start <= spans[-1][1]:
            spans[-1][1] = end
        else:
            spans.append([start, end])
    out = "\n...\n".join("\n".join(lines[start:end]) for start, end in spans)
    return out if len(out) <= limit else out[:limit].rstrip() + "\n... (cut)"


def holdout_tests(root: Path) -> dict[str, list[str]]:
    """Holdout test IDs per REQ, when the manifest is readable here. Else nothing."""
    proc = subprocess.run(
        ["git", "-C", str(root), "show", "holdout/main:manifest.yaml"],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0 or not proc.stdout.strip():
        return {}
    try:
        manifest = HoldoutManifest.model_validate(yaml.safe_load(proc.stdout) or {})
    except (yaml.YAMLError, ValueError):
        return {}
    found: dict[str, list[str]] = {}
    for entry in manifest.tests:
        for req_id in entry.req_ids:
            found.setdefault(req_id, []).append(entry.test_id)
    return {req_id: sorted(ids) for req_id, ids in found.items()}


def _shortcut_counts(root: Path, mentions: dict[str, set[str]]) -> dict[str, int]:
    """`shortcut:` markers per REQ. A marker names no REQ, so it counts for every REQ that the
    same file names (a file without any REQ ID maps to nothing and is skipped)."""
    try:
        markers = collect_shortcuts(root)
    except RuntimeError:
        return {}
    counts: dict[str, int] = {}
    for marker in markers:
        for req_id in mentions.get(marker.path, ()):
            counts[req_id] = counts.get(req_id, 0) + 1
    return counts


def collect_evidence(
    root: Path, req_ids: list[str], deferred: dict[str, list[str]]
) -> dict[str, Evidence]:
    """Evidence for each REQ of `req_ids`. Deterministic: sorted files, no agent."""
    wanted = set(req_ids)
    evidence = {req_id: Evidence(deferred=list(deferred.get(req_id, []))) for req_id in req_ids}
    texts: dict[str, str] = {}
    mentions: dict[str, set[str]] = {}
    for rel in _tracked_files(root):
        text = _read_text(root / rel)
        if text is None:
            continue
        named = set(REQ_ID_RE.findall(text)) & wanted
        if named:
            texts[rel] = text
            mentions[rel] = named
    for rel in sorted(texts):
        is_test = _is_test_path(rel)
        for req_id in sorted(mentions[rel]):
            (evidence[req_id].tests if is_test else evidence[req_id].sources).append(rel)
            if is_test:
                evidence[req_id].excerpts.append((rel, texts[rel]))
    for req_id, item in evidence.items():
        budget = EXCERPT_LIMIT
        kept = []
        for rel, text in item.excerpts:
            if budget <= 0:
                break
            cut = excerpt(text, req_id, min(FILE_EXCERPT_LIMIT, budget))
            kept.append((rel, cut))
            budget -= len(cut)
        item.excerpts = kept
    for req_id, ids in holdout_tests(root).items():
        if req_id in evidence:
            evidence[req_id].holdout = ids
    for req_id, count in _shortcut_counts(root, mentions).items():
        if req_id in evidence:
            evidence[req_id].shortcuts = count
    return evidence


def _req_block(req: DerivedRequirement, item: Evidence, cases: list[str]) -> str:
    lines = [
        f"## {req.id}: {req.title}",
        f"Statement: {req.statement}",
        f"Criterion: {req.criterion}",
        f"Evidence: {len(item.tests)} test file(s) name it, {len(item.holdout)} holdout test(s), "
        f"{len(item.deferred)} open deferred issue(s), {item.shortcuts} shortcut marker(s).",
    ]
    if item.tests:
        lines.append(f"Test files: {', '.join(item.tests)}")
    if item.holdout:
        lines.append(f"Holdout tests: {', '.join(item.holdout)}")
    if item.deferred:
        lines.append(f"Open deferred issues: {', '.join(item.deferred)}")
    if cases:
        lines.append("Test cases of the concept check:")
        lines.extend(f"- {case}" for case in cases)
    for rel, text in item.excerpts:
        lines.append(f"Excerpt of {rel}:\n```\n{text}\n```")
    return "\n".join(lines)


def rating_prompt(
    reqs: list[DerivedRequirement], evidence: dict[str, Evidence], checks: pc.PhaseChecks
) -> str:
    blocks = [_req_block(req, evidence[req.id], pc.test_cases(checks, req.id)) for req in reqs]
    return (
        f"Quality check, test maturity rating of {len(reqs)} built REQ(s). Follow the skill "
        "rate-test-maturity: rate each REQ below as `sufficient`, `gaps` or `none` and answer "
        "once per REQ.\n\n" + "\n\n".join(blocks)
    )


def batches(items: list[str], size: int) -> list[list[str]]:
    return [items[start : start + size] for start in range(0, len(items), size)]


def rate_batches(
    wt: Path,
    reqs: list[DerivedRequirement],
    evidence: dict[str, Evidence],
    checks: pc.PhaseChecks,
    hashes: dict[str, str],
    *,
    size: int,
    runner: RoleRunner,
    say: Callable[[str], None],
) -> None:
    """Rate `reqs` in batches of `size` and store each answer in `checks.ratings`.

    A finished batch stays in `checks` when a later one raises (a quota pause), so the caller
    saves what is done. A REQ the answer leaves out or rates with an unknown word stays unrated
    and is asked again on the next run.
    """
    by_id = {req.id: req for req in reqs}
    groups = batches([req.id for req in reqs], size)
    for number, group in enumerate(groups, 1):
        say(f"[rating {number}/{len(groups)}] {len(group)} REQ(s): test maturity")
        prompt = rating_prompt([by_id[rid] for rid in group], evidence, checks)
        answer = runner(wt, "reviewer", "rate-test-maturity", prompt)
        if answer.get("status") == "halt":
            raise CheckError(f"the reviewer halted on the rating: {answer.get('summary', '')}")
        for row in answer.get("ratings", []) or []:
            record_rating(checks, hashes, evidence, group, row)


def record_rating(
    checks: pc.PhaseChecks,
    hashes: dict[str, str],
    evidence: dict[str, Evidence],
    group: list[str],
    row: dict[str, Any],
) -> None:
    req_id = str(row.get("req_id", ""))
    rating = str(row.get("rating", ""))
    if req_id not in group or rating not in pc.RATINGS:
        return
    item = evidence[req_id]
    checks.ratings[req_id] = pc.RatingEntry(
        hash=hashes[req_id],
        rating=rating,
        reason=" ".join(str(row.get("reason", "")).split()),
        missing=[str(text) for text in row.get("missing", []) or []],
        tests=len(item.tests),
        holdout=len(item.holdout),
        deferred=len(item.deferred),
        shortcuts=item.shortcuts,
    )


def rating_split(
    checks: pc.PhaseChecks, hashes: dict[str, str], req_ids: list[str]
) -> dict[str, int]:
    """Counts of valid ratings among `req_ids`, plus `unrated`."""
    counts = {name: 0 for name in pc.RATINGS}
    counts["unrated"] = 0
    for req_id in req_ids:
        entry = pc.valid_rating(checks, hashes, req_id)
        counts["unrated" if entry is None else entry.rating] += 1
    return counts
