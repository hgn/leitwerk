from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
import webbrowser
from collections.abc import Callable
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass, field, replace
from functools import partial
from pathlib import Path
from typing import Annotated, TypedDict, Unpack

import typer

from leitwerk.adapters import (
    BASE_RESULT_SCHEMA,
    BASE_SCHEMA_ADAPTERS,
    AuthExpiredError,
    InvocationSpec,
    QuotaExceededError,
    UsageMetrics,
    detect_auth_expired,
    detect_quota_or_rate_limit,
    extract_cli_error,
    get_adapter,
    strictify_schema_for_openai,
)
from leitwerk.autopilot import check_issue_work_mode, run_autopilot, update_flight_config
from leitwerk.cache import main_checkout
from leitwerk.checkevidence import format_check_evidence
from leitwerk.checkflow import QUALITY_LABEL, CheckError, CheckPauseError, CheckResult, RoleRunner
from leitwerk.cleanup import remove_finished_worktrees
from leitwerk.conceptcheck import ensure_concept_check
from leitwerk.config import (
    factory_state_dir,
    find_repo_root,
    load_budgets_config,
    load_implementation_profile,
    load_project_roles_config,
    load_role_cards,
    load_roles_config,
)
from leitwerk.dashboard import write_dashboard_html
from leitwerk.debt import collect_shortcuts, format_ledger
from leitwerk.decide import as_findings, load_decision, release
from leitwerk.decisions import decisions_block, record_decisions
from leitwerk.fasttrack import (
    AgentStoppedError,
    FastTrackResult,
    role_error_status,
    role_error_step,
    run_fast_track_task,
    slugify_task,
)
from leitwerk.fitness import FitnessReport, run_fitness_checks
from leitwerk.gates import run_entry_gate, run_exit_gate, run_ticket_gate
from leitwerk.gitcommit import unsaved_work
from leitwerk.github import (
    DataError,
    JournalStep,
    _run_gh,
    commit_and_open_ticket_pr,
    commit_ticket_branch,
    create_slice_issues,
    enable_pr_auto_merge,
    export_feature_snapshot,
    fetch_issue,
    file_review_followups,
    format_execution_journal,
    init_github_labels,
    list_deferred_issues,
    mark_gate_decision,
    mark_issue_halt,
    nonblocking_findings,
    post_pr_comment,
    set_issue_status,
    sync_status_issue,
    update_pr_body,
)
from leitwerk.implementation import (
    CI_STAGES,
    build_layered_images,
    collect_implementation_steps,
    run_format_stage,
    run_implementation_checks,
)
from leitwerk.inlinereview import approve_without_blockers, publish_review
from leitwerk.journal import append_entry, read_entries
from leitwerk.localverify import LocalVerifyResult, run_local_verify
from leitwerk.loop import StrikeTracker
from leitwerk.mergegate import (
    ReviewGate,
    apply_protection,
    approve_by_human,
    blind_test_blocker,
    carry_over_merge_review,
    carry_over_review,
    default_branch,
    fetch_protection,
    fetch_pull_request,
    forge_is_github,
    head_sha,
    mark_review_not_required,
    open_review_pr,
    protection_payload,
    protection_report,
    required_checks,
    set_commit_status,
    show_review_status,
)
from leitwerk.metrics import (
    StepMetric,
    build_ticket_metric,
    record_ticket_metric,
    utc_stamp,
)
from leitwerk.modelprofile import (
    ENV_VAR as MODEL_PROFILE_ENV,
)
from leitwerk.modelprofile import (
    ModelProfileError,
    active_profile,
    active_profile_name,
    header_tag,
    list_profiles,
    load_profiles,
    migrate_files,
    select_profile,
)
from leitwerk.models import (
    FEATURE_SLICE_PREFIX,
    PLANNED_FORGES,
    PROJECT_PHASES,
    SUPPORTED_FORGES,
    ForgeBackend,
    ProjectPhase,
    RuntimeBackend,
)
from leitwerk.phase import (
    ENV_VAR as PHASE_ENV_VAR,
)
from leitwerk.phase import (
    PHASE_RULES,
    RENAMED_PHASES,
    PhaseError,
    blocker_findings,
    current_phase,
    format_blocker,
    implementer_phase_prompt,
    is_upward,
    phase_label,
    phase_rank,
    require_implementation_phase,
    review_round_limit,
    reviewer_phase_prompt,
    set_phase,
)
from leitwerk.phasechecks import record_rel, record_ticket_phase, test_cases_block
from leitwerk.phasesummary import summary_lines
from leitwerk.podman import (
    FACTORY_AGY_HOME,
    FACTORY_CLAUDE_HOME,
    adapter_logged_in,
    apply_verified_changes,
    checkout_holdout_worktree,
    cleanup_holdout_worktree,
    persist_adapter_auth,
    podman_available,
    review_execution_lock,
    salvage_staged_changes,
    stage_workspace,
)
from leitwerk.progress import ProgressReporter
from leitwerk.proposalcli import _interactive_command, discover, proposal_app
from leitwerk.proposalgate import run_guard
from leitwerk.qualitycheck import ensure_quality_check, quality_scope
from leitwerk.ratchet import evaluate_ratchet, update_ratchet
from leitwerk.reportcli import report_app, security_app
from leitwerk.review import review_base, stage_review_context
from leitwerk.reviewresume import find_review_only_pr
from leitwerk.running import running_work
from leitwerk.runtime import (
    build_runtime_plan,
    bwrap_available,
    make_writable_tree,
    run_agent_process,
    runtime_available,
    update_runtime_config,
)
from leitwerk.sandboxnote import sandbox_note
from leitwerk.scaffold import (
    DEFAULT_LEITWERK_REF,
    DEFAULT_LEITWERK_REPO,
    TEMPLATES_DIR,
    init_project,
    upgrade_project,
)
from leitwerk.selftest import run_selftest
from leitwerk.shapecli import research, shape
from leitwerk.status import (
    collect_project_snapshot,
    format_status_markdown,
    format_status_text,
)
from leitwerk.testfirst import (
    BLIND_METRIC,
    blind_requirement_ids,
    guard_component_tests,
    load_test_first,
    red_check_warning,
    requirement_ids,
    should_run,
)
from leitwerk.validate import validate_git_diff, validate_repo
from leitwerk.workmode import get_work_mode, set_work_mode
from leitwerk.worktree import (
    WorktreeError,
    committed_worktree,
    review_worktree,
    task_worktree,
    ticket_worktree,
)

PLANNER_INPUT_NOTE = (
    "The text above is the complete ticket: it is the only ticket input and no other copy "
    "exists in your workspace. When it names no `allowed_paths` or `test_seam` (a defect or "
    "follow-up issue has none), derive them from the code and tests you can read, and plan "
    "from there. Missing slice fields are no reason to halt."
)
PHASE_AWARE_ROLES = ("reviewer", "implementer", "component-test-author", "holdout-test-author")
GATE_DECISION_EXIT_CODE = 5
GATE_DECISION_NEXT_STEP = (
    "Operator: read the PR comment, then merge with a follow-up issue (only if no blocker "
    "concerns a missing acceptance criterion) or run one targeted fix. Remove `gate:decision` "
    "when done."
)

app = typer.Typer(
    name="leitwerk",
    help="Reusable agentic software factory engine (Rootless Podman, Holdouts, Project Status).",
    no_args_is_help=True,
)
baseline_app = typer.Typer(help="Contract baseline (freeze, check).")
release_app = typer.Typer(help="Release candidate (check).")
gate_app = typer.Typer(help="Old gate commands, replaced by `baseline` and `release`.")
ratchet_app = typer.Typer(help="Metric ratchet baseline (check, update).")
app.add_typer(baseline_app, name="baseline")
app.add_typer(release_app, name="release")
app.add_typer(gate_app, name="gate", hidden=True)
app.add_typer(ratchet_app, name="ratchet")
app.add_typer(report_app, name="report")
app.add_typer(security_app, name="security")
app.add_typer(proposal_app, name="proposal")
app.command("discover")(discover)
app.command("shape")(shape)
app.command("research")(research)


def _static_fitness(root: Path) -> FitnessReport:
    """The fitness scan for reviewer evidence: no project commands, those run in the container."""
    return run_fitness_checks(root, run_commands=False)


def _root(repo_root: Path | None) -> Path:
    return repo_root.resolve() if repo_root is not None else find_repo_root()


def _tidy_worktrees(root: Path) -> None:
    """Remove ticket worktrees whose pull request is merged or closed. Never fails a command."""
    try:
        remove_finished_worktrees(root, keep=root)
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        typer.echo(f"WARNING: could not tidy old worktrees: {exc}", err=True)


def _is_interactive() -> bool:
    return sys.stdin.isatty()


@app.command()
def init(
    target_dir: Annotated[
        Path | None,
        typer.Option("--target-dir", help="Target project directory (default: current directory)"),
    ] = None,
    project_name: Annotated[
        str | None,
        typer.Option("--project-name", help="Project name (default: directory name)"),
    ] = None,
    runtime: Annotated[
        str | None,
        typer.Option(
            "--runtime",
            help="Execution runtime: podman, bwrap, or unboxed (prompted interactively if omitted)",
        ),
    ] = None,
    unsafe: Annotated[
        bool,
        typer.Option("--unsafe", help="Confirm unsandboxed execution when --runtime unboxed"),
    ] = False,
    forge: Annotated[
        str | None,
        typer.Option(
            "--forge",
            help="Control plane / forge: github, none (planned: gitlab, gitea, jira)",
        ),
    ] = None,
    forge_owner: Annotated[
        str | None,
        typer.Option(
            "--forge-owner",
            "--codeowner",
            help="Forge owner / CODEOWNERS handle (e.g. @hgn for GitHub)",
        ),
    ] = None,
    setup_forge: Annotated[
        bool | None,
        typer.Option(
            "--setup-forge/--no-setup-forge",
            help="Configure remote forge labels immediately (e.g. 15 GitHub labels)",
        ),
    ] = None,
    protect_branch: Annotated[
        bool | None,
        typer.Option(
            "--protect-branch/--no-protect-branch",
            help="Protect the default branch (PR required, review gate); needs --setup-forge",
        ),
    ] = None,
    build_containers: Annotated[
        bool | None,
        typer.Option(
            "--build-containers/--no-build-containers",
            help="Build layered containers (default: true for podman, false for bwrap/unboxed)",
        ),
    ] = None,
    leitwerk_repo: Annotated[
        str,
        typer.Option("--leitwerk-repo", help="GitHub repo hosting reusable Leitwerk workflows"),
    ] = DEFAULT_LEITWERK_REPO,
    leitwerk_ref: Annotated[
        str,
        typer.Option("--leitwerk-ref", help="Pinned Leitwerk tag or branch for CI workflows"),
    ] = DEFAULT_LEITWERK_REF,
) -> None:
    """Bootstrap the complete Leitwerk shell inside a project repository (pure Python)."""
    interactive = _is_interactive()
    target = (target_dir or Path.cwd()).resolve()

    resolved_runtime_raw = runtime
    if resolved_runtime_raw is None:
        if not interactive:
            typer.echo(
                "ERROR: --runtime is required in non-interactive mode "
                "(choose: podman, bwrap, or unboxed --unsafe).",
                err=True,
            )
            raise typer.Exit(code=2)
        resolved_runtime_raw = str(
            typer.prompt("Execution runtime [podman/bwrap/unboxed]", default="podman")
        )
    resolved_runtime = resolved_runtime_raw.strip().lower()
    if resolved_runtime not in {"podman", "bwrap", "unboxed"}:
        typer.echo("ERROR: --runtime must be one of: podman, bwrap, unboxed.", err=True)
        raise typer.Exit(code=2)

    if resolved_runtime == "unboxed" and not unsafe:
        if interactive:
            confirmed = typer.confirm(
                "Enable unsandboxed 'unboxed' mode (no container or kernel sandbox)?",
                default=False,
            )
            if not confirmed:
                typer.echo("Aborted.", err=True)
                raise typer.Exit(code=2)
        else:
            typer.echo(
                "ERROR: --runtime unboxed disables sandboxing. Pass --unsafe to confirm.",
                err=True,
            )
            raise typer.Exit(code=2)

    resolved_forge_raw = forge
    if resolved_forge_raw is None:
        if interactive:
            resolved_forge_raw = str(
                typer.prompt(
                    "Control plane / forge [github/none] (planned: gitlab, gitea, jira)",
                    default="github",
                )
            )
        else:
            resolved_forge_raw = "github"
    resolved_forge = resolved_forge_raw.strip().lower()
    if resolved_forge in PLANNED_FORGES:
        typer.echo(
            f"ERROR: forge '{resolved_forge}' is not yet implemented "
            f"(supported today: {', '.join(SUPPORTED_FORGES)}).",
            err=True,
        )
        raise typer.Exit(code=2)
    if resolved_forge not in SUPPORTED_FORGES:
        typer.echo(
            f"ERROR: unknown --forge '{resolved_forge}'. "
            f"Supported: {', '.join(SUPPORTED_FORGES)} (planned: {', '.join(PLANNED_FORGES)}).",
            err=True,
        )
        raise typer.Exit(code=2)

    resolved_owner = forge_owner
    if resolved_owner is None:
        if interactive and resolved_forge != "none":
            resolved_owner = str(typer.prompt("Forge owner / handle (e.g. @hgn)", default="@owner"))
        else:
            resolved_owner = "@owner"

    effective_setup_forge = setup_forge
    if effective_setup_forge is None:
        if interactive and resolved_forge == "github":
            effective_setup_forge = typer.confirm(
                "Configure all Leitwerk GitHub labels on origin now?",
                default=False,
            )
        else:
            effective_setup_forge = False

    effective_protect = protect_branch
    if effective_protect is None:
        effective_protect = (
            bool(effective_setup_forge)
            and interactive
            and typer.confirm(
                "Protect the default branch (PR required, agent review gate)?", default=False
            )
        )

    # Podman implicitly builds layered containers unless --no-build-containers is set.
    effective_build = (
        (resolved_runtime == "podman") if build_containers is None else build_containers
    )

    rt_typed: RuntimeBackend = resolved_runtime  # type: ignore[assignment]
    forge_typed: ForgeBackend = resolved_forge  # type: ignore[assignment]
    try:
        report = init_project(
            target,
            project_name=project_name,
            owner=resolved_owner,
            runtime=rt_typed,
            forge=forge_typed,
            leitwerk_repo=leitwerk_repo,
            leitwerk_ref=leitwerk_ref,
            setup_forge=effective_setup_forge,
            protect_branch=effective_protect and bool(effective_setup_forge),
            build_containers=effective_build,
        )
    except (RuntimeError, ValueError) as exc:
        typer.echo(f"ERROR: {exc}", err=True)
        raise typer.Exit(code=1) from None

    typer.echo(
        f"OK: initialized Leitwerk in {target} "
        f"(created={len(report.created)}, updated={len(report.updated)}, "
        f"kept_existing={len(report.skipped_existing)})."
    )
    for note in report.notes:
        typer.echo(f"  - {note}", err=note.startswith("WARNING"))


@app.command()
def phase(
    target: Annotated[
        str | None,
        typer.Argument(help="Target phase: concept, develop or maintain (omit to inspect)"),
    ] = None,
    baseline: Annotated[
        str | None,
        typer.Option(
            "--baseline",
            help="Name of the baseline the concept check freezes "
            "(default: the last lock name with its number raised)",
        ),
    ] = None,
    no_github: Annotated[
        bool, typer.Option("--no-github", help="Do not use GitHub (a switch is then refused)")
    ] = False,
    repo_root: Annotated[Path | None, typer.Option("--repo-root")] = None,
) -> None:
    """Show or switch the project phase of this checkout: concept, develop or maintain.

    Moving down is always free. Moving up needs the phase checks. No switch while work runs.
    A check that finds work stops with its findings and a pull request: fix, merge, run again.
    Exit codes: 0 switched or shown, 1 refused or check open, 2 usage, 3 quota pause, 4 auth pause.
    """
    root = _root(repo_root)
    try:
        current = current_phase(root)
    except PhaseError as exc:
        typer.echo(f"ERROR: {exc}", err=True)
        raise typer.Exit(code=1) from None
    if target is None:
        _show_phase(root, current, no_github=no_github)
        return

    normalized = target.strip().lower()
    if normalized in RENAMED_PHASES:
        new_name = RENAMED_PHASES[normalized]
        typer.echo(
            f"ERROR: {normalized} is now {new_name}: run leitwerk phase {new_name}", err=True
        )
        raise typer.Exit(code=2)
    if normalized not in PROJECT_PHASES:
        typer.echo(f"ERROR: phase must be one of: {', '.join(PROJECT_PHASES)}.", err=True)
        raise typer.Exit(code=2)
    wanted = normalized
    if os.environ.get(PHASE_ENV_VAR, "").strip():
        typer.echo(
            f"ERROR: {PHASE_ENV_VAR} is set in the environment and wins over local.toml. "
            "Unset it to switch.",
            err=True,
        )
        raise typer.Exit(code=1)
    if wanted == current:
        typer.echo(f"OK: project phase is already '{wanted}'.")
        return

    _refuse_while_running(root, no_github=no_github)
    upward = is_upward(current, wanted)
    if upward:
        _run_phase_checks(root, current, wanted, baseline=baseline)
    set_phase(root, wanted)
    typer.echo(f"OK: project phase set to '{wanted}' (this checkout, .leitwerk/local.toml).")
    typer.echo(PHASE_RULES[wanted])
    if upward and wanted == "maintain":
        _print_hardening_backlog(root, no_github=no_github)


def _check_runner(root: Path) -> RoleRunner:
    """The role runner of the phase checks: one structured answer, pauses become CheckPauseError."""

    def run(wt: Path, role: str, skill: str, prompt: str) -> dict[str, object]:
        full = f"{prompt}\n\n{reviewer_phase_prompt(phase_label(root))}"
        started = time.monotonic()
        try:
            payload, _changed, usage = _run_role(wt, role, full, skill=skill)
        except (RuntimeError, ValueError, OSError) as exc:
            _record_role_error(
                wt,
                role,
                label=f"phase check: {skill}",
                started=started,
                exc=exc,
                metrics_root=root,
            )
            if isinstance(exc, AuthExpiredError):
                raise CheckPauseError(
                    f"auth expired; re-run leitwerk auth-<harness>: {exc}", 4
                ) from None
            if isinstance(exc, QuotaExceededError):
                _echo_quota_action(exc.label)
                raise CheckPauseError(f"quota or rate limit: {exc}", 3) from None
            raise CheckError(f"the {role} stopped: {exc}") from None
        _record_role_run(
            wt,
            role,
            issue=None,
            label=f"phase check: {skill}",
            status=str(payload.get("status", "ok")),
            elapsed=time.monotonic() - started,
            usage=usage,
            metrics_root=root,
        )
        return payload

    return run


