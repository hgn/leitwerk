"""`leitwerk proposal` and `leitwerk discover`: the one entry for every change."""

from __future__ import annotations

import os
import re
import subprocess
import time
from collections.abc import Callable
from pathlib import Path
from typing import Annotated, Any

import typer
import yaml
from pydantic import ValidationError

from leitwerk import github
from leitwerk.adapters import AuthExpiredError, QuotaExceededError, UsageMetrics
from leitwerk.config import find_repo_root, load_roles_config
from leitwerk.discovery import vision_is_empty
from leitwerk.fasttrack import AgentStoppedError, role_error_status
from leitwerk.models import RoleModelConfig
from leitwerk.proposal import (
    LEVELS,
    PACKAGE_MARKER,
    ROUTE_HINTS,
    ChangePackage,
    HlrDraft,
    ProposalError,
    Touch,
    choose_route,
    discover_command,
    find_overlaps,
    latest_package,
    package_comment,
    parse_package,
    proposal_state,
    write_hlr_drafts,
)

proposal_app = typer.Typer(
    help="One entry for every change: capture, triage, accept, park, reject.",
    no_args_is_help=True,
)

STATE_ORDER = ("open", "parked", "accepted", "rejected", "closed")
_TITLE_TAG = re.compile(r"^\s*\[[A-Za-z ]+\]\s*")
TITLE_LIMIT = 80
_DISCARD_METRICS = "LEITWERK_DISCARD_DISCOVERY_METRICS"


def _root(repo_root: Path | None) -> Path:
    return repo_root.resolve() if repo_root is not None else find_repo_root()


def _fail(message: str) -> typer.Exit:
    typer.echo(f"ERROR: {message}", err=True)
    return typer.Exit(code=1)


def _require_text(value: str, option: str) -> str:
    if not value.strip():
        raise typer.BadParameter("must not be empty.", param_hint=option)
    return value.strip()


def _proposal_thread(root: Path, number: int) -> github.IssueThread:
    thread = github.fetch_thread(root, number)
    if "proposal" not in thread.labels:
        raise ProposalError(f"issue #{number} has no `proposal` label")
    return thread


def _title_from(text: str) -> str:
    first = text.strip().splitlines()[0]
    return first if len(first) <= TITLE_LIMIT else first[: TITLE_LIMIT - 3].rstrip() + "..."


def _role_runner(
    root: Path, role: str, skill: str, number: int | None, *, dry_run: bool
) -> Callable[[str], dict[str, Any] | None]:
    """Run a role headless on a skill; the structured answer, None on a dry run."""

    def run(prompt: str) -> dict[str, Any] | None:
        from leitwerk import cli  # imported late: cli registers this module

        started = time.monotonic()
        try:
            payload, _changed, usage = cli._run_role(
                root,
                role,
                prompt,
                skill=skill,
                issue=str(number) if number is not None else None,
                dry_run=dry_run,
            )
        except (ValueError, RuntimeError, PermissionError) as exc:
            status = role_error_status(exc)
            if not dry_run and status is not None:
                record_discovery_run(
                    root,
                    role,
                    skill,
                    number,
                    status,
                    time.monotonic() - started,
                    usage=exc.usage if isinstance(exc, AgentStoppedError) else None,
                )
            if isinstance(exc, AuthExpiredError):
                typer.echo(
                    f"PAUSED (auth expired; re-run leitwerk auth-<harness>): {exc}", err=True
                )
                raise typer.Exit(code=4) from None
            if isinstance(exc, QuotaExceededError):
                typer.echo(f"PAUSED (quota/rate-limit): {exc}", err=True)
                raise typer.Exit(code=3) from None
            raise ProposalError(f"the {role} stopped: {exc}") from None
        if dry_run:
            typer.echo(f"DRY-RUN: {payload['dry_run_command']}")
            return None
        record_discovery_run(
            root,
            role,
            skill,
            number,
            str(payload.get("status", "ok")),
            time.monotonic() - started,
            usage=usage,
        )
        return dict(payload)

    return run


