from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from leitwerk.config import factory_state_dir, load_budgets_config
from leitwerk.github import fetch_issue_ownership, get_authenticated_login
from leitwerk.modelprofile import subprocess_env
from leitwerk.models import FlightConfig, FlightLevel, strip_ticket_prefix
from leitwerk.phase import ENV_VAR as PHASE_ENV_VAR
from leitwerk.phase import require_implementation_phase
from leitwerk.podman import checkout_ticket_worktree, finish_ticket_worktree, ticket_checkout_lock
from leitwerk.workmode import get_work_mode


@dataclass(frozen=True)
class SliceTicket:
    number: str
    title: str
    slug: str
    state: str
    labels: tuple[str, ...] = ()
    milestone: str = ""
    depends_on: tuple[str, ...] = ()
    allowed_paths: tuple[str, ...] = ()
    assignees: tuple[str, ...] = ()
    author: str = ""

    @property
    def is_closed(self) -> bool:
        return self.state.upper() == "CLOSED" or "status:done" in self.labels

    @property
    def is_halted(self) -> bool:
        blocking = {"gate:halt", "gate:decision", "status:blocked"}
        return any(label in blocking for label in self.labels)

    @property
    def is_in_review(self) -> bool:
        return "status:in-review" in self.labels

    def is_owned_by(self, login: str) -> bool:
        owners = self.assignees or ((self.author,) if self.author else ())
        return any(owner.casefold() == login.casefold() for owner in owners)


@dataclass(frozen=True)
class WorkerOutcome:
    issue_number: str
    title: str
    exit_code: int
    duration_seconds: float
    detail: str = ""


@dataclass
class AutopilotReport:
    level: FlightLevel
    dry_run: bool
    waves_planned: list[list[SliceTicket]] = field(default_factory=list)
    blocked_tickets: list[SliceTicket] = field(default_factory=list)
    outcomes: list[WorkerOutcome] = field(default_factory=list)
    exit_code: int = 0
    notes: list[str] = field(default_factory=list)


def _slugify(text: str) -> str:
    cleaned = strip_ticket_prefix(text)
    return re.sub(r"[^a-z0-9-]+", "-", cleaned.lower()).strip("-")


def _extract_section(body: str, heading: str) -> str:
    pattern = re.compile(
        rf"^###\s+{re.escape(heading)}\s*$\n(.*?)(?=^###\s+|\Z)",
        flags=re.M | re.S | re.I,
    )
    match = pattern.search(body)
    return match.group(1).strip() if match else ""


def _parse_csv_tokens(raw: str) -> tuple[str, ...]:
    if not raw:
        return ()
    tokens: list[str] = []
    for line in raw.splitlines():
        cleaned = re.sub(r"^[-*]\s+", "", line.strip())
        for part in cleaned.split(","):
            tok = part.strip().strip("`")
            if tok and tok.lower() not in {"none", "n/a", "-"}:
                tokens.append(tok)
    return tuple(tokens)


def _normalize_path(path: str) -> str:
    norm = path.strip().strip("`").lstrip("./").rstrip("/")
    return norm


def parse_slice_ticket(raw: dict[str, Any]) -> SliceTicket:
    """Parse a GitHub slice issue payload into a structured DAG/path scheduling node."""
    number = str(raw["number"])
    title = str(raw.get("title", f"Issue #{number}"))
    body = str(raw.get("body") or "")
    labels = tuple(
        str(lbl["name"]) if isinstance(lbl, dict) else str(lbl) for lbl in raw.get("labels", [])
    )
    milestone_obj = raw.get("milestone")
    milestone = (
        str(milestone_obj.get("title", ""))
        if isinstance(milestone_obj, dict)
        else str(milestone_obj or "")
    )

    slug_raw = _extract_section(body, "Slice Slug")
    slug = slug_raw.splitlines()[0].strip().strip("`") if slug_raw else _slugify(title)
    deps = _parse_csv_tokens(_extract_section(body, "Dependencies"))
    raw_paths = _parse_csv_tokens(_extract_section(body, "Allowed Write Paths"))
    allowed_paths = tuple(p for p in (_normalize_path(x) for x in raw_paths) if p)

    return SliceTicket(
        number=number,
        title=title,
        slug=slug,
        state=str(raw.get("state", "OPEN")).upper(),
        labels=labels,
        milestone=milestone,
        depends_on=deps,
        allowed_paths=allowed_paths,
        assignees=tuple(
            str(person.get("login", ""))
            for person in raw.get("assignees", [])
            if isinstance(person, dict) and person.get("login")
        ),
        author=str((raw.get("author") or {}).get("login", "")),
    )