def _run_phase_checks(
    root: Path, current: ProjectPhase | None, wanted: ProjectPhase, *, baseline: str | None
) -> None:
    """The checks of an upward switch, in order: concept, then quality. Exits when one is open."""
    runner = _check_runner(root)
    steps: list[Callable[[], CheckResult]] = []
    if phase_rank(current) < 1 <= phase_rank(wanted):
        steps.append(
            lambda: ensure_concept_check(root, target=wanted, baseline=baseline, runner=runner)
        )
    if wanted == "maintain":
        steps.append(lambda: ensure_quality_check(root, target=wanted, runner=runner))
    for step in steps:
        try:
            result = step()
        except CheckError as exc:
            typer.echo(f"ERROR: {exc}", err=True)
            raise typer.Exit(code=exc.code if isinstance(exc, CheckPauseError) else 1) from None
        for line in result.lines:
            typer.echo(line, err=not result.passed)
        if not result.passed:
            raise typer.Exit(code=result.exit_code or 1)


def _show_phase(root: Path, current: ProjectPhase | None, *, no_github: bool = False) -> None:
    if current is None:
        typer.echo("Project phase: not set (this checkout). Run `leitwerk phase <name>`.")
        typer.echo(f"Phases: {', '.join(PROJECT_PHASES)}.")
    else:
        rounds = load_budgets_config(root).phase.review_rounds(current)
        typer.echo(f"Project phase: {current} (this checkout, review rounds: {rounds})")
        typer.echo(PHASE_RULES[current])
    for line in summary_lines(
        root,
        current,
        github=not no_github,
        running_fn=running_work,
        scope_fn=quality_scope,
    ):
        typer.echo(line)


def _refuse_while_running(root: Path, *, no_github: bool) -> None:
    """No phase switch while work runs. Without GitHub the work cannot be seen: refuse too."""
    if no_github:
        typer.echo(
            "ERROR: cannot check for running work with --no-github; the switch is refused.",
            err=True,
        )
        raise typer.Exit(code=1)
    try:
        items = running_work(root)
    except RuntimeError as exc:
        typer.echo(f"ERROR: cannot check for running work: {exc}. The switch is refused.", err=True)
        raise typer.Exit(code=1) from None
    if items:
        typer.echo("Work is running:", err=True)
        for item in items:
            typer.echo(f"  {item}", err=True)
        typer.echo("ERROR: finish or close this work, then switch the phase.", err=True)
        raise typer.Exit(code=1)


def _phase_name(root: Path) -> str:
    """Active phase for one-line headers."""
    return phase_label(root)


def _review_phase(root: Path) -> str:
    """Phase to record on a review: empty when this checkout has none."""
    try:
        return current_phase(root) or ""
    except PhaseError:
        return ""


def _implementation_phase(root: Path) -> ProjectPhase:
    """Phase for work that writes code. No phase and concept stop the command."""
    try:
        return require_implementation_phase(root)
    except PhaseError as exc:
        typer.echo(f"ERROR: {exc}", err=True)
        raise typer.Exit(code=1) from None


def _gate_header(root: Path, name: str) -> None:
    phase = _phase_name(root)
    typer.echo(f"==> {name} [phase: {phase}]{header_tag(factory_state_dir(root))}", err=True)


def _echo_quota_action(adapter_name: str | None = None) -> None:
    adapter = f" for {adapter_name}" if adapter_name else ""
    typer.echo(
        f"Quota reached{adapter}. No profile was changed. Choose a profile manually with `leitwerk "
        "model-profile --list` and `leitwerk model-profile NAME`.",
        err=True,
    )


def _print_hardening_backlog(root: Path, *, no_github: bool) -> None:
    if no_github or shutil.which("gh") is None:
        typer.echo("Skipped the hardening backlog (no GitHub). Look for issues labeled `deferred`.")
        return
    try:
        issues = list_deferred_issues(root)
    except (RuntimeError, ValueError) as exc:
        typer.echo(f"WARNING: could not list deferred issues: {exc}", err=True)
        return
    if not issues:
        typer.echo("No open issues labeled `deferred`.")
        return
    typer.echo(f"Hardening backlog: {len(issues)} open issue(s) labeled `deferred`:")
    for number, title in issues:
        typer.echo(f"  #{number} {title}")


@app.command()
def upgrade(
    leitwerk_ref: Annotated[
        str | None,
        typer.Option("--leitwerk-ref", help="New Leitwerk tag/ref for workflow wrappers"),
    ] = None,
    force: Annotated[
        bool,
        typer.Option("--force", help="Overwrite locally modified managed files"),
    ] = False,
    adopt_extra_lines: Annotated[
        bool,
        typer.Option(
            "--adopt-extra-lines",
            help="Move extra lines of AGENTS.md 'Layout and Boundaries' into the project block",
        ),
    ] = False,
    repo_root: Annotated[Path | None, typer.Option("--repo-root")] = None,
) -> None:
    """Upgrade Leitwerk-managed files, leaving specs, implementation code and skills alone."""
    root = _root(repo_root)
    try:
        report = upgrade_project(
            root, leitwerk_ref=leitwerk_ref, force=force, adopt_extra_lines=adopt_extra_lines
        )
    except (FileNotFoundError, RuntimeError) as exc:
        typer.echo(f"ERROR: {exc}", err=True)
        raise typer.Exit(code=1) from None

    typer.echo(
        f"OK: upgraded Leitwerk in {root} "
        f"(created={len(report.created)}, updated={len(report.updated)}, "
        f"skipped_modified={len(report.skipped_modified)})."
    )
    for rel in report.skipped_modified:
        typer.echo(f"  SKIPPED (locally modified; use --force to overwrite): {rel}")
    for note in report.notes:
        typer.echo(f"  - {note}", err=note.startswith("WARNING"))
    if shutil.which("gh") is not None and forge_is_github(root):
        protected, detail = protection_report(root)
        if not protected:
            typer.echo(f"HINT: branch protection {detail}. Run `leitwerk protect`.")


@app.command(help="Check that the tools Leitwerk needs are installed.")
def doctor(
    repo_root: Annotated[Path | None, typer.Option("--repo-root")] = None,
) -> None:
    root = _root(repo_root)
    active_runtime = load_budgets_config(root).container.runtime
    checks: list[tuple[str, bool, str]] = [
        ("git", shutil.which("git") is not None, "required"),
        ("gh", shutil.which("gh") is not None, "required for GitHub control plane"),
        ("uv", shutil.which("uv") is not None, "required for Python engine"),
        (
            "podman",
            podman_available(),
            "rootless container runtime"
            + (" (ACTIVE)" if active_runtime == "podman" else " (optional)"),
        ),
        (
            "bwrap",
            bwrap_available(),
            "bubblewrap Linux sandbox"
            + (" (ACTIVE)" if active_runtime == "bwrap" else " (optional)"),
        ),
    ]
    try:
        used_specs: dict[str, set[str]] = {}
        for cfg in load_roles_config(root).roles.values():
            used_specs.setdefault(cfg.adapter, set()).add(str(cfg.spec))
    except (FileNotFoundError, ValueError) as exc:
        used_specs = {}
        checks.append(("role configuration", False, str(exc)))
    for adapter_name in sorted(used_specs):
        specs = ", ".join(sorted(used_specs[adapter_name]))
        checks.append(
            (adapter_name, shutil.which(adapter_name) is not None, f"harness CLI: {specs}")
        )
        checks.append(
            (
                f"{adapter_name} login",
                adapter_logged_in(adapter_name),
                f"run `leitwerk auth-{adapter_name}` or log in with the CLI",
            )
        )
    claude_link = root / "CLAUDE.md"
    checks.append(
        (
            "CLAUDE.md symlink",
            claude_link.is_symlink() and claude_link.readlink() == Path("AGENTS.md"),
            "must link to AGENTS.md (run `leitwerk upgrade`)",
        )
    )
    branch_proc = subprocess.run(
        ["git", "-C", str(root), "show-ref", "--verify", "--quiet", "refs/heads/holdout/main"],
        check=False,
    )
    checks.append(("branch holdout/main", branch_proc.returncode == 0, "orphan holdout branch"))
    has_implementation_toml = (factory_state_dir(root) / "config/implementation.toml").is_file()
    format_steps = (
        collect_implementation_steps(root, ("format",)) if has_implementation_toml else []
    )
    for _, argv in format_steps:
        checks.append(
            (
                f"format: {argv[0]}",
                shutil.which(argv[0]) is not None,
                "implementation.toml format command",
            )
        )

    if shutil.which("gh") is not None and forge_is_github(root):
        protected, detail = protection_report(root)
        hint = detail if protected else f"{detail}; run `leitwerk protect` (optional)"
        checks.append(("branch protection", protected, hint))

    failed = False
    typer.echo(f"Configured execution runtime: {active_runtime}")
    for name, ok, hint in checks:
        mark = "OK  " if ok else "MISS"
        typer.echo(f"[{mark}] {name:<20} {hint}")
        if not ok and "(optional)" not in hint:
            failed = True
    if failed:
        raise typer.Exit(code=1)


@app.command("model-profile")
def model_profile(
    name: Annotated[str | None, typer.Argument(help="Profile to select.")] = None,
    list_all: Annotated[bool, typer.Option("--list", help="List the profiles.")] = False,
    clear: Annotated[bool, typer.Option("--none", help="Use the project roles.toml.")] = False,
    migrate: Annotated[
        bool,
        typer.Option("--migrate", help="Rewrite old adapter/model/effort rows to model specs."),
    ] = False,
    repo_root: Annotated[Path | None, typer.Option("--repo-root")] = None,
) -> None:
    """Show, list or select the model profile of this workstation.

    Profiles live in .leitwerk/config/model-profiles.toml, the selection in .leitwerk/local.toml.
    Exit codes: 0 done, 1 unknown or refused profile or no project found, 2 bad arguments.
    """
    if sum([name is not None, list_all, clear, migrate]) > 1:
        typer.echo("ERROR: use only one of NAME, --list, --none, --migrate.", err=True)
        raise typer.Exit(code=2)
    try:
        root = _root(repo_root)
        state = factory_state_dir(root)
        if migrate:
            changed = migrate_files(state)
            for path in changed:
                typer.echo(f"Rewrote {path.relative_to(root)} to model specs.")
            if not changed:
                typer.echo("Nothing to migrate: model configuration is already in spec form.")
        elif list_all:
            _echo_profile_list(state)
        elif name is not None or clear:
            _switch_model_profile(root, name)
        else:
            _echo_model_profile(root)
    except (FileNotFoundError, ModelProfileError) as exc:
        typer.echo(f"ERROR: {exc}", err=True)
        raise typer.Exit(code=1) from None


def _echo_profile_list(state: Path) -> None:
    active = active_profile(state)
    for profile_name, summary in list_profiles(load_profiles(state)):
        mark = "*" if active is not None and active.name == profile_name else " "
        typer.echo(f"{mark} {profile_name:<18} {summary}")


def _switch_model_profile(root: Path, name: str | None) -> None:
    state = factory_state_dir(root)
    select_profile(state, load_project_roles_config(root), name)
    if name is None:
        typer.echo("Model profile cleared: the project roles.toml applies from the next run.")
    else:
        typer.echo(f"Model profile {name} is active from the next run. Running tickets go on.")
    if os.environ.get(MODEL_PROFILE_ENV):
        typer.echo(f"NOTE: {MODEL_PROFILE_ENV} is set in this shell and overrides the selection.")


def _echo_model_profile(root: Path) -> None:
    state = factory_state_dir(root)
    active = active_profile(state)
    if active is None:
        typer.echo("Model profile: none (project roles.toml as is)")
    else:
        where = (
            f"env {MODEL_PROFILE_ENV}" if active.source == "env" else "file .leitwerk/local.toml"
        )
        typer.echo(f"Model profile: {active.name} (source: {where})")
    typer.echo("")
    typer.echo(f"{'role':<24} model (maker:model@effort/harness)")
    for role, cfg in load_roles_config(root).roles.items():
        typer.echo(f"{role:<24} {cfg.spec}")


def _stamp_step_sha(steps: list[JournalStep], role: str, sha: str) -> None:
    """Record the commit a role's newest step led to, once the commit exists."""
    for index in range(len(steps) - 1, -1, -1):
        if steps[index].role == role:
            steps[index] = replace(steps[index], sha=sha)
            return


@app.command()
def guide() -> None:
    """Print the operator handbook for agents that run Leitwerk on behalf of a human."""
    typer.echo((TEMPLATES_DIR / "docs/operator-guide.md").read_text(encoding="utf-8"), nl=False)


@app.command(help="Validate specs/ and the factory files.")
def validate(
    repo_root: Annotated[Path | None, typer.Option("--repo-root")] = None,
) -> None:
    root = _root(repo_root)
    report = validate_repo(root)
    for line in report.info:
        typer.echo(f"INFO: {line}", err=True)
    for line in report.warnings:
        typer.echo(f"WARNING: {line}", err=True)
    if report.ok:
        typer.echo(f"OK: {report.checked_files} files checked, 0 violations.")
        return
    for err in report.errors:
        typer.echo(f"ERROR: {err}", err=True)
    raise typer.Exit(code=1)


@app.command()
def debt(
    repo_root: Annotated[Path | None, typer.Option("--repo-root")] = None,
) -> None:
    """List shortcut markers."""
    root = _root(repo_root)
    try:
        rows = format_ledger(collect_shortcuts(root))
    except (RuntimeError, ValueError) as exc:
        typer.echo(f"ERROR: {exc}", err=True)
        raise typer.Exit(code=1) from None
    for row in rows:
        typer.echo(row)


def _run_path_guard(role: str, base: str, head: str, repo_root: Path | None) -> None:
    root = _root(repo_root)
    violations = validate_git_diff(root, role, base, head)
    if not violations:
        typer.echo(f"OK: diff for role '{role}' matches path guard.")
        return
    for item in violations:
        typer.echo(f"ERROR: {item}", err=True)
    raise typer.Exit(code=1)


@app.command("validate-diff", help="Check that a role changed only the paths it may write.")
def validate_diff(
    role: Annotated[str, typer.Option("--role")],
    base: Annotated[str, typer.Option("--base")],
    head: Annotated[str, typer.Option("--head")],
    repo_root: Annotated[Path | None, typer.Option("--repo-root")] = None,
) -> None:
    _run_path_guard(role, base, head, repo_root)


@app.command("path-guard")
def path_guard(
    role: Annotated[str, typer.Option("--role")],
    base: Annotated[str, typer.Option("--base")],
    head: Annotated[str, typer.Option("--head")],
    repo_root: Annotated[Path | None, typer.Option("--repo-root")] = None,
) -> None:
    """Enforce role write boundaries on a git diff range."""
    _run_path_guard(role, base, head, repo_root)


@app.command("proposal-guard")
def proposal_guard(
    base: Annotated[str, typer.Option("--base")],
    head: Annotated[str, typer.Option("--head")],
    pr: Annotated[str, typer.Option("--pr", help="PR number, for the `Proposal: #N` line")],
    repo_root: Annotated[Path | None, typer.Option("--repo-root")] = None,
) -> None:
    """Fail a PR that changes the contract or the vision without an accepted proposal."""
    root = _root(repo_root)
    try:
        result = run_guard(root, base, head, pr)
    except RuntimeError as exc:
        typer.echo(f"ERROR: {exc}", err=True)
        raise typer.Exit(code=1) from None
    for note in result.notes:
        typer.echo(note)
    for warning in result.warnings:
        typer.echo(f"WARNING: {warning}", err=True)
    for error in result.errors:
        typer.echo(f"ERROR: {error}", err=True)
    if not result.ok:
        raise typer.Exit(code=1)
    typer.echo("OK: proposal gate passed" + (" with warnings." if result.warnings else "."))


@ratchet_app.command("check", help="Compare observed metrics with the ratchet baseline.")
def ratchet_check(
    metrics_json: Annotated[str | None, typer.Option("--metrics-json")] = None,
    metrics_file: Annotated[
        Path | None,
        typer.Option("--metrics-file", help="Optional JSON file with coverage/mutation metrics"),
    ] = None,
    allow_override: Annotated[bool, typer.Option("--allow-override")] = False,
    repo_root: Annotated[Path | None, typer.Option("--repo-root")] = None,
) -> None:
    root = _root(repo_root)
    report = validate_repo(root)
    observed: dict[str, float] = {
        "factory_validate_errors": float(len(report.errors)),
        BLIND_METRIC: float(len(blind_requirement_ids(root))),
    }
    if metrics_file is not None and metrics_file.is_file():
        observed.update(
            {k: float(v) for k, v in json.loads(metrics_file.read_text(encoding="utf-8")).items()}
        )
    if metrics_json:
        observed.update({k: float(v) for k, v in json.loads(metrics_json).items()})
    res = evaluate_ratchet(root, observed, allow_override=allow_override)
    for imp in res.improvements:
        typer.echo(f"IMPROVED: {imp}")
    for reg in res.regressions:
        typer.echo(f"REGRESSION: {reg}", err=True)
    if not res.ok:
        raise typer.Exit(code=1)
    typer.echo("OK: ratchet passed.")


@ratchet_app.command("update", help="Raise the ratchet baseline to the observed metrics.")
def ratchet_update(
    metrics_json: Annotated[str | None, typer.Option("--metrics-json")] = None,
    metrics_file: Annotated[
        Path | None,
        typer.Option("--metrics-file", help="Optional JSON file with coverage/mutation metrics"),
    ] = None,
    allow_override: Annotated[bool, typer.Option("--allow-override")] = False,
    repo_root: Annotated[Path | None, typer.Option("--repo-root")] = None,
) -> None:
    root = _root(repo_root)
    observed: dict[str, float] = {BLIND_METRIC: float(len(blind_requirement_ids(root)))}
    if metrics_file is not None and metrics_file.is_file():
        observed.update(
            {k: float(v) for k, v in json.loads(metrics_file.read_text(encoding="utf-8")).items()}
        )
    if metrics_json:
        observed.update({k: float(v) for k, v in json.loads(metrics_json).items()})
    if not observed:
        typer.echo("ERROR: provide --metrics-json or --metrics-file.", err=True)
        raise typer.Exit(code=2)
    res = update_ratchet(root, observed, allow_override=allow_override)
    if not res.ok:
        for reg in res.regressions:
            typer.echo(f"REGRESSION: {reg}", err=True)
        raise typer.Exit(code=1)
    typer.echo("OK: ratchet updated.")