def record_discovery_run(
    root: Path,
    role: str,
    activity: str,
    number: int | None,
    status: str,
    elapsed: float,
    *,
    usage: UsageMetrics | None = None,
) -> None:
    if os.environ.get(_DISCARD_METRICS) == "1":
        return
    from leitwerk import cli

    try:
        cli._record_role_run(
            root,
            role,
            issue=str(number) if number is not None else None,
            label=f"{role}/{activity}",
            status=status,
            elapsed=elapsed,
            usage=usage,
        )
    except OSError as exc:
        typer.echo(f"WARNING: could not record {role} metrics: {exc}", err=True)


def _discoverer_runner(
    root: Path, number: int, *, dry_run: bool
) -> Callable[[str], dict[str, Any] | None]:
    return _role_runner(root, "discoverer", "triage-proposal", number, dry_run=dry_run)


def _triage_prompt(thread: github.IssueThread, *, model_empty: bool) -> str:
    return (
        f"Triage proposal #{thread.number}: {thread.title}\n\n{thread.body}\n\n"
        "Follow the `triage-proposal` skill: answer one question per level against "
        "discovery/vision.md, discovery/events.yaml, specs/glossary.yaml, specs/hlr.yaml, "
        "specs/requirements.yaml, specs/adr/ and specs/spec.md. "
        + (
            "The vision is still empty: describe what the first discover session must settle. "
            if model_empty
            else ""
        )
        + "Emit the JSON of the skill schema."
    )


def build_package(
    number: int,
    payload: dict[str, Any],
    *,
    model_empty: bool,
    others: dict[int, ChangePackage],
) -> ChangePackage:
    """Turn the structured answer of the discoverer into a package with route and overlaps."""
    touches: dict[str, Touch] = {}
    for item in payload.get("touches", []):
        level = str(item["level"])
        known = touches.get(level, Touch())
        adds = [str(a) for a in item.get("add", [])]
        merged_add = [*(known.add if isinstance(known.add, list) else []), *adds]
        change = [*known.change, *(str(c) for c in item.get("change", []))]
        touches[level] = Touch(add=merged_add, change=change)
    drafts = [HlrDraft.model_validate(d) for d in payload.get("hlr_drafts", [])]
    found = {str(level) for level in payload.get("levels", [])} | set(touches)
    if drafts:
        found.add("hlr")
    if len(found - {"ticket"}) > 0:
        found.discard("ticket")
    levels = [level for level in LEVELS if level in found] or ["ticket"]
    question = str(payload.get("open_question", "")).strip()
    package = ChangePackage(
        proposal=number,
        levels=levels,
        touches={level: touches[level] for level in LEVELS if level in touches},
        route=choose_route(levels, touches, model_empty=model_empty, open_question=question),
        hlr_drafts=drafts,
        non_goals=[str(g) for g in payload.get("non_goals", [])],
        open_question=question,
    )
    package.overlaps = find_overlaps(package, others)
    return package


def _other_packages(root: Path, number: int) -> dict[int, ChangePackage]:
    found: dict[int, ChangePackage] = {}
    for thread in github.list_threads(root, "proposal"):
        if thread.number == number or proposal_state(thread) not in {"open", "parked", "accepted"}:
            continue
        package = latest_package(thread)
        if package is not None:
            found[thread.number] = package
    return found


def refresh_route(root: Path, package: ChangePackage) -> None:
    """The tool, not the agent, decides the route and finds the overlaps of a package."""
    package.route = choose_route(
        package.levels, package.touches, model_empty=False, open_question=package.open_question
    )
    package.overlaps = find_overlaps(package, _other_packages(root, package.proposal))


def _post_package(
    root: Path,
    thread: github.IssueThread,
    prose: str,
    package: ChangePackage,
    *,
    hint: bool = True,
) -> None:
    github.comment_issue(root, thread.number, package_comment(prose, package))
    if package.route == "park":
        github.ensure_label(root, "parked")
        github.edit_issue_labels(root, thread.number, add=("parked",))
    elif "parked" in thread.labels:
        github.edit_issue_labels(root, thread.number, remove=("parked",))
    typer.echo(
        f"Proposal #{thread.number}: route {package.route}, levels {', '.join(package.levels)}."
    )
    if package.overlaps:
        typer.echo(f"Overlaps with {', '.join(package.overlaps)}.")
    if hint:
        next_step = (
            f"run `{discover_command(root, thread.number)}`"
            if package.route == "discover"
            else ROUTE_HINTS[package.route].format(n=thread.number)
        )
        typer.echo(f"Next: {next_step}")