def fetch_slice_tickets(repo_root: Path, *, milestone: str | None = None) -> list[SliceTicket]:
    cmd = [
        "gh",
        "issue",
        "list",
        "--state",
        "all",
        "--label",
        "type:slice",
        "--limit",
        "200",
        "--json",
        "number,title,state,labels,milestone,body,assignees,author",
    ]
    if milestone:
        cmd.extend(["--milestone", milestone])
    proc = subprocess.run(cmd, cwd=str(repo_root), capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        msg = f"Failed to fetch slice issues from GitHub: {proc.stderr.strip()}"
        raise RuntimeError(msg)
    raw_items: list[dict[str, Any]] = json.loads(proc.stdout or "[]")
    tickets = [parse_slice_ticket(item) for item in raw_items]
    return sorted(tickets, key=lambda t: int(t.number) if t.number.isdigit() else 10**9)


def paths_overlap(paths_a: tuple[str, ...], paths_b: tuple[str, ...]) -> bool:
    """Return True if two write-path scopes overlap (or if either scope is unspecified)."""
    if not paths_a or not paths_b:
        return True
    for a in paths_a:
        na = _normalize_path(a)
        for b in paths_b:
            nb = _normalize_path(b)
            if na == nb or na.startswith(f"{nb}/") or nb.startswith(f"{na}/"):
                return True
    return False


def _closed_identifiers(tickets: list[SliceTicket], extra_closed: set[str]) -> set[str]:
    closed: set[str] = {tok.lower() for tok in extra_closed}
    for t in tickets:
        if t.is_closed or t.number in extra_closed:
            closed.add(t.number.lower())
            closed.add(f"#{t.number}".lower())
            closed.add(f"gh-{t.number}".lower())
            if t.slug:
                closed.add(t.slug.lower())
    return closed


def dependencies_satisfied(
    ticket: SliceTicket,
    closed_ids: set[str],
) -> bool:
    return all(dep.lower() in closed_ids for dep in ticket.depends_on)


def check_issue_work_mode(repo_root: Path, issue_number: str) -> str | None:
    """Recheck the current assignment and dependencies before opening a ticket worktree."""
    ticket = parse_slice_ticket(fetch_issue_ownership(repo_root, issue_number))
    if get_work_mode(repo_root) == "individual":
        login = get_authenticated_login(repo_root)
        if not ticket.is_owned_by(login):
            owners = ticket.assignees or ((ticket.author,) if ticket.author else ())
            target = ", ".join(f"@{name}" for name in owners) or "nobody"
            return f"Issue #{ticket.number} is owned by {target}. Individual mode for @{login}."
    if ticket.depends_on:
        tickets = fetch_slice_tickets(repo_root, milestone=ticket.milestone or None)
        closed = _closed_identifiers(tickets, set())
        pending = [dep for dep in ticket.depends_on if dep.lower() not in closed]
        if pending:
            return f"Issue #{ticket.number} is waiting for {', '.join(pending)}."
    return None


def select_runnable_batch(
    tickets: list[SliceTicket],
    *,
    max_parallel: int,
    check_path_disjoint: bool = True,
    in_flight: tuple[SliceTicket, ...] = (),
    skip_numbers: set[str] | None = None,
    assumed_closed: set[str] | None = None,
) -> list[SliceTicket]:
    """Select up to max_parallel open, unblocked, pairwise path-disjoint tickets."""
    skipped = skip_numbers or set()
    assumed = assumed_closed or set()
    in_flight_nums = {t.number for t in in_flight}
    closed_ids = _closed_identifiers(tickets, assumed)

    ordered = sorted(tickets, key=lambda t: int(t.number) if t.number.isdigit() else 10**9)
    selected: list[SliceTicket] = []
    active: list[SliceTicket] = list(in_flight)

    for ticket in ordered:
        if len(selected) >= max_parallel:
            break
        if (
            ticket.is_closed
            or ticket.number in assumed
            or ticket.is_halted
            or ticket.is_in_review
            or ticket.number in in_flight_nums
            or ticket.number in skipped
        ):
            continue
        if not dependencies_satisfied(ticket, closed_ids):
            continue
        if check_path_disjoint and any(
            paths_overlap(ticket.allowed_paths, other.allowed_paths) for other in active
        ):
            continue
        selected.append(ticket)
        active.append(ticket)
    return selected


def plan_execution_waves(
    tickets: list[SliceTicket],
    *,
    max_parallel: int,
    check_path_disjoint: bool = True,
    eligible_numbers: set[str] | None = None,
) -> tuple[list[list[SliceTicket]], list[SliceTicket]]:
    """Simulate full DAG execution into waves for dry-run inspection (zero LLM tokens)."""
    assumed_closed: set[str] = set()
    waves: list[list[SliceTicket]] = []

    while True:
        batch = select_runnable_batch(
            tickets,
            max_parallel=max_parallel,
            check_path_disjoint=check_path_disjoint,
            assumed_closed=assumed_closed,
            skip_numbers=(
                {t.number for t in tickets if t.number not in eligible_numbers}
                if eligible_numbers is not None
                else None
            ),
        )
        if not batch:
            break
        waves.append(batch)
        for t in batch:
            assumed_closed.add(t.number)
            if t.slug:
                assumed_closed.add(t.slug)

    planned_nums = {t.number for wave in waves for t in wave}
    blocked = [
        t
        for t in tickets
        if not t.is_closed
        and t.number not in planned_nums
        and (eligible_numbers is None or t.number in eligible_numbers)
    ]
    return waves, blocked


def external_dependency_numbers(
    tickets: list[SliceTicket], eligible_numbers: set[str]
) -> list[str]:
    """List other owners' open slices that block this operator's open slices."""
    by_id = {}
    for ticket in tickets:
        for token in (ticket.number, f"#{ticket.number}", f"gh-{ticket.number}", ticket.slug):
            by_id[token.casefold()] = ticket

    pending = [
        ticket for ticket in tickets if not ticket.is_closed and ticket.number in eligible_numbers
    ]
    visited = set()
    external = set()
    while pending:
        ticket = pending.pop()
        if ticket.number in visited:
            continue
        visited.add(ticket.number)
        for dependency in ticket.depends_on:
            prerequisite = by_id.get(dependency.casefold())
            if prerequisite is None or prerequisite.is_closed:
                continue
            if prerequisite.number not in eligible_numbers:
                external.add(prerequisite.number)
            else:
                pending.append(prerequisite)
    return sorted(external, key=lambda number: int(number) if number.isdigit() else 10**9)


def update_flight_config(
    repo_root: Path,
    *,
    level: FlightLevel,
    max_parallel: int | None = None,
    auto_merge: bool | None = None,
    check_path_disjoint: bool | None = None,
) -> FlightConfig:
    """Persist [flight] settings in .leitwerk/config/budgets.toml cleanly."""
    current = load_budgets_config(repo_root).flight
    if level in {"manual", "queue"}:
        resolved_parallel = 1 if max_parallel is None else max_parallel
        resolved_merge = False if auto_merge is None else auto_merge
    else:
        resolved_parallel = 2 if max_parallel is None else max_parallel
        resolved_merge = True if auto_merge is None else auto_merge

    resolved_disjoint = (
        current.check_path_disjoint if check_path_disjoint is None else check_path_disjoint
    )
    updated = FlightConfig(
        level=level,
        max_parallel=resolved_parallel,
        auto_merge=resolved_merge,
        check_path_disjoint=resolved_disjoint,
        max_concurrent_reviews=current.max_concurrent_reviews,
        poll_interval_seconds=current.poll_interval_seconds,
    )

    budgets_path = factory_state_dir(repo_root) / "config/budgets.toml"
    text = budgets_path.read_text(encoding="utf-8")
    flight_block = (
        "[flight]\n"
        "# Flight level: manual (1 ticket on demand), queue (sequential DAG runner), "
        "fleet (parallel worktrees).\n"
        f'level = "{updated.level}"\n'
        f"max_parallel = {updated.max_parallel}\n"
        f"auto_merge = {'true' if updated.auto_merge else 'false'}\n"
        f"check_path_disjoint = {'true' if updated.check_path_disjoint else 'false'}\n"
        f"max_concurrent_reviews = {updated.max_concurrent_reviews}\n"
        f"poll_interval_seconds = {updated.poll_interval_seconds}\n"
    )

    pattern = re.compile(r"^\[flight\]\n.*?(?=^\[|\Z)", flags=re.M | re.S)
    if pattern.search(text):
        new_text = pattern.sub(flight_block, text, count=1)
    else:
        sep = "\n" if text.endswith("\n") else "\n\n"
        new_text = text + sep + flight_block
    budgets_path.write_text(new_text, encoding="utf-8")
    return load_budgets_config(repo_root).flight


def _failure_reason(exit_code: int, issue: str, output: str) -> str:
    """One short reason line for a non-zero ticket run, from its stderr text."""
    lines = [ln.strip() for ln in output.strip().splitlines() if ln.strip()]
    if exit_code == 5:
        count = sum(1 for ln in lines if ln.startswith("blocker:"))
        return (
            f"gate:decision: {count} blockers remain, run leitwerk decide --issue {issue} defer|fix"
        )
    if exit_code == 0 or not lines:
        return ""
    halts = [ln for ln in lines if ln.startswith(("HALT", "PAUSED", "ERROR"))]
    return (halts[0] if halts else lines[-1])[:200]


def _default_ticket_worker(
    worktree_dir: Path,
    ticket: SliceTicket,
    *,
    auto_merge: bool,
    env: dict[str, str] | None = None,
) -> WorkerOutcome:
    cmd = [
        sys.executable,
        "-m",
        "leitwerk",
        "ticket",
        "--issue",
        ticket.number,
        "--repo-root",
        str(worktree_dir),
    ]
    if not auto_merge:
        cmd.append("--no-auto-merge")
    t0 = time.monotonic()
    child_env = dict(os.environ if env is None else env)
    child_env["LEITWERK_FLY_WORKTREE"] = str(worktree_dir.resolve())
    proc = subprocess.run(
        cmd, cwd=str(worktree_dir), env=child_env, capture_output=True, text=True, check=False
    )
    dur = time.monotonic() - t0
    detail = _failure_reason(proc.returncode, ticket.number, proc.stderr or proc.stdout)
    return WorkerOutcome(
        issue_number=ticket.number,
        title=ticket.title,
        exit_code=proc.returncode,
        duration_seconds=dur,
        detail=detail,
    )


def _refresh_base_ref(repo_root: Path) -> str:
    fetch = subprocess.run(
        ["git", "-C", str(repo_root), "fetch", "origin", "main"],
        capture_output=True,
        text=True,
        check=False,
    )
    if fetch.returncode == 0:
        verify = subprocess.run(
            ["git", "-C", str(repo_root), "rev-parse", "--verify", "origin/main"],
            capture_output=True,
            text=True,
            check=False,
        )
        if verify.returncode == 0:
            return "origin/main"
    return "HEAD"


def run_autopilot(
    repo_root: Path,
    *,
    milestone: str | None = None,
    dry_run: bool = False,
    once: bool = False,
    stop_on_halt: bool = False,
    max_parallel_override: int | None = None,
    fetch_tickets_fn: Callable[[Path, str | None], list[SliceTicket]] | None = None,
    run_ticket_fn: Callable[[Path, SliceTicket, bool], WorkerOutcome] | None = None,
    use_worktrees: bool = True,
    max_wait_polls: int = 10,
) -> AutopilotReport:
    """Execute ready DAG slices sequentially (queue) or in parallel worktrees (fleet)."""
    flight = load_budgets_config(repo_root).flight
    if flight.level == "manual":
        return AutopilotReport(
            level="manual",
            dry_run=dry_run,
            exit_code=2,
            notes=[
                "Flight level is 'manual'. Use 'leitwerk ticket --issue <nr>' for single slices, "
                "or switch via 'leitwerk flight-level queue' / 'leitwerk flight-level fleet'."
            ],
        )

    phase = require_implementation_phase(repo_root)
    effective_parallel = (
        1 if flight.level == "queue" else max(1, max_parallel_override or flight.max_parallel)
    )
    fetcher = fetch_tickets_fn or (lambda r, m: fetch_slice_tickets(r, milestone=m))
    work_mode = get_work_mode(repo_root)
    login = get_authenticated_login(repo_root) if work_mode == "individual" else ""
    # Resolved here in the main repo: the ticket worktrees have no local.toml.
    ticket_env = subprocess_env(factory_state_dir(repo_root))
    ticket_env["LEITWERK_WORK_MODE"] = work_mode
    # Same reason: the phase is a per-checkout setting and the worktrees must run in it.
    ticket_env[PHASE_ENV_VAR] = phase
    worker = run_ticket_fn or (
        lambda wt, t, am: _default_ticket_worker(wt, t, auto_merge=am, env=ticket_env)
    )

    def eligible(ticket_list: list[SliceTicket]) -> set[str] | None:
        if work_mode == "all":
            return None
        return {ticket.number for ticket in ticket_list if ticket.is_owned_by(login)}

    tickets = fetcher(repo_root, milestone)
    eligible_ids = eligible(tickets)
    waves, blocked = plan_execution_waves(
        tickets,
        max_parallel=effective_parallel,
        check_path_disjoint=flight.check_path_disjoint,
        eligible_numbers=eligible_ids,
    )
    if dry_run:
        notes = []
        if eligible_ids is not None:
            external = external_dependency_numbers(tickets, eligible_ids)
            if external:
                notes.append(
                    f"{len(external)} open slice(s) assigned to other owners; "
                    "dependent slices are waiting."
                )
        return AutopilotReport(
            level=flight.level,
            dry_run=True,
            waves_planned=waves,
            blocked_tickets=blocked,
            exit_code=0,
            notes=notes,
        )

    report = AutopilotReport(
        level=flight.level,
        dry_run=False,
        waves_planned=waves,
        blocked_tickets=blocked,
    )
    attempted: set[str] = set()
    polls_without_work = 0

    while True:
        tickets = fetcher(repo_root, milestone)
        eligible_ids = eligible(tickets)
        batch = select_runnable_batch(
            tickets,
            max_parallel=effective_parallel,
            check_path_disjoint=flight.check_path_disjoint,
            skip_numbers=(
                attempted | {t.number for t in tickets if t.number not in eligible_ids}
                if eligible_ids is not None
                else attempted
            ),
        )
        if not batch:
            open_waiting = [
                t
                for t in tickets
                if not t.is_closed
                and not t.is_halted
                and (eligible_ids is None or t.number in eligible_ids)
            ]
            if (
                open_waiting
                and flight.auto_merge
                and not once
                and polls_without_work < max_wait_polls
            ):
                polls_without_work += 1
                time.sleep(flight.poll_interval_seconds)
                continue
            if open_waiting:
                report.notes.append(
                    f"{len(open_waiting)} open slice(s) remain waiting on review/merge or HALT."
                )
            if eligible_ids is not None:
                external = external_dependency_numbers(tickets, eligible_ids)
                if external:
                    report.notes.append(
                        f"{len(external)} open slice(s) assigned to other owners; "
                        "dependent slices are waiting."
                    )
            break

        polls_without_work = 0
        base_ref = _refresh_base_ref(repo_root) if use_worktrees else "HEAD"

        def _exec_one(ticket: SliceTicket, ref: str = base_ref) -> WorkerOutcome:
            if not use_worktrees:
                return worker(repo_root, ticket, flight.auto_merge)
            with ticket_checkout_lock(repo_root, ticket.number):
                wt_dir = checkout_ticket_worktree(repo_root, ticket.number, base_ref=ref)
                succeeded = False
                try:
                    outcome = worker(wt_dir, ticket, flight.auto_merge)
                    succeeded = outcome.exit_code == 0
                    return outcome
                finally:
                    finish_ticket_worktree(repo_root, wt_dir, succeeded=succeeded)

        with ThreadPoolExecutor(max_workers=len(batch)) as pool:
            batch_outcomes = list(pool.map(_exec_one, batch))

        for outcome in batch_outcomes:
            attempted.add(outcome.issue_number)
            report.outcomes.append(outcome)

        pause_codes = [o.exit_code for o in batch_outcomes if o.exit_code in {3, 4}]
        if pause_codes:
            report.exit_code = pause_codes[0]
            reason = "provider quota/rate limit" if report.exit_code == 3 else "expired OAuth"
            report.notes.append(f"Autopilot paused ({reason}, exit code {report.exit_code}).")
            return report

        halted = [o for o in batch_outcomes if o.exit_code != 0]
        if halted and stop_on_halt:
            report.exit_code = 2
            ids = ", ".join(f"#{o.issue_number}" for o in halted)
            report.notes.append(f"Stopped on HALT (--stop-on-halt): {ids}.")
            return report

        if once:
            break

    if any(o.exit_code != 0 for o in report.outcomes):
        report.exit_code = 2
    return report