@baseline_app.command("freeze", help="Freeze the contract in specs/ into baseline.lock.json.")
def baseline_freeze(
    baseline: Annotated[str, typer.Option("--baseline")],
    repo_root: Annotated[Path | None, typer.Option("--repo-root")] = None,
) -> None:
    _gate_header(_root(repo_root), "Baseline freeze")
    res = run_entry_gate(_root(repo_root), baseline)
    for msg in res.messages:
        typer.echo(msg, err=not res.ok)
    for warning in res.warnings:
        typer.echo(f"WARNING: {warning}", err=True)
    if not res.ok:
        raise typer.Exit(code=1)


@baseline_app.command("check", help="Check that specs/ still matches the frozen baseline.")
def baseline_check(
    repo_root: Annotated[Path | None, typer.Option("--repo-root")] = None,
) -> None:
    _gate_header(_root(repo_root), "Baseline check")
    res = run_ticket_gate(_root(repo_root))
    for msg in res.messages:
        typer.echo(msg, err=not res.ok)
    if not res.ok:
        raise typer.Exit(code=1)


@release_app.command(
    "check", help="Build the release candidate, run the holdouts, write evidence.json."
)
def release_check(
    milestone: Annotated[str, typer.Option("--milestone")],
    out_dir: Annotated[Path, typer.Option("--out-dir")],
    holdout_root: Annotated[Path | None, typer.Option("--holdout-root")] = None,
    repo_root: Annotated[Path | None, typer.Option("--repo-root")] = None,
) -> None:
    _gate_header(_root(repo_root), "Release check")
    res = run_exit_gate(
        _root(repo_root),
        holdout_root=holdout_root,
        milestone=milestone,
        out_dir=out_dir,
    )
    for msg in res.messages:
        typer.echo(msg, err=not res.ok)
    if not res.ok:
        raise typer.Exit(code=1)


_OLD_GATE_COMMANDS = {
    "entry": "leitwerk baseline freeze",
    "ticket": "leitwerk baseline check",
    "exit": "leitwerk release check",
    "pilot-exit": "leitwerk phase maintain",
}


def _old_gate_command(old_name: str, new_command: str) -> Callable[[], None]:
    def command() -> None:
        typer.echo(f"`gate {old_name}` is now `{new_command}`", err=True)
        raise typer.Exit(code=2)

    command.__doc__ = f"Replaced by `{new_command}`."
    return command


for _old_name, _new_command in _OLD_GATE_COMMANDS.items():
    # Swallow the old options so the hint shows instead of a usage error.
    gate_app.command(
        _old_name,
        context_settings={"allow_extra_args": True, "ignore_unknown_options": True},
    )(_old_gate_command(_old_name, _new_command))


@app.command("init-github", help="Create the GitHub labels Leitwerk uses.")
def init_github(
    repo_root: Annotated[Path | None, typer.Option("--repo-root")] = None,
) -> None:
    errors = init_github_labels(_root(repo_root))
    if errors:
        for err in errors:
            typer.echo(f"ERROR: {err}", err=True)
        raise typer.Exit(code=1)
    typer.echo("OK: all GitHub labels configured.")


@app.command("review-status")
def review_status(
    pr: Annotated[
        str | None, typer.Option("--pr", help="PR number (default: current branch)")
    ] = None,
    show: Annotated[bool, typer.Option("--show", help="Print the status of the PR head")] = False,
    approve: Annotated[
        bool, typer.Option("--approve", help="Human override: mark the PR head reviewed")
    ] = False,
    reason: Annotated[str | None, typer.Option("--reason", help="Why the override is OK")] = None,
    skip_unreviewed: Annotated[
        bool,
        typer.Option(
            "--skip-unreviewed",
            help="CI: set success when --base...--head changes nothing a review covers; "
            "with --pr, carry over an earlier review when the own change is unchanged",
        ),
    ] = False,
    carry_merge: Annotated[
        bool,
        typer.Option(
            "--carry-merge",
            help="With --skip-unreviewed: carry an approval over a clean merge of the base branch",
        ),
    ] = False,
    base: Annotated[str | None, typer.Option("--base", help="Base commit (with CI mode)")] = None,
    head: Annotated[str | None, typer.Option("--head", help="Head commit (with CI mode)")] = None,
    repo_root: Annotated[Path | None, typer.Option("--repo-root")] = None,
) -> None:
    """Inspect or override the leitwerk/review commit status that gates merging."""
    root = _root(repo_root)
    if sum([show, approve, skip_unreviewed]) != 1:
        typer.echo("ERROR: pass exactly one of --show, --approve, --skip-unreviewed.", err=True)
        raise typer.Exit(code=2)
    if skip_unreviewed and not (base and head):
        typer.echo("ERROR: --skip-unreviewed needs --base and --head.", err=True)
        raise typer.Exit(code=2)
    if approve and not (reason and reason.strip()):
        typer.echo('ERROR: --approve needs --reason "<text>".', err=True)
        raise typer.Exit(code=2)
    # typer.Exit is a RuntimeError, so all argument checks stay outside the try block.
    try:
        if skip_unreviewed:
            if pr:
                blocker = blind_test_blocker(root, pr=pr, base=str(base), head=str(head))
                if blocker:
                    res = set_commit_status(root, str(head), "failure", blocker)
                    if not res.ok:
                        typer.echo(f"WARNING: could not set status: {res.stderr.strip()}", err=True)
                    raise RuntimeError(blocker)
            outcome = mark_review_not_required(root, str(base), str(head))
            typer.echo(outcome)
            if outcome == "required" and carry_merge:
                merged = carry_over_merge_review(root, str(base), str(head))
                typer.echo(merged)
                if merged == "carried":
                    return
            if outcome == "required" and pr:
                typer.echo(carry_over_review(root, str(base), str(head), pr))
            return
        pull = fetch_pull_request(root, pr)
        if approve:
            approve_by_human(root, pull, str(reason).strip())
            typer.echo(f"OK: human override recorded on PR #{pull.number} ({pull.head_sha[:12]}).")
            return
        typer.echo(show_review_status(root, pull.head_sha))
    except (RuntimeError, ValueError, OSError) as exc:
        typer.echo(f"ERROR: {exc}", err=True)
        raise typer.Exit(code=1) from None


@app.command()
def protect(
    dry_run: Annotated[
        bool, typer.Option("--dry-run", help="Print the protection payload, change nothing")
    ] = False,
    show: Annotated[bool, typer.Option("--show", help="Print the current protection")] = False,
    branch: Annotated[
        str | None, typer.Option("--branch", help="Branch to protect (default: repo default)")
    ] = None,
    repo_root: Annotated[Path | None, typer.Option("--repo-root")] = None,
) -> None:
    """Protect the default branch: PR required, review gate, no force push, admins included."""
    root = _root(repo_root)
    try:
        if dry_run:
            typer.echo(json.dumps(protection_payload(required_checks(root)), indent=2))
            return
        target = branch or default_branch(root)
        if show:
            current = fetch_protection(root, target)
            typer.echo(
                json.dumps(current, indent=2) if current is not None else f"{target}: not protected"
            )
            return
        apply_protection(root, target)
    except (RuntimeError, ValueError, OSError) as exc:
        typer.echo(f"ERROR: {exc}", err=True)
        raise typer.Exit(code=1) from None
    typer.echo(f"OK: '{target}' protected ({', '.join(required_checks(root))}).")


@app.command("sync-snapshot", help="Export the issues of a milestone to a JSON file.")
def sync_snapshot(
    milestone: Annotated[str, typer.Option("--milestone")],
    out_file: Annotated[Path, typer.Option("--out-file")],
    repo_root: Annotated[Path | None, typer.Option("--repo-root")] = None,
) -> None:
    count = export_feature_snapshot(_root(repo_root), milestone, out_file)
    typer.echo(f"OK: exported {count} issues to {out_file}.")


@app.command("create-issues")
def create_issues(
    from_file: Annotated[Path, typer.Option("--from", help="Path to ticket-slicer JSON file")],
    milestone: Annotated[str, typer.Option("--milestone", help="Target GitHub milestone")],
    dry_run: Annotated[bool, typer.Option("--dry-run")] = False,
    repo_root: Annotated[Path | None, typer.Option("--repo-root")] = None,
) -> None:
    """Create vertical slice GitHub Issues from validated ticket-slicer JSON."""
    try:
        items = create_slice_issues(_root(repo_root), from_file, milestone, dry_run=dry_run)
    except (ValueError, RuntimeError) as exc:
        typer.echo(f"ERROR: {exc}", err=True)
        raise typer.Exit(code=1) from None
    for line in items:
        typer.echo(line)


@app.command("auth-agy")
def auth_agy(
    repo_root: Annotated[Path | None, typer.Option("--repo-root")] = None,
) -> None:
    """One-time interactive agy OAuth login into an isolated factory container keyring."""
    root = _root(repo_root)
    if not podman_available():
        typer.echo("ERROR: podman is not installed locally.", err=True)
        raise typer.Exit(code=1)
    agy_bin = shutil.which("agy")
    if agy_bin is None:
        typer.echo("ERROR: agy binary not found in PATH.", err=True)
        raise typer.Exit(code=1)

    FACTORY_AGY_HOME.mkdir(parents=True, exist_ok=True)
    image = load_budgets_config(root).container.image_agent
    cmd = [
        "podman",
        "run",
        "--rm",
        "-it",
        "--userns=keep-id",
        "--network=host",
        "-e",
        "HOME=/home/agent",
        "-e",
        "FACTORY_START_KEYRING=1",
        "-v",
        f"{FACTORY_AGY_HOME}:/home/agent:rw",
        "-v",
        f"{Path(agy_bin).resolve()}:/usr/local/bin/agy:ro",
        image,
        "agy",
        "--model",
        "gemini-4-hydrogen-low",
        "--print",
        "Reply with OK",
    ]
    typer.echo(f"Starting one-time agy OAuth login into isolated keyring ({FACTORY_AGY_HOME})...")
    proc = subprocess.run(cmd, check=False)
    if proc.returncode != 0:
        raise typer.Exit(code=proc.returncode)


@app.command("auth-claude")
def auth_claude(
    repo_root: Annotated[Path | None, typer.Option("--repo-root")] = None,
) -> None:
    """One-time interactive claude OAuth login into an isolated factory claude-home."""
    root = _root(repo_root)
    if not podman_available():
        typer.echo("ERROR: podman is not installed locally.", err=True)
        raise typer.Exit(code=1)
    claude_bin = shutil.which("claude")
    if claude_bin is None:
        typer.echo("ERROR: claude binary not found in PATH.", err=True)
        raise typer.Exit(code=1)

    FACTORY_CLAUDE_HOME.mkdir(parents=True, exist_ok=True)
    image = load_budgets_config(root).container.image_agent
    cmd = [
        "podman",
        "run",
        "--rm",
        "-it",
        "--userns=keep-id",
        "--network=host",
        "-e",
        "HOME=/home/agent",
        "-v",
        f"{FACTORY_CLAUDE_HOME}:/home/agent:rw",
        "-v",
        f"{Path(claude_bin).resolve()}:/usr/local/bin/claude:ro",
        image,
        "claude",
        "auth",
        "login",
    ]
    typer.echo(
        f"Starting one-time claude OAuth login into isolated home ({FACTORY_CLAUDE_HOME})..."
    )
    proc = subprocess.run(cmd, check=False)
    if proc.returncode != 0:
        raise typer.Exit(code=proc.returncode)


@app.command()
def grill(
    dry_run: Annotated[bool, typer.Option("--dry-run")] = False,
    repo_root: Annotated[Path | None, typer.Option("--repo-root")] = None,
) -> None:
    """Start an interactive specifier grilling session on specs/hlr.yaml."""
    root = _root(repo_root)
    starter_prompt = (
        "Act as the `specifier` role (.agents/roles/specifier.md). "
        "Read specs/hlr.yaml and existing files in specs/. "
        "Run the `grilling` skill: interview me in rounds over the frontier of the "
        "design tree, numbered questions with your recommended answer each, across all 9 "
        "specification branches. "
        "Do not edit any file until I confirm shared understanding. "
        "Then, in this same context, populate specs/glossary.yaml, specs/adr/, "
        "specs/requirements.yaml (via `derive-requirements`), and specs/spec.md "
        "(via `write-spec`), and run `leitwerk validate`."
    )
    _run_specifier_session(root, "grill", starter_prompt, dry_run=dry_run)


@app.command("bootstrap-skills")
def bootstrap_skills(
    dry_run: Annotated[bool, typer.Option("--dry-run")] = False,
    repo_root: Annotated[Path | None, typer.Option("--repo-root")] = None,
) -> None:
    """Run a guided grilling session to add stack, security, testing, and token-saving skills."""
    root = _root(repo_root)
    state_dir = factory_state_dir(root)
    state_rel = state_dir.relative_to(root).as_posix()
    language = "unconfigured"
    if (state_dir / "config/implementation.toml").is_file():
        language = load_implementation_profile(root).implementation.display_languages
    adrs = sorted(p.name for p in (root / "specs/adr").glob("[0-9][0-9][0-9][0-9]-*.md"))
    adr_hint = ", ".join(adrs) if adrs else "none yet"
    starter_prompt = (
        "Act as the `specifier` role (.agents/roles/specifier.md) and run the "
        "`bootstrap-skills` skill (.agents/skills/bootstrap-skills/SKILL.md). "
        f"Detected implementation language: {language}. Existing ADRs: {adr_hint}. "
        f"Read specs/hlr.yaml, specs/adr/*.md, {state_rel}/config/implementation.toml, and "
        ".agents/skills/ first. Interview me one question at a time with your "
        "recommended answer across all 5 branches (language idioms, security review "
        "OWASP/ASVS, domain invariants, verification/PBT/fuzzing, and token efficiency). "
        "Do not write any skill until I confirm. Audit any external skill against OWASP "
        "AST10, keep each SKILL.md <= 150 lines, wire every new skill into .agents/roles/, "
        f"update {state_rel}/config/implementation.toml, and run `leitwerk validate`."
    )
    _run_specifier_session(root, "bootstrap-skills", starter_prompt, dry_run=dry_run)


def _run_specifier_session(root: Path, label: str, prompt: str, *, dry_run: bool) -> None:
    cfg = load_roles_config(root).roles["specifier"]
    cmd = _interactive_command(cfg, prompt)
    if dry_run:
        typer.echo("DRY-RUN: " + " ".join(cmd))
        return
    started = time.monotonic()
    proc = subprocess.run(cmd, cwd=str(root), check=False)
    _record_role_run(
        root,
        "specifier",
        issue=None,
        label=label,
        status="ok" if proc.returncode == 0 else "error",
        elapsed=time.monotonic() - started,
        usage=None,
    )
    if proc.returncode != 0:
        raise typer.Exit(code=proc.returncode)


def _output_tail(stdout: str | bytes | None, stderr: str | bytes | None, lines: int = 8) -> str:
    """Return the last lines a timed-out agent CLI wrote, to show where it stopped."""
    parts: list[str] = []
    for part in (stdout, stderr):
        if isinstance(part, bytes):
            part = part.decode("utf-8", errors="replace")
        if part:
            parts.extend(line[:300] for line in part.splitlines() if line.strip())
    return "\n".join(parts[-lines:])


def _salvage_notes(role: str, exc: AgentStoppedError, branch: str) -> str:
    """Markdown for the halt comment: what was saved, what was refused, what to do next."""
    lines: list[str] = []
    if exc.applied:
        lines.append(
            f"Partial work ({len(exc.applied)} file(s)) was saved on branch `{branch}`. "
            "The next run resumes from it."
        )
    if exc.rejected:
        listed = ", ".join(f"`{p}`" for p in exc.rejected)
        lines.append(f"Not applied, the path guard refused these files: {listed}.")
    if exc.timed_out:
        lines.append(
            f"If the timeout repeats, raise `timeout_seconds` for `{role}` in "
            "`.leitwerk/config/roles.toml`."
        )
    return "\n".join(lines)


def _recorded_cases_text(root: Path, req_ids: list[str]) -> str:
    """The test cases the concept check recorded for these REQs, as mandatory prompt input."""
    block = test_cases_block(root, req_ids)
    if not block:
        return ""
    return (
        "\n\nRecorded test cases (mandatory: every case needs a test that covers it, tagged "
        f"with its REQ ID. You may add more):\n{block}"
    )


def _execute_role(
    root: Path,
    role: str,
    prompt: str,
    *,
    skill: str | None = None,
    issue: str | None = None,
    holdout_root: Path | None = None,
    dry_run: bool = False,
    runtime_override: RuntimeBackend | None = None,
    review_pr: str | None = None,
    review_branch: str | None = None,
    no_github: bool = False,
) -> tuple[dict[str, object], list[str], UsageMetrics]:
    """Run one role; reviewer runs also publish the leitwerk/review commit status."""
    if role != "reviewer" or dry_run:
        return _run_role(
            root,
            role,
            prompt,
            skill=skill,
            issue=issue,
            holdout_root=holdout_root,
            dry_run=dry_run,
            runtime_override=runtime_override,
        )
    reviewer_cfg = load_roles_config(root).roles.get("reviewer")
    model = str(reviewer_cfg.spec) if reviewer_cfg else "unknown"
    gate = (
        None
        if no_github
        else ReviewGate.start(root, model, branch=review_branch, phase=_review_phase(root))
    )
    usage = None
    try:
        payload, changed, usage = _run_role(
            root,
            role,
            prompt,
            skill=skill,
            issue=issue,
            holdout_root=holdout_root,
            dry_run=dry_run,
            runtime_override=runtime_override,
        )
        if gate and review_pr and payload.get("status") in {"ok", "changes_requested"}:
            payload = publish_review(root, review_pr, payload, gate.sha or "")
        if skill == "review-pr":
            payload = approve_without_blockers(payload)
    except Exception as exc:
        if gate:
            gate.fail(str(exc) or type(exc).__name__)
        if usage is not None and isinstance(exc, (RuntimeError, ValueError, PermissionError)):
            raise AgentStoppedError(str(exc), usage=usage) from exc
        raise
    if gate:
        try:
            blocker = (
                blind_test_blocker(root, issue=issue, base=review_base(root) or "HEAD", head="HEAD")
                if issue and not no_github
                else ""
            )
            gate.finish(payload, blocker)
        except (RuntimeError, ValueError, PermissionError) as exc:
            raise AgentStoppedError(str(exc), usage=usage) from exc
    return payload, changed, usage