def run_triage(root: Path, number: int, *, dry_run: bool = False) -> None:
    thread = _proposal_thread(root, number)
    if proposal_state(thread) == "rejected":
        raise ProposalError(f"proposal #{number} is rejected")
    model_empty = vision_is_empty(root)
    payload = _discoverer_runner(root, number, dry_run=dry_run)(
        _triage_prompt(thread, model_empty=model_empty)
    )
    if payload is None:
        return
    if payload.get("status") == "halt":
        raise ProposalError(f"triage halted: {payload.get('summary', '')}")
    package = build_package(
        number, payload, model_empty=model_empty, others=_other_packages(root, number)
    )
    _post_package(root, thread, str(payload["comment"]), package)


def _guarded(action: Callable[[], None]) -> None:
    try:
        action()
    except typer.Exit:
        raise  # click's Exit is a RuntimeError: keep the PAUSED exit codes 3 and 4
    except (ProposalError, RuntimeError) as exc:
        raise _fail(str(exc)) from None


@proposal_app.command("new")
def proposal_new(
    text: Annotated[str | None, typer.Argument(help="One sentence is enough")] = None,
    from_issue: Annotated[
        int | None,
        typer.Option("--from", help="Copy title and body of this issue and link it"),
    ] = None,
    retro: Annotated[
        bool, typer.Option("--retro", help="Record a change that was already made")
    ] = False,
    no_triage: Annotated[bool, typer.Option("--no-triage", help="Only capture it")] = False,
    dry_run: Annotated[bool, typer.Option("--dry-run")] = False,
    repo_root: Annotated[Path | None, typer.Option("--repo-root")] = None,
) -> None:
    """Create a proposal issue and run triage on it."""
    root = _root(repo_root)

    def action() -> None:
        if text is None and from_issue is None:
            raise ProposalError("give the proposal text or --from N")
        if from_issue is not None:
            source = github.fetch_thread(root, from_issue)
            title = _TITLE_TAG.sub("", source.title).strip() or source.title
            body = f"{text.strip() + chr(10) * 2 if text else ''}{source.body}"
            body += f"\n\nRaised from #{from_issue}."
        else:
            assert text is not None
            title, body = _title_from(text), text.strip()
        if retro:
            body += "\n\nRetro: this change was already made. The proposal records it."
        labels = ["proposal", *(["retro"] if retro else [])]
        if dry_run:
            typer.echo(f"DRY-RUN: create issue '{title}' with labels {', '.join(labels)}")
            return
        for label in labels:
            github.ensure_label(root, label)
        number = github.create_issue(root, title, body, labels)
        typer.echo(f"Created proposal #{number}: {title}")
        if not no_triage:
            run_triage(root, number)

    _guarded(action)


@proposal_app.command("triage")
def proposal_triage(
    number: Annotated[int, typer.Argument(help="Proposal issue number")],
    dry_run: Annotated[bool, typer.Option("--dry-run")] = False,
    repo_root: Annotated[Path | None, typer.Option("--repo-root")] = None,
) -> None:
    """Classify a proposal again and post a new change package."""
    root = _root(repo_root)
    _guarded(lambda: run_triage(root, number, dry_run=dry_run))


@proposal_app.command("package")
def proposal_package(
    number: Annotated[int, typer.Argument(help="Proposal issue number")],
    file: Annotated[Path, typer.Option("--file", help="YAML change package to post")],
    repo_root: Annotated[Path | None, typer.Option("--repo-root")] = None,
) -> None:
    """Post a change package written by a discover session (route and overlaps are recomputed)."""
    root = _root(repo_root)

    def action() -> None:
        text = file.read_text(encoding="utf-8")
        package = parse_package(text) if PACKAGE_MARKER in text else None
        if package is None:
            try:
                package = ChangePackage.model_validate(yaml.safe_load(text))
            except (yaml.YAMLError, ValidationError) as exc:
                raise ProposalError(f"{file} is not a change package: {exc}") from None
        if package.proposal != number:
            raise ProposalError(f"{file} is for proposal #{package.proposal}, not #{number}")
        thread = _proposal_thread(root, number)
        refresh_route(root, package)
        _post_package(root, thread, "Change package from the discover session.", package)

    _guarded(action)


