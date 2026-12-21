from __future__ import annotations

import contextlib
import json
import re
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path

from leitwerk.adapters import AuthExpiredError, QuotaExceededError, UsageMetrics
from leitwerk.checkevidence import format_check_evidence
from leitwerk.config import factory_state_dir, load_budgets_config, load_roles_config
from leitwerk.fitness import run_fitness_checks
from leitwerk.gitcommit import git_commit, off_hours_enabled
from leitwerk.github import (
    JournalStep,
    _run_gh,
    fetch_issue,
    format_execution_journal,
    update_pr_body,
)
from leitwerk.localverify import run_local_verify
from leitwerk.metrics import StepMetric, build_ticket_metric, record_ticket_metric
from leitwerk.modelprofile import active_profile_name
from leitwerk.models import RoleModelConfig
from leitwerk.phase import phase_label
from leitwerk.regression import run_fail_to_pass_probe
from leitwerk.review import review_base
from leitwerk.worktree import committed_worktree

# (root, role, prompt, issue); the reviewer also gets `review_pr=<url>` once the PR exists, so
# the executor can publish the leitwerk/review status on it.
RoleExecutorFn = Callable[..., tuple[dict[str, object], list[str], UsageMetrics]]


class AgentStoppedError(RuntimeError):
    """An agent run failed after it may have written files.

    `applied` are the files salvaged into the working tree, `rejected` the ones the path guard
    kept out. Both are empty for roles that do not salvage.
    """

    def __init__(
        self,
        message: str,
        applied: list[str] | None = None,
        rejected: list[str] | None = None,
        *,
        timed_out: bool = False,
        usage: UsageMetrics | None = None,
    ) -> None:
        super().__init__(message)
        self.applied = applied or []
        self.rejected = rejected or []
        self.timed_out = timed_out
        self.usage = usage


def role_error_status(exc: BaseException) -> str | None:
    if isinstance(exc, AuthExpiredError):
        return "auth"
    if isinstance(exc, QuotaExceededError):
        return "paused"
    if isinstance(exc, AgentStoppedError):
        return "error"
    return None


def role_error_step(
    role: str, cfg: RoleModelConfig, started: float, exc: BaseException
) -> JournalStep | None:
    status = role_error_status(exc)
    if status is None:
        return None
    usage = (exc.usage if isinstance(exc, AgentStoppedError) else None) or UsageMetrics()
    return JournalStep(
        role=role,
        adapter=cfg.adapter,
        model=cfg.model,
        effort=cfg.effort,
        status=status,
        elapsed_seconds=time.monotonic() - started,
        detail=str(exc).strip().split("\n", 1)[0][:240],
        usage=usage.format_compact(),
        input_tokens=usage.input_tokens or 0,
        output_tokens=usage.output_tokens or 0,
        cached_input_tokens=usage.cached_input_tokens or 0,
        cache_creation_tokens=usage.cache_creation_tokens or 0,
        cost_usd=usage.cost_usd or 0.0,
    )


PROPOSAL_HINT = (
    " If the task needs a change to specs/, run `leitwerk proposal new --from N` for the issue"
    ' or `leitwerk proposal new "<text>"`.'
)


@dataclass
class FastTrackResult:
    exit_code: int
    branch: str
    attempts: int
    changed_files: list[str] = field(default_factory=list)
    pr_url: str = ""
    summary: str = ""
    notes: list[str] = field(default_factory=list)