def _run_role(
    root: Path,
    role: str,
    prompt: str,
    *,
    skill: str | None = None,
    issue: str | None = None,
    holdout_root: Path | None = None,
    dry_run: bool = False,
    runtime_override: RuntimeBackend | None = None,
) -> tuple[dict[str, object], list[str], UsageMetrics]:
    """Run one role once; quotas pause until the user chooses the next action."""
    return _run_role_once(
        root,
        role,
        prompt,
        skill=skill,
        issue=issue,
        holdout_root=holdout_root,
        dry_run=dry_run,
        runtime_override=runtime_override,
    )


def _run_role_once(
    root: Path,
    role: str,
    prompt: str,
    *,
    skill: str | None = None,
    issue: str | None = None,
    holdout_root: Path | None = None,
    dry_run: bool = False,
    runtime_override: RuntimeBackend | None = None,
) -> tuple[dict[str, object], list[str], UsageMetrics]:
    cards = load_role_cards(root)
    roles_cfg = load_roles_config(root)
    if role not in cards or role not in roles_cfg.roles:
        msg = f"unknown role '{role}'."
        raise ValueError(msg)

    card = cards[role]
    if skill is not None and skill not in card.skills:
        msg = f"skill '{skill}' is not assigned to role '{role}'."
        raise ValueError(msg)

    budgets_cfg = load_budgets_config(root)
    backend: RuntimeBackend = runtime_override or budgets_cfg.container.runtime

    container_schema_path: Path | None = None
    host_schema_path: Path | None = None
    target_skills = [skill] if skill else list(card.skills)
    schema_pairs = [
        (
            root / f".agents/skills/{name}/schema.json",
            Path(f"/workspace/.agents/skills/{name}/schema.json"),
        )
        for name in target_skills
        if (root / f".agents/skills/{name}/schema.json").is_file()
    ]
    schema_json: str | None = None
    # The first skill of the card that ships a schema is the role's main output (review-pr for
    # the reviewer, plan-ticket for the planner). Other schemas need an explicit --skill.
    if schema_pairs:
        host_schema_path, container_schema_path = schema_pairs[0]
        schema_json = json.dumps(
            json.loads(host_schema_path.read_text(encoding="utf-8")),
            separators=(",", ":"),
        )

    model_cfg = roles_cfg.roles[role]
    adapter = get_adapter(model_cfg.adapter)
    if not schema_pairs and model_cfg.adapter in BASE_SCHEMA_ADAPTERS:
        # Without any skill schema the model guessed the envelope ("done", no summary).
        schema_json = json.dumps(BASE_RESULT_SCHEMA, separators=(",", ":"))
    skill_hint = f"Active role '{role}', assigned skills: {', '.join(target_skills)}."
    issue_hint = f" Issue #{issue}." if issue else ""
    note = sandbox_note(root, card)
    full_prompt = (
        f"{skill_hint}{issue_hint}\n\n{note}\n\n{prompt}"
        if note
        else (f"{skill_hint}{issue_hint}\n\n{prompt}")
    )
    effective_schema = host_schema_path if backend == "unboxed" else container_schema_path
    needs_holdout = any(
        p == "holdout" or p.startswith("holdout/") for p in (*card.mount_ro, *card.mount_rw)
    )
    auto_wt: Path | None = None
    effective_holdout = holdout_root
    if needs_holdout and effective_holdout is None:
        auto_wt = checkout_holdout_worktree(root)
        effective_holdout = auto_wt

    staged = stage_workspace(
        root,
        card,
        holdout_root=effective_holdout,
        adapter=None if backend == "unboxed" else model_cfg.adapter,
    )
    if role == "reviewer":
        stage_review_context(root, card, staged, issue=issue, fetch_ticket=not dry_run)
    if model_cfg.adapter == "codex" and host_schema_path is not None and host_schema_path.is_file():
        strict_schema = strictify_schema_for_openai(
            json.loads(host_schema_path.read_text(encoding="utf-8"))
        )
        strict_json = json.dumps(strict_schema, indent=2) + "\n"
        if backend == "unboxed" or staged.agent_home is None:
            codex_schema_host = staged.root / "codex-output-schema.json"
            codex_schema_host.write_text(strict_json, encoding="utf-8")
            effective_schema = codex_schema_host
        else:
            codex_schema_host = staged.agent_home / ".codex/output-schema.json"
            codex_schema_host.parent.mkdir(parents=True, exist_ok=True)
            codex_schema_host.write_text(strict_json, encoding="utf-8")
            effective_schema = Path("/home/agent/.codex/output-schema.json")

    inner_cmd = adapter.build_command(
        InvocationSpec(
            role=role,
            model_cfg=model_cfg,
            prompt=full_prompt,
            schema_path=effective_schema,
            schema_json=schema_json,
            tools=tuple(card.tools),
        )
    )
    commit_msg: str | None = None
    plan_persist_auth = False
    try:
        plan = build_runtime_plan(root, card, staged, inner_cmd, backend=backend)
        plan_persist_auth = plan.persist_auth
        if dry_run:
            return (
                {"runtime": plan.backend, "dry_run_command": " ".join(plan.argv)},
                [],
                UsageMetrics(),
            )
        if not runtime_available(plan.backend):
            msg = f"Configured runtime '{plan.backend}' is not installed locally."
            raise RuntimeError(msg)
        if plan.warning:
            typer.echo(plan.warning, err=True)
        review_ctx: AbstractContextManager[None] = (
            review_execution_lock()
            if role == "reviewer" and budgets_cfg.flight.max_concurrent_reviews == 1
            else nullcontext()
        )

        def salvage() -> tuple[list[str], list[str]]:
            # Only the implementer's work is worth keeping: its files are the ticket.
            if role != "implementer":
                return [], []
            return salvage_staged_changes(root, card, staged)

        try:
            with review_ctx:
                # An inherited open stdin pipe makes agent CLIs such as "codex exec" wait for
                # extra input forever, so a run hung until its timeout.
                proc = run_agent_process(
                    plan.argv,
                    cwd=str(plan.cwd) if plan.cwd is not None else None,
                    env=plan.env,
                    timeout=model_cfg.timeout_seconds,
                )
        except subprocess.TimeoutExpired as exc:
            msg = f"role '{role}' exceeded timeout ({model_cfg.timeout_seconds}s)."
            tail = _output_tail(exc.stdout, exc.stderr)
            raise AgentStoppedError(
                f"{msg}\nLast output before the timeout:\n{tail}" if tail else msg,
                *salvage(),
                timed_out=True,
            ) from None
        if proc.returncode != 0:
            combined = "\n".join(part for part in (proc.stderr, proc.stdout) if part).strip()
            auth_hit = detect_auth_expired(combined)
            quota_hit = detect_quota_or_rate_limit(combined)
            applied, rejected = salvage()
            if auth_hit is not None or quota_hit is not None:
                # The pause exceptions carry no file lists, so say it here.
                if applied:
                    typer.echo(
                        f"Salvaged {len(applied)} file(s) written before the stop.", err=True
                    )
                if rejected:
                    typer.echo(f"Not applied (path guard): {', '.join(rejected)}", err=True)
            if auth_hit is not None:
                raise AuthExpiredError(auth_hit)
            if quota_hit is not None:
                raise QuotaExceededError(quota_hit, model_cfg.adapter, str(model_cfg.spec))
            raise AgentStoppedError(
                extract_cli_error(combined) or f"exit code {proc.returncode}", applied, rejected
            )
        try:
            result, usage = adapter.parse_output_with_usage(
                role,
                proc.stdout,
                schema_path=host_schema_path,
            )
        except ValueError as exc:
            raise AgentStoppedError(str(exc), *salvage()) from exc
        try:
            changed = apply_verified_changes(root, card, staged, holdout_root=effective_holdout)
        except PermissionError as exc:
            raise AgentStoppedError(str(exc), *salvage(), usage=usage) from exc
        if role == "implementer" and changed:
            # Host toolchain, deterministic: formatting never goes through the LLM or review.
            try:
                changed = sorted(set(changed) | set(run_format_stage(root, role).changed))
            except (RuntimeError, ValueError, PermissionError) as exc:
                raise AgentStoppedError(str(exc), usage=usage) from exc
        if auto_wt is not None and changed:
            commit_msg = f"holdout: update acceptance tests via {role}"
        return result.model_dump(mode="json"), changed, usage
    finally:
        if not dry_run and plan_persist_auth:
            persist_adapter_auth(staged, model_cfg.adapter)
        make_writable_tree(staged.root)
        shutil.rmtree(staged.root, ignore_errors=True)
        if auto_wt is not None:
            cleanup_holdout_worktree(root, auto_wt, commit_message=commit_msg)


def _with_decisions(root: Path, issue: str, prompt: str) -> str:
    """Append the settled decisions of the ticket to a reviewer prompt."""
    block = decisions_block(root, issue)
    return f"{prompt}\n\n{block}" if block else prompt


def _file_followups(root: Path, issue: str, payload: dict[str, object], pr_ref: str = "") -> None:
    """Collect non-blocking findings of an approved review into one follow-up issue."""
    findings = nonblocking_findings(payload)
    if not findings:
        return
    try:
        ref = file_review_followups(root, issue, findings, pr_ref=pr_ref, head=head_sha(root) or "")
    except RuntimeError as exc:
        typer.echo(f"WARNING: review follow-ups not filed: {exc}", err=True)
        return
    typer.echo(f"Filed {len(findings)} non-blocking finding(s) in {ref}", err=True)
    record_decisions(root, issue, pr_ref, findings, "deferred", f"non-blocking, filed in {ref}")


def _record_role_run(
    root: Path,
    role: str,
    *,
    issue: str | None,
    label: str,
    status: str,
    elapsed: float,
    usage: UsageMetrics | None,
    decision: str = "",
    metrics_root: Path | None = None,
) -> None:
    """Record a standalone role run using its checkout's model configuration."""
    role_cfg = load_roles_config(root).roles.get(role)
    usage_available = usage is not None and usage.format_compact() != "-"
    step = StepMetric(
        role=role,
        adapter=role_cfg.adapter if role_cfg else "unknown",
        model=role_cfg.model if role_cfg else "unknown",
        effort=role_cfg.effort if role_cfg else "",
        status=status,
        elapsed_seconds=elapsed,
        input_tokens=(usage.input_tokens or 0) if usage else 0,
        output_tokens=(usage.output_tokens or 0) if usage else 0,
        cached_input_tokens=(usage.cached_input_tokens or 0) if usage else 0,
        cache_creation_tokens=(usage.cache_creation_tokens or 0) if usage else 0,
        cost_usd=(usage.cost_usd or 0.0) if usage else 0.0,
        cache_tracked=usage_available,
        usage_available=usage_available,
        ended_at=utc_stamp(),
    )
    record_ticket_metric(
        main_checkout(metrics_root or root),
        build_ticket_metric(
            issue_number=issue or f"run:{role}",
            issue_title=label,
            outcome=status,
            attempts=1,
            elapsed_seconds=elapsed,
            pr_url="",
            steps=[step],
            kind="run",
            model_profile=active_profile_name(factory_state_dir(root)),
            decision=decision,
        ),
    )


def _record_role_error(
    root: Path,
    role: str,
    *,
    label: str,
    started: float,
    exc: BaseException,
    issue: str | None = None,
    decision: str = "",
    metrics_root: Path | None = None,
) -> None:
    status = role_error_status(exc)
    if status is not None:
        _record_role_run(
            root,
            role,
            issue=issue,
            label=label,
            status=status,
            elapsed=time.monotonic() - started,
            usage=exc.usage if isinstance(exc, AgentStoppedError) else None,
            decision=decision,
            metrics_root=metrics_root,
        )


@app.command(help="Run one role with a prompt in its sandbox.")
def run(
    role: Annotated[str, typer.Argument(help="Role name from .agents/roles/")],
    prompt: Annotated[str | None, typer.Option("--prompt", help="Task prompt text")] = None,
    skill: Annotated[str | None, typer.Option("--skill", help="Optional active skill name")] = None,
    issue: Annotated[str | None, typer.Option("--issue")] = None,
    holdout_root: Annotated[Path | None, typer.Option("--holdout-root")] = None,
    dry_run: Annotated[bool, typer.Option("--dry-run")] = False,
    no_github: Annotated[
        bool, typer.Option("--no-github", help="Skip publishing the review and its follow-ups")
    ] = False,
    quiet: Annotated[
        bool, typer.Option("--quiet", "-q", help="Suppress live progress lines on stderr")
    ] = False,
    repo_root: Annotated[Path | None, typer.Option("--repo-root")] = None,
) -> None:
    root = _root(repo_root)
    ticket_review = role == "reviewer" and skill == "review-pr" and bool(issue)
    if prompt is None:
        if not ticket_review:
            raise typer.BadParameter(
                "Required unless reviewing a ticket PR.", param_hint="--prompt"
            )
        prompt = f"Review the changes for issue #{issue} against its acceptance criteria."

    if ticket_review and not no_github and not dry_run:
        branch = f"ticket/gh-{issue}"
        try:
            pr = open_review_pr(root, branch)
            if pr:
                with review_worktree(root, branch, pr["headRefOid"]) as work_root:
                    _run_in(
                        work_root,
                        role,
                        f"{prompt}\n\n{format_check_evidence(_static_fitness(work_root), None)}",
                        skill,
                        issue,
                        holdout_root,
                        dry_run,
                        no_github,
                        quiet,
                        review_pr=pr["url"],
                        review_branch=branch,
                        metrics_root=root,
                    )
                return
        except (OSError, ValueError, WorktreeError) as exc:
            typer.echo(f"ERROR: {exc}", err=True)
            raise typer.Exit(code=1) from None
        typer.echo(
            f"WARNING: no open PR found for {branch}; reviewing the current checkout.", err=True
        )

    _run_in(
        root,
        role,
        prompt,
        skill,
        issue,
        holdout_root,
        dry_run,
        no_github,
        quiet,
        publish_status=not no_github and not ticket_review,
    )


def _run_in(
    root: Path,
    role: str,
    prompt: str,
    skill: str | None,
    issue: str | None,
    holdout_root: Path | None,
    dry_run: bool,
    no_github: bool,
    quiet: bool,
    *,
    review_pr: str | None = None,
    review_branch: str | None = None,
    publish_status: bool = True,
    metrics_root: Path | None = None,
) -> dict[str, object] | None:
    """Run one role in `root`; the payload, or None for a dry run."""
    roles_cfg = load_roles_config(root)
    role_cfg = roles_cfg.roles.get(role)
    budgets = load_budgets_config(root)
    runtime_name = budgets.container.runtime
    if role in PHASE_AWARE_ROLES:
        prompt = f"{prompt}\n\n{reviewer_phase_prompt(phase_label(root))}"
    if role == "reviewer" and issue and not no_github and not dry_run:
        prompt = _with_decisions(root, issue, prompt)
    progress = ProgressReporter(enabled=(not quiet and not dry_run))
    model_tag = str(role_cfg.spec) if role_cfg else "unknown"
    skill_part = f" ({skill})" if skill else ""
    goal_text = f"Execute role '{role}'{skill_part} inside isolated {runtime_name} workspace."
    started = time.monotonic()
    phase_tag = f" [phase: {phase_label(root)}]{header_tag(factory_state_dir(root))}"
    with progress.step(f"{role}{skill_part} [{model_tag}]{phase_tag}", goal=goal_text) as step_ui:
        try:
            payload, changed, usage = _execute_role(
                root,
                role,
                prompt,
                skill=skill,
                issue=issue,
                holdout_root=holdout_root,
                dry_run=dry_run,
                review_pr=review_pr,
                review_branch=review_branch,
                no_github=not publish_status,
            )
        except AuthExpiredError as exc:
            if not dry_run:
                _record_role_error(
                    root,
                    role,
                    label=f"{role}/{skill}" if skill else role,
                    started=started,
                    exc=exc,
                    issue=issue,
                    metrics_root=metrics_root,
                )
            adapter_name = role_cfg.adapter if role_cfg else "agy"
            step_ui.fail(
                f"auth expired: {exc}",
                next_step=f"Re-run `leitwerk auth-{adapter_name}` and retry.",
            )
            typer.echo(f"PAUSED (auth expired; re-run leitwerk auth-<harness>): {exc}", err=True)
            raise typer.Exit(code=4) from None
        except QuotaExceededError as exc:
            if not dry_run:
                _record_role_error(
                    root,
                    role,
                    label=f"{role}/{skill}" if skill else role,
                    started=started,
                    exc=exc,
                    issue=issue,
                    metrics_root=metrics_root,
                )
            step_ui.fail(
                f"quota/rate-limit: {exc}",
                next_step="Wait for provider quota reset or switch role model in roles.toml.",
            )
            typer.echo(f"PAUSED (quota/rate-limit): {exc}", err=True)
            _echo_quota_action(exc.label)
            raise typer.Exit(code=3) from None
        except (ValueError, RuntimeError, OSError) as exc:
            if not dry_run:
                _record_role_error(
                    root,
                    role,
                    label=f"{role}/{skill}" if skill else role,
                    started=started,
                    exc=exc,
                    issue=issue,
                    metrics_root=metrics_root,
                )
            step_ui.fail(str(exc), next_step="Inspect the error above and fix before retrying.")
            typer.echo(f"ERROR: {exc}", err=True)
            raise typer.Exit(code=1) from None
        if dry_run:
            typer.echo(f"DRY-RUN: {payload['dry_run_command']}")
            return None
        run_status = str(payload.get("status", "ok"))
        summary_short = str(payload.get("summary", ""))[:140]
        changed_note = f"{len(changed)} file(s) updated" if changed else "read-only (0 files)"
        step_ui.ok(
            f"{run_status} - {changed_note}. {summary_short}".strip(),
            usage=usage.format_compact(),
            next_step="Check `leitwerk status` or `leitwerk dashboard --open` for project state.",
        )
    _record_role_run(
        root,
        role,
        issue=issue,
        label=f"{role}/{skill}" if skill else role,
        status=run_status,
        elapsed=time.monotonic() - started,
        usage=usage,
        metrics_root=metrics_root,
    )
    if role == "reviewer" and issue and run_status == "ok" and not no_github:
        _file_followups(root, issue, payload, review_pr or "")
    typer.echo(json.dumps({"result": payload, "applied_files": changed}, indent=2))
    return payload