@proposal_app.command("accept")
def proposal_accept(
    number: Annotated[int, typer.Argument(help="Proposal issue number")],
    repo_root: Annotated[Path | None, typer.Option("--repo-root")] = None,
) -> None:
    """The human accepts the change package. HLR drafts are written to specs/hlr.yaml."""
    root = _root(repo_root)

    def action() -> None:
        thread = _proposal_thread(root, number)
        state = proposal_state(thread)
        if state in {"rejected", "accepted"}:
            raise ProposalError(f"proposal #{number} is already {state}")
        package = latest_package(thread)
        if package is None:
            raise ProposalError(f"proposal #{number} has no change package, run triage first")
        if package.route == "park" or "parked" in thread.labels:
            raise ProposalError(
                f"proposal #{number} is parked on: {package.open_question or 'an open question'}"
            )
        changes_scope = bool(package.non_goals and {"vision", "hlr"}.intersection(package.levels))
        if package.hlr_drafts or changes_scope:
            branch = write_hlr_drafts(root, thread, package)
            typer.echo(
                f"Wrote {len(package.hlr_drafts)} HLR draft(s) to specs/hlr.yaml on {branch}."
            )
        labels = ["accepted", *(["baseline-next"] if package.touches_contract else [])]
        for label in labels:
            github.ensure_label(root, label)
        github.edit_issue_labels(root, number, add=tuple(labels))
        typer.echo(f"Accepted proposal #{number}: {', '.join(labels)}.")

    _guarded(action)


@proposal_app.command("park")
def proposal_park(
    number: Annotated[int, typer.Argument(help="Proposal issue number")],
    question: Annotated[str, typer.Option("--question", help="The open question")],
    repo_root: Annotated[Path | None, typer.Option("--repo-root")] = None,
) -> None:
    """Park a proposal with its open question."""
    root = _root(repo_root)
    text = _require_text(question, "--question")

    def action() -> None:
        _proposal_thread(root, number)
        github.comment_issue(root, number, f"Parked. Open question: {text}")
        github.ensure_label(root, "parked")
        github.edit_issue_labels(root, number, add=("parked",))
        typer.echo(f"Parked proposal #{number}.")

    _guarded(action)


@proposal_app.command("reject")
def proposal_reject(
    number: Annotated[int, typer.Argument(help="Proposal issue number")],
    reason: Annotated[str, typer.Option("--reason", help="Why it is rejected")],
    repo_root: Annotated[Path | None, typer.Option("--repo-root")] = None,
) -> None:
    """Reject a proposal with a reason and close the issue."""
    root = _root(repo_root)
    text = _require_text(reason, "--reason")

    def action() -> None:
        thread = _proposal_thread(root, number)
        github.comment_issue(root, number, f"Rejected. Reason: {text}")
        github.ensure_label(root, "rejected")
        remove = tuple(
            label for label in ("parked", "accepted", "baseline-next") if label in thread.labels
        )
        github.edit_issue_labels(root, number, add=("rejected",), remove=remove)
        github.close_issue(root, number)
        typer.echo(f"Rejected proposal #{number}.")

    _guarded(action)


@proposal_app.command("list")
def proposal_list(
    state: Annotated[
        str | None, typer.Option("--state", help="open, parked, accepted, rejected or closed")
    ] = None,
    repo_root: Annotated[Path | None, typer.Option("--repo-root")] = None,
) -> None:
    """List proposals by state and route."""
    root = _root(repo_root)
    if state is not None and state not in STATE_ORDER:
        raise typer.BadParameter(f"use one of: {', '.join(STATE_ORDER)}.", param_hint="--state")

    def action() -> None:
        rows = []
        for thread in github.list_threads(root, "proposal"):
            package = latest_package(thread)
            rows.append((proposal_state(thread), thread.number, package, thread.title))
        rows.sort(key=lambda row: (STATE_ORDER.index(row[0]), row[1]))
        shown = [row for row in rows if state in {None, row[0]}]
        if not shown:
            typer.echo("No proposals.")
        for row_state, number, package, title in shown:
            route = package.route if package else "-"
            typer.echo(f"#{number:<5} {row_state:<9} {route:<9} {title}")

    _guarded(action)


