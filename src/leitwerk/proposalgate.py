"""The proposal gate: a contract change needs an accepted proposal, checked without an LLM."""

from __future__ import annotations

import re
import subprocess
import tomllib
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

from leitwerk import github
from leitwerk.config import factory_state_dir, load_budgets_config
from leitwerk.models import BudgetsConfig

# Files and directories whose change must trace to an accepted proposal.
CONTRACT_PATHS: tuple[str, ...] = (
    "specs/hlr.yaml",
    "specs/requirements.yaml",
    "specs/spec.md",
    "specs/adr/",
    "specs/glossary.yaml",
    "discovery/vision.md",
)
WARN_DAYS = 14
_REFERENCE = re.compile(r"^[ \t]*Proposal:[ \t]*#(\d+)\b", re.MULTILINE | re.IGNORECASE)
_GATE_KEY = "proposal_gate"
_SINCE_KEY = "proposal_gate_since"
_DISCOVERY_SECTION = re.compile(r"^\[discovery\][ \t]*\n.*?(?=^\[|\Z)", flags=re.M | re.S)


def today() -> date:
    """Calendar day for the warn period; a function so tests can pin it."""
    return date.today()


@dataclass
class GuardResult:
    mode: str = "enforce"
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors


def is_contract_path(rel: str) -> bool:
    return any(rel == p or (p.endswith("/") and rel.startswith(p)) for p in CONTRACT_PATHS)


def effective_mode(config: BudgetsConfig, now: date) -> tuple[str, str]:
    """(mode, reason). Maintain always enforces; warn runs out two weeks after the stored day."""
    if config.phase.current == "maintain":
        return "enforce", "phase maintain"
    if config.discovery.proposal_gate == "enforce":
        return "enforce", "proposal_gate = enforce"
    since = config.discovery.proposal_gate_since
    if since is None:
        return "warn", "no proposal_gate_since stored, run `leitwerk upgrade`"
    switch = since + timedelta(days=WARN_DAYS)
    if now >= switch:
        return "enforce", f"warn period ended {switch.isoformat()}"
    return "warn", f"warn period ends {switch.isoformat()}"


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


def config_at(root: Path, base: str) -> BudgetsConfig:
    """Budgets as the base branch has them, so a PR cannot loosen its own gate."""
    rel = (factory_state_dir(root) / "config/budgets.toml").relative_to(root).as_posix()
    shown = _git(root, "show", f"{base}:{rel}")
    if shown.returncode != 0:
        return load_budgets_config(root)
    try:
        return BudgetsConfig.model_validate(tomllib.loads(shown.stdout))
    except (tomllib.TOMLDecodeError, ValueError):
        return load_budgets_config(root)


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
    config = config_at(root, base)
    mode, reason = effective_mode(config, today())
    result = GuardResult(mode=mode)
    result.notes.append(f"Proposal gate mode: {mode} ({reason}).")
    files = changed_files(root, base, head)
    touched = [f for f in files if is_contract_path(f)]
    if not touched:
        result.notes.append("No contract file changed (a lock-only diff is exempt).")
        return result
    problems = _contract_problems(root, base, head, pr, touched)
    sink = result.errors if mode == "enforce" else result.warnings
    sink.extend(problems)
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


def ensure_gate_keys(root: Path, now: date | None = None) -> bool:
    """Store the switch day in [discovery] once; later runs and edited values stay as they are."""
    path = factory_state_dir(root) / "config/budgets.toml"
    text = path.read_text(encoding="utf-8")
    section = _DISCOVERY_SECTION.search(text)
    if section is not None and _SINCE_KEY in section.group(0):
        return False
    stamp = (now or today()).isoformat()
    lines = (
        "# Contract changes need an accepted proposal. warn becomes enforce two weeks after the\n"
        "# day below; the maintain phase always enforces.\n"
        f'{_GATE_KEY} = "warn"\n'
        f'{_SINCE_KEY} = "{stamp}"\n'
    )
    if section is None:
        sep = "" if not text or text.endswith("\n\n") else ("\n" if text.endswith("\n") else "\n\n")
        path.write_text(f"{text}{sep}[discovery]\n{lines}", encoding="utf-8")
        return True
    body = section.group(0)
    if re.search(rf"^{_GATE_KEY}\s*=", body, flags=re.M):
        lines = f'{_SINCE_KEY} = "{stamp}"\n'
    content = body.rstrip("\n")
    separator = body[len(content) :][1:]  # blank lines before the next table
    path.write_text(
        text[: section.start()] + content + "\n" + lines + separator + text[section.end() :],
        encoding="utf-8",
    )
    return True