def _resume_review(issue: str, *, no_auto_merge: bool, quiet: bool, repo_root: Path | None) -> bool:
    """Review the open PR of the issue again when only its agent review is missing or failed.

    True when the PR was handled here (the command ends), False when the normal ticket run is
    needed. No planner, no implementer: the code is done, a quota or auth pause cost only the
    review.
    """
    root = _root(repo_root)
    try:
        pr = find_review_only_pr(root, issue)
    except (RuntimeError, ValueError, OSError) as exc:
        typer.echo(f"WARNING: could not look for an open pull request of #{issue}: {exc}", err=True)
        return False
    if pr is None:
        return False
    try:
        gh_issue = fetch_issue(root, issue)
    except (RuntimeError, ValueError, OSError) as exc:
        typer.echo(f"ERROR: {exc}", err=True)
        raise typer.Exit(code=1) from None
    phase = _implementation_phase(root)
    ProgressReporter(enabled=not quiet).banner(
        f"Issue #{issue}: {gh_issue.title}",
        goal=f"PR #{pr.number} is complete and only its agent review is missing: review "
        f"{pr.head_sha[:12]} again. No planner and no implementer run.",
        runtime=load_budgets_config(root).container.runtime,
        phase=phase,
        model_profile=active_profile_name(factory_state_dir(root)),
    )
    verify_cfg = load_budgets_config(root).local_verify
    try:
        with review_worktree(root, pr.branch, pr.head_sha) as work_root:
            verify = (
                run_local_verify(
                    work_root,
                    max_fix_rounds=0,
                    timeout_minutes=verify_cfg.timeout_minutes,
                    request_fix=lambda *_args: None,
                    checkout=partial(
                        committed_worktree, root, pr.head_sha, prefix="leitwerk-verify-"
                    ),
                )
                if verify_cfg.enabled
                else None
            )
            prompt = (
                f"Review the changes of PR #{pr.number} for:\n\n"
                f"GitHub issue #{gh_issue.number}: {gh_issue.title}\n\n{gh_issue.body}\n\n"
                "Verify strictly against this ticket's REQ-IDs, acceptance criteria, specs, and "
                f"DoD.\n\n{format_check_evidence(_static_fitness(work_root), verify)}"
            )
            payload = _run_in(
                work_root,
                "reviewer",
                prompt,
                "review-pr",
                issue,
                None,
                False,
                False,
                quiet,
                review_pr=pr.url,
                review_branch=pr.branch,
                metrics_root=root,
            )
    except WorktreeError as exc:
        typer.echo(f"ERROR: {exc}", err=True)
        raise typer.Exit(code=1) from None
    if payload is None or payload.get("status") != "ok":
        typer.echo(
            f"STOPPED: the review of PR #{pr.number} did not approve. Its findings are on the PR.",
            err=True,
        )
        raise typer.Exit(code=1)
    set_issue_status(root, issue, "status:in-review")
    if "gate:halt" in gh_issue.labels:
        _run_gh(["issue", "edit", issue, "--remove-label", "gate:halt"], cwd=root)
    if no_auto_merge:
        typer.echo(
            f"OK: issue #{issue} approved on review only (awaiting human merge of {pr.url})."
        )
        return True
    auto_ok, auto_detail = enable_pr_auto_merge(root, pr.url)
    if not auto_ok:
        typer.echo(
            f"ERROR: issue #{issue} approved, but GitHub auto-merge failed: {auto_detail}",
            err=True,
        )
        raise typer.Exit(code=1)
    typer.echo(f"OK: issue #{issue} approved on review only (auto-merge enabled).")
    return True


@app.command()
def ticket(
    issue: Annotated[str, typer.Option("--issue", help="GitHub issue number (e.g. 12)")],
    dry_run: Annotated[bool, typer.Option("--dry-run")] = False,
    no_github: Annotated[
        bool, typer.Option("--no-github", help="Skip GitHub branch/PR/label updates")
    ] = False,
    no_auto_merge: Annotated[
        bool, typer.Option("--no-auto-merge", help="Leave approved PR open for human inspection")
    ] = False,
    quiet: Annotated[
        bool, typer.Option("--quiet", "-q", help="Suppress live progress lines on stderr")
    ] = False,
    repo_root: Annotated[Path | None, typer.Option("--repo-root")] = None,
) -> None:
    """Run one vertical slice (planner -> implementer -> PR -> reviewer) with 3-strikes HALT.

    Exit codes: 0 approved, 1 error, 2 HALT, 3 quota pause, 4 auth pause, 5 review round limit
    reached with blockers left (label gate:decision, PR stays open for the operator).
    """
    _implementation_phase(_root(repo_root))
    if not dry_run and not no_github:
        _check_owner(_root(repo_root), issue)
        _tidy_worktrees(_root(repo_root))
        if _resume_review(issue, no_auto_merge=no_auto_merge, quiet=quiet, repo_root=repo_root):
            return
    _run_ticket(
        issue,
        dry_run=dry_run,
        no_github=no_github,
        no_auto_merge=no_auto_merge,
        quiet=quiet,
        repo_root=repo_root,
    )


@dataclass
class _TicketProgress:
    """What the ticket loop has done so far, read by the stop handler to save the work."""

    step: str = "planner"
    reason: str = ""
    title: str = ""
    commit_sha: str | None = None
    verify_infrastructure_error: bool = False
    attempts: int = 0
    record_kpi: Callable[[str, int], None] | None = None
    steps: list[JournalStep] = field(default_factory=list)
    files: set[str] = field(default_factory=set)


def _run_ticket(
    issue: str,
    *,
    dry_run: bool,
    no_github: bool,
    no_auto_merge: bool,
    quiet: bool,
    repo_root: Path | None,
    fix_blockers: list[dict[str, object]] | None = None,
) -> None:
    """Ticket loop. With `fix_blockers` (from `leitwerk decide fix`): no planner, one review.

    Whenever the loop stops after the implementer changed files, those changes are committed
    and pushed on the ticket branch first, so a halt never costs the implementer's work.
    """
    if dry_run:
        _run_ticket_in(
            issue,
            dry_run=dry_run,
            no_github=no_github,
            no_auto_merge=no_auto_merge,
            quiet=quiet,
            repo_root=repo_root,
            fix_blockers=fix_blockers,
        )
        return
    try:
        with ticket_worktree(_root(repo_root), issue) as work_root:
            _run_ticket_in(
                issue,
                dry_run=dry_run,
                no_github=no_github,
                no_auto_merge=no_auto_merge,
                quiet=quiet,
                repo_root=work_root,
                fix_blockers=fix_blockers,
            )
    except WorktreeError as exc:
        typer.echo(f"ERROR: {exc}", err=True)
        raise typer.Exit(code=1) from None


def _run_ticket_in(
    issue: str,
    *,
    dry_run: bool,
    no_github: bool,
    no_auto_merge: bool,
    quiet: bool,
    repo_root: Path | None,
    fix_blockers: list[dict[str, object]] | None = None,
) -> None:
    prog = _TicketProgress()
    try:
        _ticket_steps(
            issue,
            prog,
            dry_run=dry_run,
            no_github=no_github,
            no_auto_merge=no_auto_merge,
            quiet=quiet,
            repo_root=repo_root,
            fix_blockers=fix_blockers,
        )
    except Exception as exc:
        # typer.Exit is a RuntimeError too; exit code 0 is a normal end.
        if getattr(exc, "exit_code", 1) != 0 and prog.record_kpi is not None:
            prog.record_kpi("error", prog.attempts)
        if (
            not dry_run
            and not prog.verify_infrastructure_error
            and getattr(exc, "exit_code", 1) != 0
        ):
            _preserve_ticket_work(
                _root(repo_root), issue, prog, no_github=no_github, fallback_reason=str(exc)
            )
        raise


def _preserve_ticket_work(
    root: Path, issue: str, prog: _TicketProgress, *, no_github: bool, fallback_reason: str
) -> None:
    """Commit (and with GitHub: push, draft PR) what a stopped ticket run left in the tree."""
    if prog.step == "planner" or not unsaved_work(root):
        return
    reason = prog.reason or (prog.steps[-1].detail if prog.steps else "") or fallback_reason
    reason_line = next((ln.strip() for ln in reason.splitlines() if ln.strip()), "unknown")[:160]
    note = f"stopped at {prog.step}, reason: {reason_line}"
    branch = f"ticket/gh-{issue}"
    try:
        if no_github:
            commit_ticket_branch(
                root,
                issue_number=issue,
                issue_title=prog.title or f"{FEATURE_SLICE_PREFIX} Issue #{issue}",
                wip_note=note,
            )
        else:
            journal_md = format_execution_journal(
                issue,
                branch,
                0,
                sorted(prog.files),
                prog.steps,
                reviewer_verdict="changes_requested",
                auto_merge_status="halted",
            )
            commit_and_open_ticket_pr(
                root,
                issue_number=issue,
                issue_title=prog.title or f"{FEATURE_SLICE_PREFIX} Issue #{issue}",
                journal_md=journal_md,
                wip_note=note,
            )
    except (subprocess.CalledProcessError, RuntimeError, OSError) as exc:
        detail = getattr(exc, "stderr", None) or str(exc)
        typer.echo(
            f"ERROR: could not save the work of issue #{issue} ({str(detail).strip()[:200]}). "
            f"It is still in {root}. Do not delete that directory.",
            err=True,
        )
        return
    typer.echo(f"Work saved on branch {branch} ({note}).", err=True)


class _TicketRoleOptions(TypedDict, total=False):
    skill: str
    issue: str
    dry_run: bool
    review_pr: str | None


