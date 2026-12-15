"""Test-first rules for tickets: when the test author runs and what the merge gate demands.

The trigger (before implementation) looks at the issue only. The merge gate additionally looks at
the diff: with `contract_paths` configured, only PRs that touch one of them are checked.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

from leitwerk.config import factory_state_dir, load_implementation_profile
from leitwerk.github import fetch_issue
from leitwerk.implementation import run_steps
from leitwerk.models import TicketTestFirst

COMPONENT_DIR = "tests/component"
BLIND_METRIC = "blind_component_requirements"
REQ_ID_RE = re.compile(r"\bREQ-\d{4}\b")
_CLOSES_RE = re.compile(r"\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)\s+#(\d+)", re.IGNORECASE)


def load_test_first(root: Path) -> TicketTestFirst:
    """The project's `[implementation.test_first]`; defaults when there is no profile."""
    if not (factory_state_dir(root) / "config/implementation.toml").is_file():
        return TicketTestFirst()
    return load_implementation_profile(root).implementation.test_first


def requirement_ids(text: str) -> list[str]:
    return sorted(set(REQ_ID_RE.findall(text)))


def closing_issue(pr_body: str) -> str | None:
    """Issue number a PR body closes ("Closes #12"), or None."""
    match = _CLOSES_RE.search(pr_body)
    return match.group(1) if match else None


def should_run(cfg: TicketTestFirst, labels: tuple[str, ...], body: str) -> bool:
    """True when the issue is a new-behavior ticket that needs blind component tests."""
    if not cfg.enabled or cfg.waiver_label in labels:
        return False
    return bool(set(cfg.labels) & set(labels)) or bool(requirement_ids(body))


def touches_contract(cfg: TicketTestFirst, changed: list[str]) -> bool:
    if not cfg.contract_paths:
        return True
    prefixes = [p.strip("/") for p in cfg.contract_paths]
    return any(f == p or f.startswith(f"{p}/") for f in changed for p in prefixes)


def touched_component_tests(changed: list[str]) -> list[str]:
    return sorted(f for f in changed if f.startswith(f"{COMPONENT_DIR}/"))


def guard_component_tests(changed: list[str]) -> None:
    """The implementer never writes component tests; the test author owns them."""
    touched = touched_component_tests(changed)
    if touched:
        msg = (
            f"implementer changed read-only component tests: {', '.join(touched)}. "
            "Component tests belong to the test author; restore them and fix the code instead."
        )
        raise PermissionError(msg)


def blind_requirement_ids(root: Path) -> set[str]:
    """Requirement IDs mentioned in any file under tests/component."""
    found: set[str] = set()
    base = root / COMPONENT_DIR
    if not base.is_dir():
        return found
    for path in sorted(base.rglob("*")):
        if path.is_file():
            found.update(REQ_ID_RE.findall(path.read_text(encoding="utf-8", errors="replace")))
    return found


def missing_requirement_ids(root: Path, issue_body: str) -> list[str]:
    covered = blind_requirement_ids(root)
    return [rid for rid in requirement_ids(issue_body) if rid not in covered]


def gate_message(missing: list[str]) -> str:
    return f"No blind component test for {', '.join(missing)} (tests/component)"


def pr_blocker(root: Path, issue: str, *, base: str = "origin/main", head: str = "HEAD") -> str:
    """Merge gate: failure text when the PR of `issue` lacks blind tests, else an empty string."""
    cfg = load_test_first(root)
    ticket = fetch_issue(root, issue)
    if not should_run(cfg, ticket.labels, ticket.body):
        return ""
    proc = subprocess.run(
        ["git", "-C", str(root), "diff", "--name-only", f"{base}...{head}"],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0 or not touches_contract(cfg, proc.stdout.split("\n")):
        return ""
    missing = missing_requirement_ids(root, ticket.body)
    return gate_message(missing) if missing else ""


def red_check_warning(root: Path) -> str:
    """Run the component_test stage once; a warning when nothing fails before implementation."""
    steps = load_implementation_profile(root).commands.steps("component_test")
    if not steps:
        return ""
    report = run_steps(root, [("component_test", argv) for argv in steps], capture_output=True)
    if report.ok and not report.skipped:
        return "WARNING: component tests all pass before implementation; they prove nothing yet"
    return ""
