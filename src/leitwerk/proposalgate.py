"""The proposal gate: a contract change needs an accepted proposal, checked without an LLM."""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from leitwerk import github

# Files and directories whose change must trace to an accepted proposal.
CONTRACT_PATHS: tuple[str, ...] = (
    "specs/hlr.yaml",
    "specs/requirements.yaml",
    "specs/spec.md",
    "specs/adr/",
    "specs/glossary.yaml",
    "discovery/vision.md",
)
_REFERENCE = re.compile(r"^[ \t]*Proposal:[ \t]*#(\d+)\b", re.MULTILINE | re.IGNORECASE)


@dataclass
class GuardResult:
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors


def is_contract_path(rel: str) -> bool:
    return any(rel == p or (p.endswith("/") and rel.startswith(p)) for p in CONTRACT_PATHS)


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, text=True, check=False
    )


def changed_files(root: Path, base: str, head: str) -> list[str]:
    done = _git(root, "diff", "--name-only", f"{base}...{head}")
    if done.returncode != 0:
        raise RuntimeError(f"git diff {base}...{head} failed: {done.stderr.strip()}")
    return sorted(line.strip() for line in done.stdout.splitlines() if line.strip())


def commit_messages(root: Path, base: str, head: str) -> str:
    done = _git(root, "log", "--format=%B", f"{base}..{head}")
    if done.returncode != 0:
        raise RuntimeError(f"git log {base}..{head} failed: {done.stderr.strip()}")
    return done.stdout


def referenced_proposals(*texts: str) -> list[int]:
    found = {int(n) for text in texts for n in _REFERENCE.findall(text)}
    return sorted(found)


def _check_proposal(root: Path, number: int) -> str | None:
    """None when issue N is accepted by someone who may; otherwise the reason it is not."""
    thread = github.fetch_thread(root, number)
    if "accepted" not in thread.labels:
        return f"#{number} does not carry the label `accepted`"
    setter = github.label_setter(root, number, "accepted")
    if setter is None:
        return f"#{number} has `accepted`, but no label event names who set it"
    if not github.can_write(root, setter):
        return f"#{number}: `accepted` was set by {setter}, who has no write access"
    return None


def run_guard(root: Path, base: str, head: str, pr: str) -> GuardResult:
    """Always enforcing: there is no date, no mode and no phase that relaxes the gate."""
    result = GuardResult()
    files = changed_files(root, base, head)
    touched = [f for f in files if is_contract_path(f)]
    if not touched:
        result.notes.append("No contract file changed (a lock-only diff is exempt).")
        return result
    result.errors.extend(_contract_problems(root, base, head, pr, touched))
    return result


def _contract_problems(root: Path, base: str, head: str, pr: str, touched: list[str]) -> list[str]:
    listing = ", ".join(touched)
    try:
        numbers = referenced_proposals(
            github.fetch_pr_body(root, pr), commit_messages(root, base, head)
        )
    except RuntimeError as exc:
        return [f"contract change ({listing}): cannot read the references: {exc}"]
    if not numbers:
        return [
            f"contract change ({listing}) names no proposal: add `Proposal: #N` to the PR body "
            "or a commit message (`leitwerk proposal new` opens one)"
        ]
    reasons: list[str] = []
    for number in numbers:
        try:
            reason = _check_proposal(root, number)
        except RuntimeError as exc:
            reason = f"#{number} cannot be checked: {exc}"
        if reason is None:
            return []
        reasons.append(reason)
    return [f"contract change ({listing}) has no accepted proposal: {'; '.join(reasons)}"]