def _ticket_steps(
    issue: str,
    prog: _TicketProgress,
    *,
    dry_run: bool,
    no_github: bool,
    no_auto_merge: bool,
    quiet: bool,
    repo_root: Path | None,
    fix_blockers: list[dict[str, object]] | None = None,
) -> None:
    root = _root(repo_root)
    gate = run_ticket_gate(root)
    if not gate.ok and not dry_run:
        for msg in gate.messages:
            typer.echo(f"ERROR: {msg}", err=True)
        raise typer.Exit(code=1)

    budgets_cfg = load_budgets_config(root)
    roles_cfg = load_roles_config(root)
    loop_budget = budgets_cfg.loop
    phase_cfg = budgets_cfg.phase
    phase = _implementation_phase(root)
    round_limit = (
        1
        if fix_blockers is not None
        else review_round_limit(phase_cfg, phase, loop_budget.max_iterations_per_ticket)
    )
    review_phase = phase
    review_round = 0
    previous_blockers: list[dict[str, object]] = list(fix_blockers or [])
    progress = ProgressReporter(enabled=(not quiet and not dry_run))
    tracker = StrikeTracker(max_strikes=loop_budget.max_strikes_same_finding)
    journal_steps = prog.steps
    ticket_start = time.monotonic()

    issue_title = f"{FEATURE_SLICE_PREFIX} Issue #{issue}"
    issue_context = f"GitHub issue #{issue}"
    branch = f"ticket/gh-{issue}"
    issue_labels: tuple[str, ...] = ()
    issue_body = ""
    pr_url = ""
    verify_note = ""
    changed: list[str] = []
    all_changed = prog.files

    def record_kpi(outcome: str, attempts_used: int, paused_role: str = "") -> None:
        if dry_run or not journal_steps or prog.record_kpi is None:
            return
        step_metrics = [
            StepMetric(
                role=s.role,
                adapter=s.adapter,
                model=s.model,
                effort=s.effort,
                sha=s.sha,
                url=s.url,
                status=s.status,
                elapsed_seconds=s.elapsed_seconds,
                input_tokens=s.input_tokens,
                output_tokens=s.output_tokens,
                cached_input_tokens=s.cached_input_tokens,
                cache_creation_tokens=s.cache_creation_tokens,
                cost_usd=s.cost_usd,
                ended_at=s.ended_at,
                usage_available=s.usage != "-",
            )
            for s in journal_steps
        ]
        metric = build_ticket_metric(
            issue_number=issue,
            issue_title=issue_title,
            outcome=outcome,
            attempts=attempts_used,
            elapsed_seconds=time.monotonic() - ticket_start,
            pr_url=pr_url,
            steps=step_metrics,
            model_profile=active_profile_name(factory_state_dir(root)),
            phase=phase,
            decision="fix" if fix_blockers is not None else "",
            paused_role=paused_role,
        )
        record_ticket_metric(root, metric)
        prog.record_kpi = None
        if not no_github:
            try:
                snap = collect_project_snapshot(root, include_github=True)
                sync_status_issue(root, format_status_markdown(snap))
            except RuntimeError as kpi_exc:
                typer.echo(f"WARNING: failed to sync project status issue: {kpi_exc}", err=True)

    prog.record_kpi = record_kpi

    def execute_step(
        root: Path,
        role: str,
        prompt: str,
        **kwargs: Unpack[_TicketRoleOptions],
    ) -> tuple[dict[str, object], list[str], UsageMetrics]:
        started = time.monotonic()
        try:
            return _execute_role(root, role, prompt, **kwargs)
        except Exception as exc:
            step = role_error_step(role, roles_cfg.roles[role], started, exc)
            if step is not None:
                journal_steps.append(step)
            raise

    def halt_on_step_error(role: str, attempt_num: int, exc: Exception) -> None:
        if isinstance(exc, AgentStoppedError):
            all_changed.update(exc.applied)
            notes = _salvage_notes(role, exc, branch)
        else:
            notes = ""
        raw_err = str(exc).strip()
        err_line = raw_err.splitlines()[0][:160] if raw_err else type(exc).__name__
        record_kpi("error", attempt_num)
        journal_md = format_execution_journal(
            issue,
            branch,
            attempt_num,
            sorted(all_changed) or changed,
            journal_steps,
            reviewer_verdict="changes_requested",
            auto_merge_status="halted",
        )
        if not no_github:
            mark_issue_halt(root, issue, role, err_line, journal_md=journal_md, notes=notes)
            if pr_url:
                update_pr_body(root, pr_url, f"Closes #{issue}\n\n{journal_md}")
                post_pr_comment(root, pr_url, f"Run halted on `{role}` error: {err_line}")
        typer.echo(f"HALT (error) in {role} for issue #{issue}: {err_line}", err=True)
        if notes:
            typer.echo(notes.replace("`", ""), err=True)
        raise typer.Exit(code=2)

    if not dry_run and not no_github:
        progress.info(f"Fetching GitHub issue #{issue} and marking status:in-progress...")
        gh_issue = fetch_issue(root, issue)
        issue_title = gh_issue.title
        issue_context = f"GitHub issue #{gh_issue.number}: {gh_issue.title}\n\n{gh_issue.body}"
        issue_labels, issue_body = gh_issue.labels, gh_issue.body
        if QUALITY_LABEL in issue_labels and phase != "maintain":
            # A `quality` ticket is reviewed at maintain depth, even in develop.
            review_phase = "maintain"
            if fix_blockers is None:
                round_limit = review_round_limit(
                    phase_cfg, review_phase, loop_budget.max_iterations_per_ticket
                )
        prog.title = issue_title
        set_issue_status(root, issue, "status:in-progress")

    progress.banner(
        f"Issue #{issue}: {issue_title}",
        goal=(
            "Fix only the blockers named by `leitwerk decide fix`, then pass one more review."
            if fix_blockers is not None
            else "Plan test-first slice, implement in implementation/, run fitness gate, "
            "open PR, and pass independent review."
        ),
        runtime=budgets_cfg.container.runtime,
        phase=phase,
        model_profile=active_profile_name(factory_state_dir(root)),
    )

    plan_cfg = roles_cfg.roles["planner"]
    impl_cfg = roles_cfg.roles["implementer"]
    rev_cfg = roles_cfg.roles["reviewer"]
    plan_payload: dict[str, object] = {}
    run_test_author = (
        fix_blockers is None
        and not dry_run
        and "component-test-author" in roles_cfg.roles
        and should_run(load_test_first(root), issue_labels, issue_body)
    )
    total_steps = 4 if run_test_author else 3
    impl_no = total_steps - 1
    if fix_blockers is None:
        t0 = time.monotonic()
        with progress.step(
            f"[1/{total_steps}] planner [{plan_cfg.spec}]",
            goal=f"Design a minimal file-exact test-first plan for issue #{issue}.",
        ) as plan_ui:
            try:
                plan_payload, _, plan_usage = execute_step(
                    root,
                    "planner",
                    "Research codebase and produce a minimal test-first plan for:\n\n"
                    f"{issue_context}\n\n{PLANNER_INPUT_NOTE}",
                    skill="plan-ticket",
                    issue=issue,
                    dry_run=dry_run,
                )
            except AuthExpiredError as exc:
                plan_ui.fail(
                    f"auth expired: {exc}",
                    next_step=f"Run `leitwerk auth-{plan_cfg.adapter}` and retry.",
                )
                typer.echo(
                    f"PAUSED (auth expired) in planner for issue #{issue}: {exc}",
                    err=True,
                )
                record_kpi("paused", 0, "planner")
                raise typer.Exit(code=4) from None
            except QuotaExceededError as exc:
                plan_ui.fail(
                    f"quota/rate-limit: {exc}",
                    next_step="Wait for quota reset or switch planner model in roles.toml.",
                )
                typer.echo(
                    f"PAUSED (quota/rate-limit) in planner for issue #{issue}: {exc}",
                    err=True,
                )
                _echo_quota_action(exc.label)
                record_kpi("paused", 0, "planner")
                raise typer.Exit(code=3) from None
            except (RuntimeError, ValueError, PermissionError) as exc:
                plan_ui.fail(
                    str(exc).splitlines()[0][:160],
                    next_step=(
                        f"Fix the planner error, remove gate:halt on issue #{issue}, and retry."
                    ),
                )
                halt_on_step_error("planner", 0, exc)
            if not dry_run:
                if plan_payload.get("status") == "halt":
                    plan_ui.fail(
                        str(plan_payload.get("summary", "planner halted"))[:160],
                        next_step=(
                            f"Resolve the clarification on issue #{issue} and remove gate:halt."
                        ),
                    )
                else:
                    plan_ui.ok(
                        str(plan_payload.get("summary", "Plan ready"))[:160],
                        usage=plan_usage.format_compact(),
                        next_step=(
                            f"Start [2/{total_steps}] "
                            f"{'component-test-author' if run_test_author else 'implementer'} "
                            "next."
                        ),
                    )
        if dry_run:
            impl_payload, _, _ = execute_step(
                root,
                "implementer",
                f"Implement issue #{issue} strictly from the approved plan "
                "(ticket-level test-first).",
                issue=issue,
                dry_run=True,
            )
            rev_payload, _, _ = execute_step(
                root,
                "reviewer",
                f"Run two-stage review-pr for issue #{issue}.",
                skill="review-pr",
                issue=issue,
                dry_run=True,
            )
            typer.echo(f"[1/3 planner]     {plan_payload['dry_run_command']}")
            typer.echo(f"[2/3 implementer] {impl_payload['dry_run_command']}")
            typer.echo(f"[3/3 reviewer]    {rev_payload['dry_run_command']}")
            return

        plan_cfg = roles_cfg.roles["planner"]
        journal_steps.append(
            JournalStep(
                role="planner",
                adapter=plan_cfg.adapter,
                model=plan_cfg.model,
                effort=plan_cfg.effort,
                status=str(plan_payload.get("status", "unknown")),
                elapsed_seconds=time.monotonic() - t0,
                detail=str(plan_payload.get("summary", ""))[:400],
                usage=plan_usage.format_compact(),
                input_tokens=plan_usage.input_tokens or 0,
                output_tokens=plan_usage.output_tokens or 0,
                cached_input_tokens=plan_usage.cached_input_tokens or 0,
                cache_creation_tokens=plan_usage.cache_creation_tokens or 0,
                cost_usd=plan_usage.cost_usd or 0.0,
            )
        )
        if plan_payload.get("status") == "halt":
            reason = str(plan_payload.get("summary", "planner halted"))
            if not no_github:
                journal_md = format_execution_journal(
                    issue,
                    branch,
                    0,
                    changed,
                    journal_steps,
                    auto_merge_status="halted",
                )
                mark_issue_halt(root, issue, "planner", reason, journal_md=journal_md)
            record_kpi("halt", 0)
            typer.echo(f"HALT in planner: {reason}", err=True)
            raise typer.Exit(code=2)

    test_first_note = ""
    if run_test_author:
        ta_cfg = roles_cfg.roles["component-test-author"]
        req_ids = requirement_ids(issue_body)
        t_ta = time.monotonic()
        prog.step = "component-test-author"
        with progress.step(
            f"[2/{total_steps}] component-test-author [{ta_cfg.spec}]",
            goal=f"Write blind component tests for issue #{issue} before any code exists.",
        ) as ta_ui:
            try:
                ta_payload, ta_changed, ta_usage = execute_step(
                    root,
                    "component-test-author",
                    "Write black-box component tests from specs/ and the acceptance criteria "
                    "below. Tag every test with its exact requirement ID.\n\n"
                    f"{issue_context}\n\nRequirement IDs: {', '.join(req_ids) or 'none named'}"
                    f"{_recorded_cases_text(root, req_ids)}",
                    skill="write-component-tests",
                    issue=issue,
                )
            except AuthExpiredError as exc:
                ta_ui.fail(
                    f"auth expired: {exc}",
                    next_step=f"Run `leitwerk auth-{ta_cfg.adapter}` and retry.",
                )
                typer.echo(
                    f"PAUSED (auth expired) in component-test-author for issue #{issue}: {exc}",
                    err=True,
                )
                record_kpi("paused", 0, "component-test-author")
                raise typer.Exit(code=4) from None
            except QuotaExceededError as exc:
                ta_ui.fail(
                    f"quota/rate-limit: {exc}",
                    next_step="Wait for quota reset or switch the model in roles.toml.",
                )
                typer.echo(
                    f"PAUSED (quota/rate-limit) in component-test-author for issue #{issue}: {exc}",
                    err=True,
                )
                _echo_quota_action(exc.label)
                record_kpi("paused", 0, "component-test-author")
                raise typer.Exit(code=3) from None
            except (RuntimeError, ValueError, PermissionError) as exc:
                ta_ui.fail(
                    str(exc).splitlines()[0][:160],
                    next_step=f"Inspect error, remove gate:halt on issue #{issue}, and retry.",
                )
                halt_on_step_error("component-test-author", 0, exc)
            if ta_payload.get("status") == "halt":
                ta_ui.fail(
                    str(ta_payload.get("summary", "component-test-author halted"))[:160],
                    next_step=f"Inspect issue #{issue} (gate:halt) and clarify before retrying.",
                )
            else:
                ta_ui.ok(
                    f"{len(ta_changed)} test file(s). {str(ta_payload.get('summary', ''))[:140]}",
                    usage=ta_usage.format_compact(),
                    next_step=f"Start [3/{total_steps}] implementer [{impl_cfg.spec}].",
                )
        all_changed.update(ta_changed)
        journal_steps.append(
            JournalStep(
                role="component-test-author",
                adapter=ta_cfg.adapter,
                model=ta_cfg.model,
                effort=ta_cfg.effort,
                status=str(ta_payload.get("status", "unknown")),
                elapsed_seconds=time.monotonic() - t_ta,
                detail=str(ta_payload.get("summary", ""))[:360],
                usage=ta_usage.format_compact(),
                input_tokens=ta_usage.input_tokens or 0,
                output_tokens=ta_usage.output_tokens or 0,
                cached_input_tokens=ta_usage.cached_input_tokens or 0,
                cache_creation_tokens=ta_usage.cache_creation_tokens or 0,
                cost_usd=ta_usage.cost_usd or 0.0,
            )
        )
        if ta_payload.get("status") != "halt" and ta_changed:
            commit_ticket_branch(
                root,
                issue_number=issue,
                issue_title=issue_title,
                changed_files=ta_changed,
                area="tests",
            )
            try:
                test_first_note = red_check_warning(root)
            except (RuntimeError, OSError, ValueError) as exc:
                test_first_note = f"WARNING: red check could not run: {exc}"
            if test_first_note:
                typer.echo(test_first_note, err=True)
                entry = journal_steps[-1]
                journal_steps[-1] = replace(
                    entry, detail=f"{entry.detail} {test_first_note}".strip()
                )
        if ta_payload.get("status") == "halt":
            reason = str(ta_payload.get("summary", "component-test-author halted"))
            prog.reason = reason
            if not no_github:
                journal_md = format_execution_journal(
                    issue, branch, 0, sorted(all_changed), journal_steps, auto_merge_status="halted"
                )
                mark_issue_halt(root, issue, "component-test-author", reason, journal_md=journal_md)
            record_kpi("halt", 0)
            typer.echo(f"HALT in component-test-author: {reason}", err=True)
            raise typer.Exit(code=2)

    feedback = json.dumps(fix_blockers) if fix_blockers is not None else ""

    for attempt in range(1, loop_budget.max_iterations_per_ticket + 1):
        prog.attempts = attempt - 1
        elapsed_total = time.monotonic() - ticket_start
        if elapsed_total > loop_budget.max_runtime_seconds_per_run:
            reason = (
                f"exceeded max runtime budget "
                f"({elapsed_total:.0f}s > {loop_budget.max_runtime_seconds_per_run}s)"
            )
            prog.step, prog.reason = "coordinator", reason
            if not no_github:
                journal_md = format_execution_journal(
                    issue, branch, attempt, changed, journal_steps
                )
                mark_issue_halt(root, issue, "coordinator", reason, journal_md=journal_md)
            record_kpi("halt", prog.attempts)
            typer.echo(f"HALT: issue #{issue} {reason}.", err=True)
            raise typer.Exit(code=2)

        prog.attempts = attempt
        t_impl = time.monotonic()
        prog.step = "implementer"
        impl_prompt = (
            f"Implement {issue_context}"
            + (
                ""
                if fix_blockers is not None
                else f"\n\nApproved plan:\n{json.dumps(plan_payload)}"
            )
            + (f"\n\nFix these reviewer findings:\n{feedback}" if feedback else "")
            + (
                "\n\nBlind component tests for this ticket are already committed under "
                "tests/component. They are read-only: make them pass, never edit them."
                if run_test_author
                else ""
            )
            + f"\n\n{implementer_phase_prompt(phase)}"
        )
        max_it = loop_budget.max_iterations_per_ticket
        impl_goal = (
            f"Fix findings from previous attempt (attempt {attempt}/{max_it})."
            if feedback
            else (
                f"Write tests and implement issue #{issue} in implementation/ "
                f"(attempt {attempt}/{max_it})."
            )
        )
        with progress.step(
            f"[{impl_no}/{total_steps}] implementer [{impl_cfg.spec}] (attempt {attempt})",
            goal=impl_goal,
        ) as impl_ui:
            try:
                impl_payload, changed, impl_usage = execute_step(
                    root, "implementer", impl_prompt, issue=issue
                )
                if run_test_author:
                    try:
                        guard_component_tests(changed)
                    except PermissionError as exc:
                        stopped = AgentStoppedError(str(exc), usage=impl_usage)
                        step = role_error_step("implementer", impl_cfg, t_impl, stopped)
                        if step is not None:
                            journal_steps.append(step)
                        raise
            except AuthExpiredError as exc:
                impl_ui.fail(
                    f"auth expired: {exc}",
                    next_step=f"Run `leitwerk auth-{impl_cfg.adapter}` and retry.",
                )
                typer.echo(
                    f"PAUSED (auth expired) in implementer for issue #{issue}: {exc}",
                    err=True,
                )
                prog.reason = f"auth expired: {exc}"
                record_kpi("paused", attempt, "implementer")
                raise typer.Exit(code=4) from None
            except QuotaExceededError as exc:
                impl_ui.fail(
                    f"quota/rate-limit: {exc}",
                    next_step="Wait for quota reset or adjust implementer model in roles.toml.",
                )
                typer.echo(
                    f"PAUSED (quota/rate-limit) in implementer for issue #{issue}: {exc}",
                    err=True,
                )
                prog.reason = f"quota/rate-limit: {exc}"
                _echo_quota_action(exc.label)
                record_kpi("paused", attempt, "implementer")
                raise typer.Exit(code=3) from None
            except (RuntimeError, ValueError, PermissionError) as exc:
                impl_ui.fail(
                    str(exc).splitlines()[0][:160],
                    next_step=f"Inspect error, remove gate:halt on issue #{issue}, and retry.",
                )
                halt_on_step_error("implementer", attempt, exc)
            if impl_payload.get("status") == "halt":
                impl_ui.fail(
                    str(impl_payload.get("summary", "implementer halted"))[:160],
                    next_step=f"Inspect issue #{issue} (gate:halt) and clarify before retrying.",
                )
            else:
                impl_ui.ok(
                    f"{len(changed)} file(s) changed. {str(impl_payload.get('summary', ''))[:140]}",
                    usage=impl_usage.format_compact(),
                    next_step="Run `leitwerk fitness` & secret scan, then push PR for review.",
                )
        all_changed.update(changed)
        tracked_files = sorted(all_changed)
        journal_steps.append(
            JournalStep(
                role="implementer",
                adapter=impl_cfg.adapter,
                model=impl_cfg.model,
                effort=impl_cfg.effort,
                status=str(impl_payload.get("status", "unknown")),
                elapsed_seconds=time.monotonic() - t_impl,
                detail=f"Attempt {attempt}: {str(impl_payload.get('summary', ''))[:360]}",
                usage=impl_usage.format_compact(),
                input_tokens=impl_usage.input_tokens or 0,
                output_tokens=impl_usage.output_tokens or 0,
                cached_input_tokens=impl_usage.cached_input_tokens or 0,
                cache_creation_tokens=impl_usage.cache_creation_tokens or 0,
                cost_usd=impl_usage.cost_usd or 0.0,
            )
        )
        if impl_payload.get("status") == "halt":
            reason = str(impl_payload.get("summary", "implementer halted"))
            prog.reason = reason
            if not no_github:
                journal_md = format_execution_journal(
                    issue,
                    branch,
                    attempt,
                    tracked_files,
                    journal_steps,
                    auto_merge_status="halted",
                )
                mark_issue_halt(root, issue, "implementer", reason, journal_md=journal_md)
            record_kpi("halt", attempt)
            typer.echo(f"HALT in implementer: {reason}", err=True)
            raise typer.Exit(code=2)

        verify_cfg = budgets_cfg.local_verify
        verify_result: LocalVerifyResult | None = None
        if verify_cfg.enabled or not no_github:
            prog.step = "commit"
            # The pass bookkeeping merges with the code: the phase cannot change while a ticket
            # runs, so the phase of this checkout is the phase the ticket is reviewed in.
            record_ticket_phase(
                root,
                requirement_ids(issue_body),
                phase,
                quality_ticket=QUALITY_LABEL in issue_labels,
            )
            commit_ticket_branch(
                root,
                issue_number=issue,
                issue_title=issue_title,
                extra_paths=(record_rel(root),),
            )
            prog.commit_sha = head_sha(root)
            _stamp_step_sha(journal_steps, "implementer", prog.commit_sha or "")
        if verify_cfg.enabled:
            prog.step = "verify"
            progress.info("Running the CI container checks locally before pushing...")

            def request_fix(
                excerpt: str, stage: str, round_no: int, attempt: int = attempt
            ) -> None:
                t_fix = time.monotonic()
                fix_prompt = (
                    f"Implement {issue_context}\n\nThe local container checks (same as CI) "
                    f"failed at stage '{stage}'. Fix only these errors, nothing else:\n"
                    f"{excerpt}\n\n{implementer_phase_prompt(phase)}"
                )
                try:
                    fix_payload, fix_changed, fix_usage = execute_step(
                        root, "implementer", fix_prompt, issue=issue
                    )
                except AuthExpiredError as exc:
                    typer.echo(f"PAUSED (auth expired) in implementer: {exc}", err=True)
                    prog.reason = f"auth expired: {exc}"
                    record_kpi("paused", attempt, "implementer")
                    raise typer.Exit(code=4) from None
                except QuotaExceededError as exc:
                    typer.echo(f"PAUSED (quota/rate-limit) in implementer: {exc}", err=True)
                    prog.reason = f"quota/rate-limit: {exc}"
                    _echo_quota_action(exc.label)
                    record_kpi("paused", attempt, "implementer")
                    raise typer.Exit(code=3) from None
                except (RuntimeError, ValueError, PermissionError) as exc:
                    halt_on_step_error("implementer", attempt, exc)
                all_changed.update(fix_changed)
                journal_steps.append(
                    JournalStep(
                        role="implementer",
                        adapter=impl_cfg.adapter,
                        model=impl_cfg.model,
                        effort=impl_cfg.effort,
                        status=str(fix_payload.get("status", "unknown")),
                        elapsed_seconds=time.monotonic() - t_fix,
                        detail=(
                            f"Local verify fix round {round_no} (stage {stage}): "
                            f"{str(fix_payload.get('summary', ''))[:300]}"
                        ),
                        usage=fix_usage.format_compact(),
                        input_tokens=fix_usage.input_tokens or 0,
                        output_tokens=fix_usage.output_tokens or 0,
                        cached_input_tokens=fix_usage.cached_input_tokens or 0,
                        cache_creation_tokens=fix_usage.cache_creation_tokens or 0,
                        cost_usd=fix_usage.cost_usd or 0.0,
                    )
                )
                if fix_payload.get("status") == "halt":
                    halt_reason = str(fix_payload.get("summary", "implementer halted"))
                    prog.reason = halt_reason
                    if not no_github:
                        halt_md = format_execution_journal(
                            issue,
                            branch,
                            attempt,
                            sorted(all_changed),
                            journal_steps,
                            auto_merge_status="halted",
                            local_verify=f"fix round {round_no} halted at stage {stage}",
                        )
                        mark_issue_halt(root, issue, "implementer", halt_reason, journal_md=halt_md)
                    record_kpi("halt", attempt)
                    typer.echo(f"HALT in implementer: {halt_reason}", err=True)
                    raise typer.Exit(code=2)
                commit_ticket_branch(root, issue_number=issue, issue_title=issue_title)
                prog.commit_sha = head_sha(root)

            verify = run_local_verify(
                root,
                max_fix_rounds=verify_cfg.max_fix_rounds,
                timeout_minutes=verify_cfg.timeout_minutes,
                request_fix=request_fix,
                checkout=lambda: committed_worktree(
                    root, prog.commit_sha or "HEAD", prefix="leitwerk-verify-"
                ),
            )
            verify_note = verify.detail
            verify_result = verify
            tracked_files = sorted(all_changed)
            if verify.status in {"failed", "error"}:
                prog.verify_infrastructure_error = verify.status == "error"
                reason = verify.detail
                if verify.stage:
                    reason = f"stage '{verify.stage}' ({reason}):\n{verify.excerpt}"
                prog.reason = reason
                if not no_github:
                    journal_md = format_execution_journal(
                        issue,
                        branch,
                        attempt,
                        tracked_files,
                        journal_steps,
                        auto_merge_status="halted",
                        local_verify=verify.detail,
                    )
                    mark_issue_halt(root, issue, "verify", reason, journal_md=journal_md)
                record_kpi("halt", attempt)
                typer.echo(f"HALT in local verify: {reason}", err=True)
                raise typer.Exit(code=2)

        prog.step = "fitness"
        # Deterministic architectural fitness & secret gate before pushing PR or calling reviewer.
        progress.info("Running deterministic `leitwerk fitness` and secret scan...")
        fit_report = run_fitness_checks(root)
        if not fit_report.ok:
            fit_feedback = fit_report.format_feedback()
            strikes, should_halt = tracker.record(issue, f"fitness:{fit_feedback}")
            if should_halt or attempt >= loop_budget.max_iterations_per_ticket:
                reason = f"fitness/security gate failed ({strikes} strikes):\n{fit_feedback}"
                prog.reason = reason
                if not no_github:
                    journal_md = format_execution_journal(
                        issue,
                        branch,
                        attempt,
                        tracked_files,
                        journal_steps,
                        auto_merge_status="halted",
                        local_verify=verify_note,
                    )
                    mark_issue_halt(root, issue, "fitness", reason, journal_md=journal_md)
                record_kpi("halt", attempt)
                progress.finish(
                    "HALT",
                    summary=f"Fitness/security gate failed ({strikes} strikes).",
                    next_step=f"Review violations on issue #{issue}, fix, then re-run.",
                )
                typer.echo(f"HALT in fitness gate: {reason}", err=True)
                raise typer.Exit(code=2)
            progress.info(
                "Fitness gate flagged violations; looping back to implementer (0 review tokens)."
            )
            feedback = "Fix these deterministic fitness/security violations:\n" + fit_feedback
            continue

        if not no_github:
            progress.info(f"Fitness gate passed. Pushing branch {branch} and updating PR...")
            set_issue_status(root, issue, "status:in-review")
            journal_md = format_execution_journal(
                issue,
                branch,
                attempt,
                tracked_files,
                journal_steps,
                reviewer_verdict="pending",
                auto_merge_status="skipped (--no-auto-merge)" if no_auto_merge else "pending",
                local_verify=verify_note,
            )
            pr_url = commit_and_open_ticket_pr(
                root,
                issue_number=issue,
                issue_title=issue_title,
                journal_md=journal_md,
                commit_sha=prog.commit_sha or branch,
            )

        t_rev = time.monotonic()
        prog.step = "reviewer"
        files_hint = ", ".join(tracked_files) or "existing implementation files"
        review_round += 1
        at_round_limit = (
            review_round >= round_limit or attempt >= loop_budget.max_iterations_per_ticket
        )
        phase_prompt = reviewer_phase_prompt(
            review_phase,
            round_no=review_round,
            round_limit=round_limit,
            previous_blockers=previous_blockers,
        )
        rev_prompt = (
            f"Review changes ({files_hint}) for:\n\n{issue_context}\n\n"
            "Verify strictly against this ticket's REQ-IDs, acceptance criteria, specs, and DoD."
            f"\n\n{format_check_evidence(fit_report, verify_result)}\n\n{phase_prompt}"
        )
        if not no_github:
            rev_prompt = _with_decisions(root, issue, rev_prompt)
        with progress.step(
            f"[{total_steps}/{total_steps}] reviewer [{rev_cfg.spec}] (attempt {attempt})",
            goal=f"Independently audit PR against specs and code quality for issue #{issue}.",
        ) as rev_ui:
            try:
                rev_payload, _, rev_usage = execute_step(
                    root,
                    "reviewer",
                    rev_prompt,
                    skill="review-pr",
                    issue=issue,
                    review_pr=None if no_github else pr_url,
                )
            except AuthExpiredError as exc:
                rev_ui.fail(
                    f"auth expired: {exc}",
                    next_step=f"Run `leitwerk auth-{rev_cfg.adapter}` and retry.",
                )
                typer.echo(
                    f"PAUSED (auth expired) in reviewer for issue #{issue}: {exc}",
                    err=True,
                )
                prog.reason = f"auth expired: {exc}"
                record_kpi("paused", attempt, "reviewer")
                raise typer.Exit(code=4) from None
            except QuotaExceededError as exc:
                rev_ui.fail(
                    f"quota/rate-limit: {exc}",
                    next_step="Wait for quota reset or switch reviewer model in roles.toml.",
                )
                typer.echo(
                    f"PAUSED (quota/rate-limit) in reviewer for issue #{issue}: {exc}",
                    err=True,
                )
                prog.reason = f"quota/rate-limit: {exc}"
                _echo_quota_action(exc.label)
                record_kpi("paused", attempt, "reviewer")
                raise typer.Exit(code=3) from None
            except (RuntimeError, ValueError, PermissionError) as exc:
                rev_ui.fail(
                    str(exc).splitlines()[0][:160],
                    next_step=f"Fix reviewer error, remove gate:halt on issue #{issue}, and retry.",
                )
                halt_on_step_error("reviewer", attempt, exc)
            rev_verdict = str(rev_payload.get("status", "unknown"))
            if rev_verdict == "ok":
                rev_ui.ok(
                    f"Approved! {str(rev_payload.get('summary', ''))[:140]}",
                    usage=rev_usage.format_compact(),
                    next_step=(
                        f"Inspect and merge {pr_url or branch}, then run `leitwerk status`."
                        if no_auto_merge
                        else f"Enable auto-merge on {pr_url or branch}."
                    ),
                )
            else:
                raw_f = rev_payload.get("findings")
                n_find = len(raw_f) if isinstance(raw_f, list) else 0
                rev_sum = str(rev_payload.get("summary", ""))[:120]
                rev_ui.warn(
                    f"{rev_verdict} ({n_find} finding(s)): {rev_sum}",
                    usage=rev_usage.format_compact(),
                    next_step=(
                        "Review round limit reached; parking the PR for an operator decision."
                        if at_round_limit
                        else f"Looping findings back to implementer (attempt {attempt + 1})."
                    ),
                )
        journal_steps.append(
            JournalStep(
                role="reviewer",
                adapter=rev_cfg.adapter,
                model=rev_cfg.model,
                effort=rev_cfg.effort,
                status=str(rev_payload.get("status", "unknown")),
                elapsed_seconds=time.monotonic() - t_rev,
                detail=f"Attempt {attempt}: {str(rev_payload.get('summary', ''))[:360]}",
                usage=rev_usage.format_compact(),
                input_tokens=rev_usage.input_tokens or 0,
                output_tokens=rev_usage.output_tokens or 0,
                cached_input_tokens=rev_usage.cached_input_tokens or 0,
                cache_creation_tokens=rev_usage.cache_creation_tokens or 0,
                cost_usd=rev_usage.cost_usd or 0.0,
                url=str(rev_payload.get("review_url", "")),
            )
        )
        if rev_payload.get("status") == "ok":
            if not no_github:
                _file_followups(root, str(issue), rev_payload, pr_url or "")
            if not no_github and pr_url:
                if no_auto_merge:
                    final_journal = format_execution_journal(
                        issue,
                        branch,
                        attempt,
                        tracked_files,
                        journal_steps,
                        reviewer_verdict="approved",
                        auto_merge_status="skipped (--no-auto-merge)",
                        local_verify=verify_note,
                    )
                    update_pr_body(root, pr_url, f"Closes #{issue}\n\n{final_journal}")
                else:
                    auto_ok, auto_detail = enable_pr_auto_merge(root, pr_url)
                    final_journal = format_execution_journal(
                        issue,
                        branch,
                        attempt,
                        tracked_files,
                        journal_steps,
                        reviewer_verdict="approved",
                        auto_merge_status="enabled" if auto_ok else f"failed ({auto_detail})",
                        local_verify=verify_note,
                    )
                    update_pr_body(root, pr_url, f"Closes #{issue}\n\n{final_journal}")
                    if not auto_ok:
                        record_kpi("approved", attempt)
                        typer.echo(
                            f"ERROR: issue #{issue} approved by reviewer on attempt {attempt}, "
                            f"but GitHub auto-merge failed: {auto_detail}",
                            err=True,
                        )
                        raise typer.Exit(code=1)
            record_kpi("approved", attempt)
            next_hint = (
                f"Inspect and merge {pr_url or branch}, then run `leitwerk status`."
                if no_auto_merge
                else "Monitor PR checks on GitHub or run `leitwerk status`."
            )
            progress.finish(
                "APPROVED",
                summary=f"Issue #{issue} passed independent review on attempt {attempt}.",
                next_step=next_hint,
            )
            suffix = (
                " (awaiting human merge)."
                if no_auto_merge
                else (" (auto-merge enabled)." if (not no_github and pr_url) else ".")
            )
            typer.echo(f"OK: issue #{issue} approved by reviewer on attempt {attempt}{suffix}")
            return

        summary = str(rev_payload.get("summary", "review failed"))
        raw_findings = rev_payload.get("findings")
        findings_list: list[dict[str, object]] = (
            [item for item in raw_findings if isinstance(item, dict)]
            if isinstance(raw_findings, list)
            else []
        )
        previous_blockers = blocker_findings(findings_list) or findings_list
        if at_round_limit:
            remaining = [format_blocker(f) for f in previous_blockers]
            if not no_github:
                mark_gate_decision(
                    root,
                    str(issue),
                    pr_url,
                    previous_blockers,
                    round_limit=round_limit,
                    phase=phase,
                )
            record_kpi("decision", attempt)
            progress.finish(
                "DECISION",
                summary=f"Issue #{issue} still has {len(remaining)} blocker(s) after "
                f"{review_round} review round(s).",
                next_step=GATE_DECISION_NEXT_STEP,
            )
            for line in remaining:
                typer.echo(f"  blocker: {line}", err=True)
            typer.echo(
                f"GATE DECISION: issue #{issue} reached the review round limit "
                f"({round_limit}, phase {phase}) with blockers left. "
                f"{GATE_DECISION_NEXT_STEP}",
                err=True,
            )
            raise typer.Exit(code=GATE_DECISION_EXIT_CODE)
        strikes, should_halt = tracker.record_findings(f"GH-{issue}", findings_list, summary)
        if should_halt:
            reason = f"{strikes} identical reviewer findings: {summary}"
            prog.reason = reason
            if not no_github:
                halt_journal = format_execution_journal(
                    issue,
                    branch,
                    attempt,
                    sorted(all_changed),
                    journal_steps,
                    reviewer_verdict="changes_requested",
                    auto_merge_status="halted",
                    local_verify=verify_note,
                )
                mark_issue_halt(root, issue, "reviewer", reason, journal_md=halt_journal)
                if pr_url:
                    update_pr_body(root, pr_url, f"Closes #{issue}\n\n{halt_journal}")
            record_kpi("halt", attempt)
            typer.echo(f"HALT: issue #{issue} hit {reason}", err=True)
            raise typer.Exit(code=2)
        feedback = json.dumps(findings_list)

    reason = f"exceeded max iterations ({loop_budget.max_iterations_per_ticket})"
    prog.step, prog.reason = "coordinator", reason
    if not no_github:
        halt_journal = format_execution_journal(
            issue,
            branch,
            loop_budget.max_iterations_per_ticket,
            sorted(all_changed),
            journal_steps,
            reviewer_verdict="changes_requested",
            auto_merge_status="halted",
            local_verify=verify_note,
        )
        mark_issue_halt(root, issue, "coordinator", reason, journal_md=halt_journal)
        if pr_url:
            update_pr_body(root, pr_url, f"Closes #{issue}\n\n{halt_journal}")
    record_kpi("halt", loop_budget.max_iterations_per_ticket)
    typer.echo(f"HALT: issue #{issue} {reason}.", err=True)
    raise typer.Exit(code=2)