def slugify_task(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return slug[:36].rstrip("-") or "quick-task"


def measure_changed_diff_lines(repo_root: Path, changed_files: list[str]) -> int:
    """Count total added and deleted lines across tracked and untracked changed files.

    Counted against the merge base with origin/main, because earlier attempts are committed.
    """
    if not changed_files:
        return 0
    total = 0
    tracked_seen: set[str] = set()
    proc = subprocess.run(
        [
            "git",
            "-C",
            str(repo_root),
            "diff",
            "--numstat",
            review_base(repo_root) or "HEAD",
            "--",
            *changed_files,
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode == 0:
        for line in proc.stdout.splitlines():
            parts = line.split("\t")
            if len(parts) < 3:
                continue
            added, deleted, path = parts[0], parts[1], parts[2]
            tracked_seen.add(path)
            if added.isdigit():
                total += int(added)
            if deleted.isdigit():
                total += int(deleted)

    for rel in changed_files:
        if rel in tracked_seen:
            continue
        fp = repo_root / rel
        if fp.is_file():
            with contextlib.suppress(OSError):
                total += len(fp.read_text(encoding="utf-8", errors="ignore").splitlines())
    return total


def check_fast_track_scope(
    repo_root: Path,
    changed_files: list[str],
    *,
    max_files: int,
    max_diff_lines: int,
) -> list[str]:
    violations: list[str] = []
    if len(changed_files) > max_files:
        violations.append(
            f"Changed {len(changed_files)} files (fast-track limit: {max_files}). "
            "Use the full spec + Feature Slice workflow for larger changes."
        )
    diff_lines = measure_changed_diff_lines(repo_root, changed_files)
    if diff_lines > max_diff_lines:
        violations.append(
            f"Changed {diff_lines} lines (fast-track limit: {max_diff_lines}). "
            "Use the full spec + Feature Slice workflow for larger changes."
        )
    return violations


def commit_fast_track_branch(
    repo_root: Path,
    *,
    branch: str,
    title: str,
    changed_files: list[str],
    issue_number: str | None = None,
) -> str:
    """Commit the changed files on `branch` (created from the current HEAD); return the new HEAD.

    The commit comes before the review so the tree is clean and `leitwerk/review` can be set
    on exactly the reviewed commit.
    """
    subprocess.run(
        ["git", "-C", str(repo_root), "checkout", "-B", branch],
        check=True,
        capture_output=True,
        text=True,
    )
    for rel in changed_files:
        subprocess.run(
            ["git", "-C", str(repo_root), "add", "-A", "--", rel],
            check=True,
            capture_output=True,
            text=True,
        )
    staged_diff = subprocess.run(
        ["git", "-C", str(repo_root), "diff", "--cached", "--quiet"],
        capture_output=True,
        text=True,
        check=False,
    )
    if staged_diff.returncode != 0:
        subject = f"implementation: {short_title(title, 56).lower()}".rstrip(".")
        commit_args = ["-s", "-m", subject]
        if issue_number:
            commit_args.extend(["-m", f"Closes #{issue_number}"])
        git_commit(repo_root, commit_args, off_hours=off_hours_enabled(repo_root))
    return subprocess.run(
        ["git", "-C", str(repo_root), "rev-parse", "HEAD"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def short_title(text: str, limit: int = 72) -> str:
    """First line of a task prompt, cut on a word boundary: GitHub refuses titles over 256
    characters, and a pasted finding must not become the PR title or commit subject."""
    line = next((ln.strip() for ln in text.splitlines() if ln.strip()), "")
    line = " ".join(line.split())
    if len(line) <= limit:
        return line
    cut = line[: limit - 3].rsplit(" ", 1)[0] or line[: limit - 3]
    return cut.rstrip(" ,;:") + "..."


def push_fast_track_pr(
    repo_root: Path,
    *,
    branch: str,
    title: str,
    journal_md: str,
    issue_number: str | None = None,
) -> str:
    """Push the branch and open the pull request, or update the open one; return its URL."""
    subprocess.run(
        ["git", "-C", str(repo_root), "push", "-u", "origin", branch],
        check=True,
        capture_output=True,
        text=True,
    )
    close_line = f"Closes #{issue_number}\n\n" if issue_number else ""
    human_check = (
        "### Human Merge Checklist (Fast-Track)\n"
        "- [ ] Confirmed no unrecorded requirement (`specs/`) or architecture (`specs/adr/`) "
        "drift; opened follow-up ADR/spec update if needed.\n\n"
    )
    pr_body = f"{close_line}{human_check}{journal_md}"
    existing = _run_gh(
        ["pr", "list", "--head", branch, "--state", "open", "--json", "url"],
        cwd=repo_root,
    )
    if existing.ok and existing.stdout.strip():
        prs: list[dict[str, object]] = json.loads(existing.stdout)
        if prs:
            pr_url = str(prs[0]["url"])
            update_pr_body(repo_root, pr_url, pr_body)
            return pr_url

    pr_title = f"[FAST-TRACK] {short_title(title)}"
    created = _run_gh(
        [
            "pr",
            "create",
            "--head",
            branch,
            "--base",
            "main",
            "--title",
            pr_title,
            "--body",
            pr_body,
            "--label",
            "role:implementer",
        ],
        cwd=repo_root,
    )
    if not created.ok:
        msg = f"gh pr create failed: {created.stderr.strip()}"
        raise RuntimeError(msg)
    return created.stdout.strip()


def run_fast_track_task(
    repo_root: Path,
    *,
    prompt: str | None,
    issue_number: str | None,
    execute_role_fn: RoleExecutorFn,
    bugfix: bool = False,
    local_only: bool = False,
    dry_run: bool = False,
    max_files_override: int | None = None,
    max_lines_override: int | None = None,
    test_command_override: list[str] | None = None,
) -> FastTrackResult:
    """Run a bounded one-shot maintenance/bugfix loop (implementer -> fitness -> reviewer)."""
    budgets = load_budgets_config(repo_root).fast_track
    roles_cfg = load_roles_config(repo_root)
    max_files = max_files_override or budgets.max_changed_files
    max_lines = max_lines_override or budgets.max_diff_lines

    task_title = (prompt or "").strip()
    task_context = task_title
    is_bugfix = bugfix
    if issue_number:
        if not local_only and not dry_run:
            gh_issue = fetch_issue(repo_root, issue_number)
            task_title = task_title or gh_issue.title
            task_context = f"Issue #{issue_number}: {gh_issue.title}\n\n{gh_issue.body}"
            if "type:defect" in gh_issue.labels or gh_issue.title.upper().startswith("[DEFECT]"):
                is_bugfix = True
        else:
            task_title = task_title or f"Issue #{issue_number}"
            task_context = f"Issue #{issue_number}: {task_title}"

    if not task_title:
        msg = "Provide a task prompt or --issue <nr>."
        raise ValueError(msg)

    branch = f"task/gh-{issue_number}" if issue_number else f"task/{slugify_task(task_title)}"
    if dry_run:
        return FastTrackResult(
            exit_code=0,
            branch=branch,
            attempts=0,
            summary=f"DRY-RUN fast-track '{task_title}' on {branch} "
            f"(max_files={max_files}, max_lines={max_lines}, "
            f"max_iterations={budgets.max_iterations}, human_merge={budgets.require_human_merge})",
        )

    journal_steps: list[JournalStep] = []
    task_start = time.monotonic()
    all_changed: set[str] = set()
    impl_cfg = roles_cfg.roles["implementer"]
    rev_cfg = roles_cfg.roles["reviewer"]
    label_id = issue_number or "task"

    recorded = False

    def _record(outcome: str, attempts: int, pr_url: str = "") -> None:
        nonlocal recorded
        if journal_steps and not recorded:
            recorded = True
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
            record_ticket_metric(
                repo_root,
                build_ticket_metric(
                    issue_number=label_id,
                    issue_title=task_title,
                    outcome=outcome,
                    attempts=attempts,
                    elapsed_seconds=time.monotonic() - task_start,
                    pr_url=pr_url,
                    steps=step_metrics,
                    kind="task",
                    paused_role=journal_steps[-1].role if outcome == "paused" else "",
                    model_profile=active_profile_name(factory_state_dir(repo_root)),
                    phase=phase_label(repo_root),
                ),
            )

    def _finish(result: FastTrackResult, outcome: str) -> FastTrackResult:
        _record(outcome, result.attempts, result.pr_url)
        return result

    def _execute(
        role: str,
        cfg: RoleModelConfig,
        role_prompt: str,
        started: float,
        **role_kwargs: str,
    ) -> tuple[dict[str, object], list[str], UsageMetrics]:
        try:
            return execute_role_fn(repo_root, role, role_prompt, issue_number, **role_kwargs)
        except Exception as exc:
            step = role_error_step(role, cfg, started, exc)
            if step is not None:
                journal_steps.append(step)
            raise

    attempt = 0

    def _run() -> FastTrackResult:
        nonlocal attempt
        feedback = ""
        for attempt in range(1, budgets.max_iterations + 1):
            t_impl = time.monotonic()
            impl_prompt = (
                f"Fast-track maintenance/bugfix task (stay within <= {max_files} files and "
                f"<= {max_lines} diff lines).\n"
                "Rules:\n"
                "- Read specs/ and specs/adr/ read-only; if this task requires changing "
                "requirements or architecture, return status='halt' immediately and name "
                "`leitwerk proposal new --from N` in the summary.\n"
                "- For any bugfix, write a failing regression test first and verify it passes.\n\n"
                f"Task:\n{task_context}"
                + (f"\n\nFix these findings from previous check:\n{feedback}" if feedback else "")
            )
            try:
                impl_payload, changed, impl_usage = _execute(
                    "implementer", impl_cfg, impl_prompt, t_impl
                )
            except AuthExpiredError as exc:
                return _finish(
                    FastTrackResult(4, branch, attempt, sorted(all_changed), summary=str(exc)),
                    "paused",
                )
            except QuotaExceededError as exc:
                return _finish(
                    FastTrackResult(3, branch, attempt, sorted(all_changed), summary=str(exc)),
                    "paused",
                )
            except (RuntimeError, ValueError, PermissionError) as exc:
                return _finish(
                    FastTrackResult(2, branch, attempt, sorted(all_changed), summary=str(exc)),
                    "error",
                )

            all_changed.update(changed)
            tracked = sorted(all_changed)
            journal_steps.append(
                JournalStep(
                    role="implementer",
                    adapter=impl_cfg.adapter,
                    model=impl_cfg.model,
                    effort=impl_cfg.effort,
                    status=str(impl_payload.get("status", "unknown")),
                    elapsed_seconds=time.monotonic() - t_impl,
                    detail=(
                        f"Fast-track attempt {attempt}: "
                        f"{str(impl_payload.get('summary', ''))[:320]}"
                    ),
                    usage=impl_usage.format_compact(),
                    input_tokens=impl_usage.input_tokens or 0,
                    output_tokens=impl_usage.output_tokens or 0,
                    cached_input_tokens=impl_usage.cached_input_tokens or 0,
                    cache_creation_tokens=impl_usage.cache_creation_tokens or 0,
                    cost_usd=impl_usage.cost_usd or 0.0,
                )
            )
            if impl_payload.get("status") == "halt":
                return _finish(
                    FastTrackResult(
                        2,
                        branch,
                        attempt,
                        tracked,
                        summary=str(impl_payload.get("summary", "implementer halted"))
                        + PROPOSAL_HINT,
                    ),
                    "halt",
                )

            # Deterministic scope guard before spending any reviewer tokens
            scope_errors = check_fast_track_scope(
                repo_root, tracked, max_files=max_files, max_diff_lines=max_lines
            )
            if scope_errors:
                return _finish(
                    FastTrackResult(
                        2,
                        branch,
                        attempt,
                        tracked,
                        summary="Fast-track scope guard halted: " + " ".join(scope_errors),
                    ),
                    "halt",
                )

            # Deterministic architectural fitness & secret scan before reviewer tokens
            fit_report = run_fitness_checks(repo_root)
            if not fit_report.ok:
                feedback = (
                    "Deterministic fitness/security violations:\n" + fit_report.format_feedback()
                )
                if attempt >= budgets.max_iterations:
                    return _finish(
                        FastTrackResult(
                            2,
                            branch,
                            attempt,
                            tracked,
                            summary=f"Fitness checks failed after {attempt} attempts:\n{feedback}",
                        ),
                        "halt",
                    )
                continue

            # Independent fail-to-pass regression probe for bugfixes (not pure refactorings)
            repro_block = ""
            if is_bugfix:
                probe = run_fail_to_pass_probe(
                    repo_root,
                    changed_files=tracked,
                    test_command=test_command_override,
                    # Earlier attempts are committed, so HEAD is no longer the unfixed base.
                    base_ref=review_base(repo_root) or "HEAD",
                )
                repro_block = (
                    "\n\n"
                    + probe.format_for_reviewer()
                    + "\nBugfix review rule: Verify Run 1 failed on the reported defect behavior "
                    "(not a build or setup error) and Run 2 passed. If the new test passed on BOTH "
                    "base and fix, or if Run 1 had a build/setup error, you MUST return "
                    "status='changes_requested'."
                )

            # Commit before the review: the tree is clean, so leitwerk/review can be set on it.
            pr_url = ""
            verify_result = None
            if tracked:
                head = commit_fast_track_branch(
                    repo_root,
                    branch=branch,
                    title=task_title,
                    changed_files=tracked,
                    issue_number=issue_number,
                )
                if load_budgets_config(repo_root).local_verify.enabled:
                    verify_result = run_local_verify(
                        repo_root,
                        max_fix_rounds=0,
                        timeout_minutes=load_budgets_config(repo_root).local_verify.timeout_minutes,
                        request_fix=lambda *_args: None,
                        checkout=partial(
                            committed_worktree, repo_root, head, prefix="leitwerk-verify-"
                        ),
                    )
                    if verify_result.status == "error":
                        return _finish(
                            FastTrackResult(
                                2, branch, attempt, tracked, summary=verify_result.detail
                            ),
                            "error",
                        )
                    if verify_result.status == "failed":
                        feedback = (
                            f"Project checks failed at stage '{verify_result.stage}':\n"
                            f"{verify_result.excerpt}"
                        )
                        if attempt >= budgets.max_iterations:
                            return _finish(
                                FastTrackResult(
                                    2,
                                    branch,
                                    attempt,
                                    tracked,
                                    summary=f"Project checks failed after {attempt} attempts:\n"
                                    f"{feedback}",
                                ),
                                "halt",
                            )
                        continue
                if not local_only:
                    pr_url = push_fast_track_pr(
                        repo_root,
                        branch=branch,
                        title=task_title,
                        journal_md=format_execution_journal(
                            label_id,
                            branch,
                            attempt,
                            tracked,
                            journal_steps,
                            reviewer_verdict="pending",
                            auto_merge_status="human-merge-required (fast-track)",
                        ),
                        issue_number=issue_number,
                    )

            # Independent cross-vendor second-model review
            t_rev = time.monotonic()
            rev_prompt = (
                f"Fast-track review for task:\n{task_context}\n\n"
                f"Changed files: {', '.join(tracked)}\n"
                "Stage 1: Verify the diff does not contradict specs/ or specs/adr/ and fits a "
                "small maintenance/bugfix scope. Explicitly state in your summary whether any "
                "Spec/ADR follow-up is needed ('Spec/ADR impact: none' or concrete follow-up).\n"
                "Stage 2: Verify code quality, regression test coverage, and zero regressions."
                f"\n\n{format_check_evidence(fit_report, verify_result)}" + repro_block
            )
            try:
                rev_payload, _, rev_usage = _execute(
                    "reviewer",
                    rev_cfg,
                    rev_prompt,
                    t_rev,
                    **({"review_pr": pr_url} if pr_url else {}),
                )
            except AuthExpiredError as exc:
                return _finish(
                    FastTrackResult(4, branch, attempt, tracked, summary=str(exc)), "paused"
                )
            except QuotaExceededError as exc:
                return _finish(
                    FastTrackResult(3, branch, attempt, tracked, summary=str(exc)), "paused"
                )
            except (RuntimeError, ValueError, PermissionError) as exc:
                return _finish(
                    FastTrackResult(2, branch, attempt, tracked, summary=str(exc)), "error"
                )

            rev_status = str(rev_payload.get("status", "changes_requested"))
            journal_steps.append(
                JournalStep(
                    role="reviewer",
                    adapter=rev_cfg.adapter,
                    model=rev_cfg.model,
                    effort=rev_cfg.effort,
                    status=rev_status,
                    elapsed_seconds=time.monotonic() - t_rev,
                    detail=(
                        f"Fast-track attempt {attempt}: {str(rev_payload.get('summary', ''))[:320]}"
                    ),
                    usage=rev_usage.format_compact(),
                    input_tokens=rev_usage.input_tokens or 0,
                    output_tokens=rev_usage.output_tokens or 0,
                    cached_input_tokens=rev_usage.cached_input_tokens or 0,
                    cache_creation_tokens=rev_usage.cache_creation_tokens or 0,
                    cost_usd=rev_usage.cost_usd or 0.0,
                )
            )
            if rev_status == "ok":
                journal_md = format_execution_journal(
                    label_id,
                    branch,
                    attempt,
                    tracked,
                    journal_steps,
                    reviewer_verdict="approved",
                    auto_merge_status="human-merge-required (fast-track)",
                )
                if pr_url:
                    pr_url = push_fast_track_pr(
                        repo_root,
                        branch=branch,
                        title=task_title,
                        journal_md=journal_md,
                        issue_number=issue_number,
                    )
                return _finish(
                    FastTrackResult(
                        exit_code=0,
                        branch=branch,
                        attempts=attempt,
                        changed_files=tracked,
                        pr_url=pr_url,
                        summary=str(rev_payload.get("summary", "Approved")),
                    ),
                    "approved",
                )

            if rev_status == "halt":
                return _finish(
                    FastTrackResult(
                        2,
                        branch,
                        attempt,
                        tracked,
                        summary=str(rev_payload.get("summary", "reviewer halted")),
                    ),
                    "halt",
                )

            feedback = json.dumps(rev_payload.get("findings", []), indent=2)

        return _finish(
            FastTrackResult(
                exit_code=2,
                branch=branch,
                attempts=budgets.max_iterations,
                changed_files=sorted(all_changed),
                summary=(
                    f"Fast-track reached max_iterations ({budgets.max_iterations}) "
                    "without approval."
                ),
            ),
            "halt",
        )

    try:
        return _run()
    except Exception:
        _record("error", attempt)
        raise