def _interactive_command(cfg: RoleModelConfig, prompt: str) -> list[str]:
    """The interactive session command of the harness behind the role."""
    if cfg.adapter == "claude":
        return ["claude", "--model", cfg.model, "--effort", cfg.effort, prompt]
    if cfg.adapter == "codex":
        return ["codex", "--model", cfg.model, "-c", f"model_reasoning_effort={cfg.effort}", prompt]
    return ["agy", "--model", cfg.model, "--effort", cfg.effort, "-i", prompt]


def run_session(cmd: list[str], cwd: Path, *, dry_run: bool = False) -> int:
    """Keep the terminal attached, including when a shape preview launches child commands."""
    env = {**os.environ, _DISCARD_METRICS: "1"} if dry_run else None
    return subprocess.run(cmd, cwd=str(cwd), env=env, check=False).returncode


def discover_prompt(*, proposal: int | None, catch_up: bool) -> str:
    role = "Act as the `discoverer` role (.agents/roles/discoverer.md). "
    issue = (
        f"Read proposal #{proposal} with `gh issue view {proposal} --json title,body,comments`. "
        if proposal is not None
        else ""
    )
    if catch_up:
        retriage = (
            f"After confirmation and validation, run `leitwerk proposal triage {proposal}`. "
            if proposal is not None
            else ""
        )
        return (
            f"{role}{issue}Catch-up mode. Reconstruct discovery/vision.md and "
            "discovery/events.yaml from the existing HLRs, requirements, glossary and design "
            "notes. Keep existing discovery content where the sources support it. Use the "
            "grilling and event-storming skills to fill gaps in the reconstruction. Only ask "
            "about gaps the sources cannot settle, mark them [OPEN] or as event hotspots, and "
            "ask the human to confirm the vision and event model before finishing. "
            "Leave specs/hlr.yaml and specs/glossary.yaml unchanged, including when a skill "
            "calls for glossary updates. Preserve the existing scope and leave HLR drafting "
            "to the ordinary proposal workflow. Run `leitwerk validate` after every file "
            f"you write. {retriage}"
        )
    target = (
        f"{issue}Write the change package to a YAML file and post it with "
        f"`leitwerk proposal package {proposal} --file <file>`. "
        if proposal is not None
        else "Ask the human for a one-sentence proposal and open it with "
        "`leitwerk proposal new --no-triage`. "
    )
    return (
        f"{role}{target}"
        "Run the `grilling` skill on discovery/vision.md until no `[OPEN]` marker is left and I "
        "confirm the shared understanding. Then run the `event-storming` skill and write "
        "discovery/events.yaml after every phase. Write each settled term to "
        "specs/glossary.yaml at once, without file names, formats or flags. Close with a "
        "Baseline 1 scope cut: every goal is in, a non-goal, or a parked proposal "
        "(side ideas become their own proposals). Then draft 4 to 8 HLRs with their non-goals "
        "into the change package (keys: proposal, levels, touches, hlr_drafts, non_goals). "
        "Never edit specs/hlr.yaml: `leitwerk proposal accept` writes the accepted drafts. "
        "Run `leitwerk validate` after every file you write."
    )


def discover(
    proposal: Annotated[
        int | None, typer.Option("--proposal", help="Proposal issue number to work on")
    ] = None,
    catch_up: Annotated[
        bool, typer.Option("--catch-up", help="Derive vision and model from existing specs/")
    ] = False,
    dry_run: Annotated[bool, typer.Option("--dry-run")] = False,
    repo_root: Annotated[Path | None, typer.Option("--repo-root")] = None,
) -> None:
    """Start an interactive discover session: vision, event model, glossary, HLR drafts."""
    root = _root(repo_root)
    cfg = load_roles_config(root).roles.get("discoverer")
    if cfg is None:
        raise _fail("roles.toml has no `discoverer` role. Run `leitwerk upgrade`.")
    cmd = _interactive_command(cfg, discover_prompt(proposal=proposal, catch_up=catch_up))
    if dry_run:
        typer.echo("DRY-RUN: " + " ".join(cmd))
        return
    started = time.monotonic()
    code = run_session(cmd, root)
    record_discovery_run(
        root,
        "discoverer",
        "discover",
        proposal,
        "error" if code else "ok",
        time.monotonic() - started,
    )
    if code != 0:
        raise typer.Exit(code=code)