@app.command()
def decide(
    action: Annotated[
        str, typer.Argument(help="defer (merge with follow-up issue) or fix (one targeted fix)")
    ],
    issue: Annotated[
        str, typer.Option("--issue", help="GitHub issue number parked by gate:decision")
    ],
    no_auto_merge: Annotated[
        bool, typer.Option("--no-auto-merge", help="Leave an approved PR open after a targeted fix")
    ] = False,
    quiet: Annotated[
        bool, typer.Option("--quiet", "-q", help="Suppress live progress lines on stderr")
    ] = False,
    repo_root: Annotated[Path | None, typer.Option("--repo-root")] = None,
) -> None:
    """Resolve a ticket parked with gate:decision.

    Defer the blockers or run one targeted fix. With an empty blocker list, either action
    runs a confirmation review and leaves merging to the operator.

    Exit codes: 0 done, 1 error or the reviewer still requests changes, 5 gate:decision set
    again, 3 quota pause, 4 auth pause.
    """
    root = _root(repo_root)
    if action not in {"defer", "fix"}:
        typer.echo("ERROR: action must be `defer` or `fix`.", err=True)
        raise typer.Exit(code=1)
    phase = _implementation_phase(root)
    ProgressReporter(enabled=not quiet).banner(
        f"Decide #{issue}: {action}",
        goal="Resolve the review round limit with the blockers named by the last gate:decision.",
        phase=phase,
        model_profile=active_profile_name(factory_state_dir(root)),
    )
    _check_owner(root, issue)
    try:
        pr_url, blockers = load_decision(root, issue)
    except RuntimeError as exc:
        typer.echo(f"ERROR: {exc}", err=True)
        raise typer.Exit(code=1) from None
    if blockers and action == "defer" and phase == "maintain":
        typer.echo(
            "ERROR: `defer` is refused in phase `maintain`. Run `leitwerk decide --issue "
            f"{issue} fix`.",
            err=True,
        )
        raise typer.Exit(code=1)
    try:
        with ticket_worktree(root, issue, require_branch=True) as work_root:
            _decide_in(work_root, action, issue, pr_url, blockers, phase, no_auto_merge, quiet)
    except WorktreeError as exc:
        typer.echo(f"ERROR: {exc}", err=True)
        raise typer.Exit(code=1) from None


def _decide_in(
    root: Path,
    action: str,
    issue: str,
    pr_url: str,
    blockers: list[dict[str, object]],
    phase: str,
    no_auto_merge: bool,
    quiet: bool,
) -> None:
    listed = "\n".join(f"- {format_blocker(b)}" for b in blockers)

    if blockers and action == "fix":
        try:
            release(
                root,
                issue,
                pr_url,
                f"Operator decision for #{issue}: one targeted fix of these blockers, then one "
                f"more review.\n\n{listed}",
            )
        except RuntimeError as exc:
            typer.echo(f"ERROR: {exc}", err=True)
            raise typer.Exit(code=1) from None
        _run_ticket_in(
            issue,
            dry_run=False,
            no_github=False,
            no_auto_merge=no_auto_merge,
            quiet=quiet,
            repo_root=root,
            fix_blockers=blockers,
        )
        return

    findings = as_findings(blockers)
    ref = ""
    note = "proceed to confirmation review with no remaining blockers."
    try:
        if findings:
            ref = file_review_followups(
                root,
                issue,
                findings,
                pr_ref=pr_url,
                head=head_sha(root) or "",
                deferred_by_operator=True,
            )
            note = f"merge with follow-up. These blockers are deferred to {ref}:\n\n{listed}"
        release(root, issue, pr_url, f"Operator decision for #{issue}: {note}")
    except RuntimeError as exc:
        typer.echo(f"ERROR: {exc}", err=True)
        raise typer.Exit(code=1) from None
    decision = "The review reached the round limit with no remaining blockers."
    if findings:
        record_decisions(
            root, issue, pr_url, findings, "deferred", f"operator deferred, filed in {ref}"
        )
        ids = ", ".join(str(b.get("id", "?")) for b in blockers)
        decision = (
            f"At the review round limit the operator deferred these findings to {ref}: {ids}. "
            "Do not report them again."
        )
    prompt = (
        f"Confirmation review for issue #{issue}. {decision} Check only the acceptance criteria "
        "of the ticket and crash or hang on realistic input.\n\n"
        f"{reviewer_phase_prompt(phase)}"
    )
    prompt = _with_decisions(root, issue, prompt)
    retry = (
        "Retry the confirmation review with "
        f"`leitwerk run reviewer --skill review-pr --issue {issue}`."
    )
    started = time.monotonic()
    try:
        payload, _, usage = _execute_role(
            root, "reviewer", prompt, skill="review-pr", issue=issue, review_pr=pr_url
        )
    except AuthExpiredError as exc:
        _record_role_error(
            root,
            "reviewer",
            label="reviewer/review-pr",
            started=started,
            exc=exc,
            issue=issue,
            decision=action,
        )
        typer.echo(f"PAUSED (auth expired): {exc}\n{retry}", err=True)
        raise typer.Exit(code=4) from None
    except QuotaExceededError as exc:
        _record_role_error(
            root,
            "reviewer",
            label="reviewer/review-pr",
            started=started,
            exc=exc,
            issue=issue,
            decision=action,
        )
        typer.echo(f"PAUSED (quota/rate-limit): {exc}\n{retry}", err=True)
        _echo_quota_action(exc.label)
        raise typer.Exit(code=3) from None
    except (RuntimeError, ValueError, OSError) as exc:
        _record_role_error(
            root,
            "reviewer",
            label="reviewer/review-pr",
            started=started,
            exc=exc,
            issue=issue,
            decision=action,
        )
        typer.echo(f"ERROR: {exc}\n{retry}", err=True)
        raise typer.Exit(code=1) from None
    _record_role_run(
        root,
        "reviewer",
        issue=issue,
        label="reviewer/review-pr",
        status=str(payload.get("status", "ok")),
        elapsed=time.monotonic() - started,
        usage=usage,
        decision=action,
    )
    if payload.get("status") != "ok":
        findings = [f for f in payload.get("findings", []) if isinstance(f, dict)]  # type: ignore[attr-defined]
        for f in findings:
            typer.echo(f"  {f.get('severity', '?')}: {format_blocker(f)}", err=True)
        typer.echo(
            f"STOPPED: the reviewer still requests changes for #{issue}: {payload.get('summary')}",
            err=True,
        )
        raise typer.Exit(code=1)
    _file_followups(root, issue, payload, pr_url)
    deferred = f" deferred to {ref} and" if ref else ""
    typer.echo(f"OK: #{issue}{deferred} confirmed by the reviewer. The human merges.")


@app.command()
def status(
    sync_github: Annotated[
        bool,
        typer.Option("--sync-github", help="Update the pinned [DASHBOARD] Project Status"),
    ] = False,
    offline: Annotated[
        bool,
        typer.Option("--offline", help="Skip GitHub issue/PR queries and read local repo only"),
    ] = False,
    repo_root: Annotated[Path | None, typer.Option("--repo-root")] = None,
) -> None:
    """Show current phase, HLR/REQ/slice progress, KPIs, and the single next recommended command."""
    root = _root(repo_root)
    if not offline:
        _tidy_worktrees(root)
    snap = collect_project_snapshot(root, include_github=not offline)
    typer.echo(f"Work mode: {get_work_mode(root)} (project-wide status below)")
    typer.echo("Preview your assigned work with: leitwerk fly --dry-run")
    typer.echo(format_status_text(snap))
    if sync_github:
        try:
            url = sync_status_issue(root, format_status_markdown(snap))
        except RuntimeError as exc:
            typer.echo(f"ERROR: {exc}", err=True)
            raise typer.Exit(code=1) from None
        typer.echo(f"Synced project status issue: {url}", err=True)


@app.command()
def dashboard(
    open_browser: Annotated[
        bool,
        typer.Option("--open", help="Open the generated HTML status report in your browser"),
    ] = False,
    offline: Annotated[
        bool,
        typer.Option("--offline", help="Skip GitHub issue/PR queries and read local repo only"),
    ] = False,
    out_file: Annotated[Path | None, typer.Option("--out-file")] = None,
    repo_root: Annotated[Path | None, typer.Option("--repo-root")] = None,
) -> None:
    """Generate a self-contained single-file HTML project status dashboard outside Git."""
    root = _root(repo_root)
    try:
        snap = collect_project_snapshot(root, include_github=not offline, strict=True)
    except DataError as exc:
        typer.echo(f"ERROR: dashboard not written, {exc}", err=True)
        raise typer.Exit(code=1) from None
    target = write_dashboard_html(root, snap, out_file=out_file)
    typer.echo(f"Dashboard written to: {target}")
    if open_browser:
        webbrowser.open(target.resolve().as_uri())


@app.command()
def fitness(
    no_commands: Annotated[
        bool,
        typer.Option("--no-commands", help="Skip external [[command_checks]] from fitness.toml"),
    ] = False,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Print structured JSON summary"),
    ] = False,
    repo_root: Annotated[Path | None, typer.Option("--repo-root")] = None,
) -> None:
    """Run deterministic architectural fitness functions and secret scans."""
    root = _root(repo_root)
    report = run_fitness_checks(root, run_commands=not no_commands)
    if json_output:
        payload = {
            "ok": report.ok,
            "checked_files": report.checked_files,
            "max_observed_lines": report.max_observed_lines,
            "fitness_violations": len(report.violations),
            "violations": [v.format_line() for v in report.violations],
        }
        typer.echo(json.dumps(payload, indent=2))
    else:
        for v in report.violations:
            typer.echo(f"VIOLATION: {v.format_line()}", err=True)
        if report.ok:
            typer.echo(
                f"OK: fitness checks passed ({report.checked_files} files checked, 0 violations)."
            )
    if not report.ok:
        raise typer.Exit(code=1)


class TaskStoppedError(Exception):
    """A fast-track task ended without approval; carries its result out of the worktree."""

    def __init__(self, result: FastTrackResult) -> None:
        super().__init__(result.summary)
        self.result = result


@app.command()
def task(
    prompt: Annotated[
        str | None,
        typer.Argument(help="Short description of a small bugfix, refactor, or maintenance task"),
    ] = None,
    issue: Annotated[
        str | None,
        typer.Option("--issue", help="Optional existing GitHub issue number (e.g. bug report)"),
    ] = None,
    bugfix: Annotated[
        bool,
        typer.Option(
            "--bugfix",
            help="Run independent fail-to-pass regression probe (base vs. fix) for bugfixes",
        ),
    ] = False,
    local_only: Annotated[
        bool,
        typer.Option("--local", help="Keep changes on a local task/* branch without pushing a PR"),
    ] = False,
    dry_run: Annotated[
        bool,
        typer.Option("--dry-run", help="Show planned fast-track scope limits without running"),
    ] = False,
    max_files: Annotated[
        int | None,
        typer.Option("--max-files", help="Override fast_track.max_changed_files limit"),
    ] = None,
    max_lines: Annotated[
        int | None,
        typer.Option("--max-lines", help="Override fast_track.max_diff_lines limit"),
    ] = None,
    quiet: Annotated[
        bool, typer.Option("--quiet", "-q", help="Suppress live progress lines on stderr")
    ] = False,
    repo_root: Annotated[Path | None, typer.Option("--repo-root")] = None,
) -> None:
    """Run a fast-track one-shot bugfix or maintenance task (implement -> fitness -> review)."""
    root = _root(repo_root)
    phase = _implementation_phase(root)
    if not dry_run and not local_only:
        _tidy_worktrees(root)
    roles_cfg = load_roles_config(root)
    budgets = load_budgets_config(root)
    runtime_name = budgets.container.runtime
    progress = ProgressReporter(enabled=(not quiet and not dry_run))
    if not dry_run:
        task_label = f"Issue #{issue}" if issue else (prompt or "maintenance task")[:60]
        progress.banner(
            f"Fast-Track Task: {task_label}",
            goal="Implement bounded fix, run fitness & regression checks, and pass review.",
            runtime=runtime_name,
            phase=phase,
            model_profile=active_profile_name(factory_state_dir(root)),
        )

    def _exec(
        r: Path,
        role: str,
        role_prompt: str,
        issue_nr: str | None,
        review_pr: str | None = None,
    ) -> tuple[dict[str, object], list[str], UsageMetrics]:
        cfg = roles_cfg.roles.get(role)
        tag = str(cfg.spec) if cfg else "unknown"
        goal = (
            "Implement bounded changes and tests inside implementation/."
            if role == "implementer"
            else "Audit fast-track diff against specs, fitness, and regression results."
        )
        if role in PHASE_AWARE_ROLES:
            role_prompt = f"{role_prompt}\n\n{reviewer_phase_prompt(phase)}"
        with progress.step(f"{role} [{tag}]", goal=goal) as step_ui:
            payload, changed_files, usage = _execute_role(
                r,
                role,
                role_prompt,
                issue=issue_nr,
                review_pr=review_pr,
                # Without a pull request there is no status to set.
                no_github=review_pr is None,
            )
            st = str(payload.get("status", "ok"))
            summary_line = str(payload.get("summary", ""))[:140]
            if st in {"ok", "approved"}:
                step_ui.ok(summary_line, usage=usage.format_compact())
            else:
                step_ui.warn(f"{st}: {summary_line}", usage=usage.format_compact())
            return payload, changed_files, usage

    task_id = issue or slugify_task(prompt or "")
    try:
        # A task never edits the checkout it was started in: it gets its own worktree on
        # origin/main, like a ticket. Dry runs and missing input need none.
        with (
            nullcontext(root)
            if dry_run or not (issue or prompt)
            else task_worktree(root, task_id) as work_root
        ):
            res = run_fast_track_task(
                work_root,
                prompt=prompt,
                issue_number=issue,
                execute_role_fn=_exec,
                bugfix=bugfix,
                local_only=local_only,
                dry_run=dry_run,
                max_files_override=max_files,
                max_lines_override=max_lines,
            )
            if res.exit_code != 0:
                raise TaskStoppedError(res)  # keeps the worktree and the work in it
    except TaskStoppedError as stopped:
        res = stopped.result
    except WorktreeError as exc:
        typer.echo(f"ERROR: {exc}", err=True)
        raise typer.Exit(code=2) from None
    except (ValueError, RuntimeError) as exc:
        typer.echo(f"ERROR: {exc}", err=True)
        raise typer.Exit(code=2) from None

    if dry_run:
        typer.echo(res.summary)
        return
    if res.exit_code == 0:
        pr_note = f" -> PR: {res.pr_url}" if res.pr_url else f" (local branch: {res.branch})"
        typer.echo(f"OK: fast-track approved in {res.attempts} attempt(s){pr_note}")
        return
    typer.echo(f"STOPPED (exit {res.exit_code}): {res.summary}", err=True)
    if res.exit_code == 3:
        _echo_quota_action()
    raise typer.Exit(code=res.exit_code)


@app.command()
def runtime(
    backend: Annotated[
        str | None,
        typer.Argument(help="Execution runtime: podman, bwrap, or unboxed (omit to inspect)"),
    ] = None,
    unsafe: Annotated[
        bool,
        typer.Option(
            "--unsafe",
            help="Required acknowledgement when enabling unsandboxed 'unboxed' mode",
        ),
    ] = False,
    repo_root: Annotated[Path | None, typer.Option("--repo-root")] = None,
) -> None:
    """Inspect or switch execution runtime backend (podman, bwrap, or unboxed)."""
    root = _root(repo_root)
    if backend is None:
        cur = load_budgets_config(root).container.runtime
        avail = "available" if runtime_available(cur) else "NOT installed"
        typer.echo(f"Execution runtime: {cur} ({avail})")
        return

    normalized = backend.strip().lower()
    if normalized not in {"podman", "bwrap", "unboxed"}:
        typer.echo("ERROR: runtime must be one of: podman, bwrap, unboxed.", err=True)
        raise typer.Exit(code=2)
    if normalized == "unboxed" and not unsafe:
        typer.echo(
            "ERROR: 'unboxed' disables container and kernel sandboxing. "
            "Pass --unsafe to confirm: leitwerk runtime unboxed --unsafe",
            err=True,
        )
        raise typer.Exit(code=2)

    saved = update_runtime_config(root, runtime=normalized)  # type: ignore[arg-type]
    typer.echo(f"OK: execution runtime set to '{saved}'.")
    if saved == "unboxed":
        typer.echo(
            "NOTE: 'unboxed' uses your existing host CLI logins and toolchains directly "
            "(no container build or auth-agy/auth-claude needed, no kernel sandbox)."
        )


def _check_owner(root: Path, issue: str) -> None:
    try:
        denial = check_issue_work_mode(root, issue)
    except (ValueError, RuntimeError) as exc:
        denial = str(exc)
    if denial:
        typer.echo(f"ERROR: {denial}", err=True)
        raise typer.Exit(code=1)


@app.command("work-mode")
def work_mode(
    mode: Annotated[str | None, typer.Argument(help="individual (default) or all")] = None,
    repo_root: Annotated[Path | None, typer.Option("--repo-root")] = None,
) -> None:
    """Inspect or set the local scope for ticket ownership, independent of flight level."""
    root = _root(repo_root)
    try:
        if mode is not None:
            set_work_mode(root, mode)
        typer.echo(f"Work mode: {get_work_mode(root)}")
    except (ValueError, RuntimeError, OSError) as exc:
        typer.echo(f"ERROR: {exc}", err=True)
        raise typer.Exit(code=2) from None


@app.command()
def journal(
    goal: Annotated[str | None, typer.Option("--goal")] = None,
    work: Annotated[str | None, typer.Option("--work")] = None,
    result: Annotated[str | None, typer.Option("--result")] = None,
    next_step: Annotated[str | None, typer.Option("--next")] = None,
    blockers: Annotated[str | None, typer.Option("--blockers")] = None,
    limit: Annotated[int, typer.Option("--last", min=1)] = 3,
    repo_root: Annotated[Path | None, typer.Option("--repo-root")] = None,
) -> None:
    """Read the last three handoffs or append one checkpoint to the shared journal."""
    root = _root(repo_root)
    try:
        if all(v is None for v in (goal, work, result, next_step, blockers)):
            entries = read_entries(root, limit)
            if not entries:
                typer.echo("No journal entries yet.")
            for entry in entries:
                typer.echo(json.dumps(entry, ensure_ascii=False, indent=2))
            return
        if not (
            goal
            and goal.strip()
            and work
            and work.strip()
            and result
            and result.strip()
            and next_step
            and next_step.strip()
        ):
            raise ValueError("Provide --goal, --work, --result and --next together.")
        append_entry(
            root, goal=goal, work=work, result=result, next_step=next_step, blockers=blockers or ""
        )
        typer.echo("Appended a checkpoint to .leitwerk/orchestrator.jsonl.")
    except (OSError, ValueError, RuntimeError) as exc:
        typer.echo(f"ERROR: {exc}", err=True)
        raise typer.Exit(code=1) from None


@app.command("flight-level")
def flight_level_cmd(
    level: Annotated[
        str | None,
        typer.Argument(help="Target flight level: manual, queue, or fleet (omit to inspect)"),
    ] = None,
    max_parallel: Annotated[
        int | None,
        typer.Option("--max-parallel", help="Max parallel worktrees in fleet mode (1-8)"),
    ] = None,
    auto_merge: Annotated[
        bool | None,
        typer.Option(
            "--auto-merge/--no-auto-merge",
            help="Enable or disable GitHub auto-merge when approved",
        ),
    ] = None,
    check_path_disjoint: Annotated[
        bool | None,
        typer.Option(
            "--check-path-disjoint/--allow-path-overlap",
            help="Serialize tickets whose allowed_paths overlap (recommended)",
        ),
    ] = None,
    repo_root: Annotated[Path | None, typer.Option("--repo-root")] = None,
) -> None:
    """Inspect or switch Leitwerk flight level (manual, queue, or fleet)."""
    root = _root(repo_root)
    if level is None:
        cfg = load_budgets_config(root).flight
        typer.echo(
            f"Flight level: {cfg.level} "
            f"(max_parallel={cfg.max_parallel}, auto_merge={cfg.auto_merge}, "
            f"check_path_disjoint={cfg.check_path_disjoint}, "
            f"max_concurrent_reviews={cfg.max_concurrent_reviews})"
        )
        return

    normalized = level.strip().lower()
    if normalized not in {"manual", "queue", "fleet"}:
        typer.echo("ERROR: flight level must be one of: manual, queue, fleet.", err=True)
        raise typer.Exit(code=2)

    cfg = update_flight_config(
        root,
        level=normalized,  # type: ignore[arg-type]
        max_parallel=max_parallel,
        auto_merge=auto_merge,
        check_path_disjoint=check_path_disjoint,
    )
    typer.echo(
        f"OK: flight level set to '{cfg.level}' "
        f"(max_parallel={cfg.max_parallel}, auto_merge={cfg.auto_merge}, "
        f"check_path_disjoint={cfg.check_path_disjoint})."
    )


@app.command()
def fly(
    milestone: Annotated[
        str | None,
        typer.Option("--milestone", help="Optional GitHub milestone filter (e.g. baseline-1)"),
    ] = None,
    dry_run: Annotated[
        bool,
        typer.Option("--dry-run", help="Show planned DAG waves without launching any containers"),
    ] = False,
    once: Annotated[
        bool,
        typer.Option("--once", help="Run at most one wave of runnable slices and exit"),
    ] = False,
    stop_on_halt: Annotated[
        bool,
        typer.Option("--stop-on-halt", help="Stop immediately if any slice enters gate:halt"),
    ] = False,
    max_parallel: Annotated[
        int | None,
        typer.Option("--max-parallel", help="Override fleet max_parallel for this run"),
    ] = None,
    repo_root: Annotated[Path | None, typer.Option("--repo-root")] = None,
) -> None:
    """Run ready DAG slices automatically in 'queue' (sequential) or 'fleet' (parallel) mode."""
    root = _root(repo_root)
    _implementation_phase(root)
    if not dry_run:
        _tidy_worktrees(root)
    phase = _phase_name(root)
    typer.echo(f"==> Flight [phase: {phase}]{header_tag(factory_state_dir(root))}", err=True)
    try:
        report = run_autopilot(
            root,
            milestone=milestone,
            dry_run=dry_run,
            once=once,
            stop_on_halt=stop_on_halt,
            max_parallel_override=max_parallel,
        )
    except RuntimeError as exc:
        typer.echo(f"ERROR: {exc}", err=True)
        raise typer.Exit(code=1) from None

    if report.dry_run:
        typer.echo(f"DRY-RUN flight plan (level={report.level}):")
        for note in report.notes:
            typer.echo(note)
        if not report.waves_planned:
            typer.echo("  No runnable open slices found.")
        for idx, wave in enumerate(report.waves_planned, start=1):
            items = ", ".join(f"#{t.number} ({t.slug})" for t in wave)
            typer.echo(f"  Wave {idx} [parallel={len(wave)}]: {items}")
        if report.blocked_tickets:
            blocked_str = ", ".join(f"#{t.number} ({t.slug})" for t in report.blocked_tickets)
            typer.echo(f"  Blocked / halted / in-review: {blocked_str}")
        return

    for outcome in report.outcomes:
        tag = "PASS" if outcome.exit_code == 0 else f"EXIT({outcome.exit_code})"
        typer.echo(
            f"[{tag}] #{outcome.issue_number} {outcome.title} ({outcome.duration_seconds:.1f}s)"
        )
        if outcome.exit_code != 0 and outcome.detail:
            typer.echo(f"      {outcome.detail}")
    for note in report.notes:
        typer.echo(note)
    if report.exit_code != 0:
        raise typer.Exit(code=report.exit_code)


@app.command("build-containers")
def build_containers_cmd(
    runtime: Annotated[
        str,
        typer.Option("--runtime", help="Container runtime: auto, podman, or docker"),
    ] = "auto",
    target: Annotated[
        str,
        typer.Option("--target", help="Which layered images to build: all, agent, or verify"),
    ] = "all",
    repo_root: Annotated[Path | None, typer.Option("--repo-root")] = None,
) -> None:
    """Build Leitwerk base images and layer project-owned Containerfile.toolchain on top."""
    if target not in {"all", "agent", "verify"}:
        typer.echo("ERROR: --target must be one of: all, agent, verify.", err=True)
        raise typer.Exit(code=2)
    root = _root(repo_root)
    try:
        notes = build_layered_images(
            root,
            runtime=runtime,
            target=target,  # type: ignore[arg-type]
        )
    except (FileNotFoundError, RuntimeError) as exc:
        typer.echo(f"ERROR: {exc}", err=True)
        raise typer.Exit(code=1) from None
    for note in notes:
        typer.echo(f"OK: {note}")


@app.command("implementation-check")
def implementation_check_cmd(
    stage: Annotated[
        list[str] | None,
        typer.Option(
            "--stage",
            help="Stages to run (repeatable: setup, lint, build, unit_test, component_test)",
        ),
    ] = None,
    in_container: Annotated[
        bool,
        typer.Option(
            "--in-container",
            help="Run configured commands inside the project verify+toolchain container",
        ),
    ] = False,
    build_image: Annotated[
        bool,
        typer.Option("--build", help="Build verify+toolchain image before running in container"),
    ] = False,
    runtime: Annotated[
        str,
        typer.Option("--runtime", help="Container runtime for --in-container: auto|podman|docker"),
    ] = "auto",
    repo_root: Annotated[Path | None, typer.Option("--repo-root")] = None,
) -> None:
    """Run configured polyglot commands from .leitwerk/config/implementation.toml."""
    root = _root(repo_root)
    stages = tuple(stage) if stage else CI_STAGES
    try:
        report = run_implementation_checks(
            root,
            stages=stages,
            in_container=in_container,
            build_image=build_image,
            runtime=runtime,
        )
    except (ValueError, FileNotFoundError, RuntimeError) as exc:
        typer.echo(f"ERROR: {exc}", err=True)
        raise typer.Exit(code=1) from None

    for note in report.notes:
        typer.echo(note)
    if report.skipped:
        return
    for step in report.steps:
        status = "PASS" if step.returncode == 0 else f"FAIL({step.returncode})"
        typer.echo(f"[{status}] {step.stage} ({step.duration_seconds:.1f}s): {' '.join(step.argv)}")
    if not report.ok:
        raise typer.Exit(code=1)


@app.command(help="Check the sandbox and the role cards of this project.")
def selftest(
    allow_no_podman: Annotated[bool, typer.Option("--allow-no-podman")] = False,
    repo_root: Annotated[Path | None, typer.Option("--repo-root")] = None,
) -> None:
    checks = run_selftest(_root(repo_root), allow_no_podman=allow_no_podman)
    failed = False
    for check in checks:
        typer.echo(f"[{check.status:<4}] {check.name}: {check.detail}")
        if check.status == "FAIL":
            failed = True
    if failed:
        raise typer.Exit(code=1)
