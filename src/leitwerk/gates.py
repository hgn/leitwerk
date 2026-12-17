from __future__ import annotations

import json
import os
import re
import subprocess
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import yaml

from leitwerk.config import factory_state_dir, load_implementation_profile
from leitwerk.discoverygate import discovery_tree, entry_findings
from leitwerk.fitness import run_fitness_checks
from leitwerk.implementation import run_implementation_checks
from leitwerk.models import BaselineLock, HoldoutFeedback, HoldoutManifest
from leitwerk.phase import PhaseError, current_phase
from leitwerk.podman import FORBIDDEN_ENV_KEYS
from leitwerk.ratchet import evaluate_ratchet
from leitwerk.testfirst import BLIND_METRIC, blind_requirement_ids
from leitwerk.validate import sha256_file, validate_repo

_OPEN_QUESTIONS_RE = re.compile(
    r"^##\s+Open\s+Questions\s*$(.*?)(?:^##\s+|\Z)",
    re.MULTILINE | re.DOTALL,
)


@dataclass
class GateResult:
    gate: str
    ok: bool
    messages: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    holdout_feedback: list[HoldoutFeedback] = field(default_factory=list)


def has_open_questions(spec_md_path: Path) -> bool:
    text = spec_md_path.read_text(encoding="utf-8")
    match = _OPEN_QUESTIONS_RE.search(text)
    if not match:
        return True
    body = match.group(1)
    meaningful = [
        line.strip()
        for line in body.splitlines()
        if line.strip()
        and not line.strip().startswith("<!--")
        and line.strip().lower() not in {"none.", "none", "- none", "- none."}
    ]
    return len(meaningful) > 0


def run_entry_gate(repo_root: Path, baseline_name: str) -> GateResult:
    # Freezing a new baseline replaces the old lock, so its hashes must not block it.
    report = validate_repo(repo_root, check_baseline_lock=False)
    if not report.ok:
        return GateResult(gate="entry", ok=False, messages=report.errors)

    spec_md = repo_root / "specs/spec.md"
    if has_open_questions(spec_md):
        return GateResult(
            gate="entry",
            ok=False,
            messages=["specs/spec.md still has open questions; cannot freeze baseline."],
        )

    # Findings only block in maintain. Without a phase they are warnings, as in develop.
    try:
        phase = current_phase(repo_root) or "develop"
    except PhaseError:
        phase = "develop"
    errors, warnings = entry_findings(repo_root, phase)
    if errors:
        return GateResult(
            gate="entry",
            ok=False,
            messages=[f"Discovery check (phase {phase}): {line}" for line in errors],
        )

    specs_dir = repo_root / "specs"
    file_hashes: dict[str, str] = {}
    for file_path in sorted(p for p in specs_dir.rglob("*") if p.is_file()):
        if file_path.name == "baseline.lock.json":
            continue
        rel = file_path.relative_to(repo_root).as_posix()
        file_hashes[rel] = sha256_file(file_path)

    lock = BaselineLock(
        baseline=baseline_name,
        frozen_at=datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        files=file_hashes,
        discovery_tree=discovery_tree(repo_root),
    )
    lock_path = specs_dir / "baseline.lock.json"
    lock_path.write_text(
        json.dumps(lock.model_dump(mode="json", exclude_none=True), indent=2) + "\n",
        encoding="utf-8",
    )
    return GateResult(
        gate="entry",
        ok=True,
        messages=[f"Baseline '{baseline_name}' frozen ({len(file_hashes)} files hashed)."],
        warnings=[f"Discovery check (phase {phase}): {line}" for line in warnings],
    )


def run_ticket_gate(repo_root: Path) -> GateResult:
    lock_path = repo_root / "specs/baseline.lock.json"
    if not lock_path.is_file():
        return GateResult(
            gate="ticket",
            ok=False,
            messages=["specs/baseline.lock.json missing; run `leitwerk baseline freeze` first."],
        )
    report = validate_repo(repo_root)
    if not report.ok:
        return GateResult(gate="ticket", ok=False, messages=report.errors)
    if has_open_questions(repo_root / "specs/spec.md"):
        return GateResult(
            gate="ticket",
            ok=False,
            messages=["specs/spec.md still has open questions."],
        )
    return GateResult(gate="ticket", ok=True, messages=["Baseline check passed: baseline intact."])


def filter_holdout_results(
    manifest: HoldoutManifest,
    raw_outcomes: dict[str, tuple[bool, str]] | dict[str, tuple[str, str]],
) -> list[HoldoutFeedback]:
    feedback: list[HoldoutFeedback] = []
    for entry in manifest.tests:
        raw = raw_outcomes.get(entry.test_id)
        if raw is None:
            status_str: str = "failed"
            observed = "Test did not run at the release check."
        else:
            flag, observed = raw
            if isinstance(flag, bool):
                status_str = "passed" if flag else "failed"
            elif flag in {"passed", "failed", "skipped"}:
                status_str = flag
            else:
                status_str = "failed"

        # Emit only the first sanitized behavior line so holdout source never leaks.
        sanitized = observed.splitlines()[0][:240] if observed else ""
        feedback.append(
            HoldoutFeedback(
                test_id=entry.test_id,
                req_ids=entry.req_ids,
                status=status_str,  # type: ignore[arg-type]
                observed_behavior="Passed." if status_str == "passed" else sanitized,
            )
        )
    return feedback


def _resolve_commit_sha(repo_root: Path) -> str:
    proc = subprocess.run(
        ["git", "-C", str(repo_root), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode == 0 and proc.stdout.strip():
        return proc.stdout.strip()
    return "uncommitted"


def _looks_skipped(returncode: int, output: str) -> bool:
    if returncode == 5:
        return True
    low = output.lower()
    if re.search(r"\bskipped\b", low) and not re.search(r"\b[1-9]\d*\s+passed\b", low):
        return True
    return "skipped:" in low


def execute_holdout_manifest(
    repo_root: Path,
    holdout_root: Path,
    manifest: HoldoutManifest,
    *,
    artifact_path: Path | None = None,
) -> dict[str, tuple[str, str]]:
    """Execute every declared holdout acceptance test against the concrete release candidate."""
    fallback_cmds: list[list[str]] = []
    if (factory_state_dir(repo_root) / "config/implementation.toml").is_file():
        fallback_cmds = load_implementation_profile(repo_root).commands.steps("holdout_test")

    env = {k: v for k, v in os.environ.items() if k not in FORBIDDEN_ENV_KEYS}
    env["LEITWERK_IMPLEMENTATION_ROOT"] = str(repo_root.resolve())
    env["LEITWERK_HOLDOUT_ROOT"] = str(holdout_root.resolve())
    env["LC_ALL"] = "C"
    if artifact_path is not None and artifact_path.exists():
        env["LEITWERK_ARTIFACT"] = str(artifact_path.resolve())

    outcomes: dict[str, tuple[str, str]] = {}
    for entry in manifest.tests:
        argv = (
            list(entry.command)
            if entry.command
            else (list(fallback_cmds[0]) if fallback_cmds else [])
        )
        if not argv:
            outcomes[entry.test_id] = (
                "failed",
                f"No execution command configured for holdout test '{entry.test_id}'.",
            )
            continue
        env_with_id = dict(env)
        env_with_id["LEITWERK_TEST_ID"] = entry.test_id
        try:
            proc = subprocess.run(
                argv,
                cwd=str(holdout_root),
                env=env_with_id,
                capture_output=True,
                text=True,
                check=False,
            )
        except OSError as exc:
            outcomes[entry.test_id] = ("failed", f"Failed to execute holdout command: {exc}")
            continue

        combined = "\n".join(part for part in (proc.stderr, proc.stdout) if part).strip()
        if _looks_skipped(proc.returncode, combined):
            outcomes[entry.test_id] = ("skipped", combined or "Holdout test was skipped.")
        elif proc.returncode == 0:
            outcomes[entry.test_id] = ("passed", "Passed.")
        else:
            outcomes[entry.test_id] = (
                "failed",
                combined or f"Holdout test failed with exit code {proc.returncode}.",
            )
    return outcomes


def run_exit_gate(
    repo_root: Path,
    *,
    holdout_root: Path | None,
    milestone: str,
    out_dir: Path,
    raw_holdout_outcomes: dict[str, tuple[bool, str]] | None = None,
    allow_empty_manifest: bool = False,
    in_container_build: bool = False,
) -> GateResult:
    messages: list[str] = []
    report = validate_repo(repo_root)
    if not report.ok:
        return GateResult(gate="exit", ok=False, messages=report.errors)

    fit_report = run_fitness_checks(repo_root, run_commands=False)
    if not fit_report.ok:
        return GateResult(
            gate="exit",
            ok=False,
            messages=[v.format_line() for v in fit_report.violations],
        )

    ratchet_res = evaluate_ratchet(
        repo_root,
        {
            "factory_validate_errors": 0.0,
            BLIND_METRIC: float(len(blind_requirement_ids(repo_root))),
        },
    )
    if not ratchet_res.ok:
        return GateResult(gate="exit", ok=False, messages=ratchet_res.regressions)

    if holdout_root is None:
        return GateResult(
            gate="exit",
            ok=False,
            messages=["holdout_root is required for the release check."],
        )

    manifest_path = holdout_root / "manifest.yaml"
    if not manifest_path.is_file():
        return GateResult(
            gate="exit",
            ok=False,
            messages=[f"Holdout manifest missing: {manifest_path}"],
        )
    manifest = HoldoutManifest.model_validate(
        yaml.safe_load(manifest_path.read_text(encoding="utf-8")) or {}
    )
    if not manifest.tests and not allow_empty_manifest:
        return GateResult(
            gate="exit",
            ok=False,
            messages=[
                "Holdout manifest has no acceptance tests; product release is blocked. "
                "Add executed acceptance tests to holdout/main:manifest.yaml first."
            ],
        )

    commit_sha = _resolve_commit_sha(repo_root)
    artifact_rel = ""
    artifact_sha: str | None = None
    artifact_path: Path | None = None

    if (factory_state_dir(repo_root) / "config/implementation.toml").is_file():
        profile = load_implementation_profile(repo_root)
        if raw_holdout_outcomes is None and profile.commands.steps("build"):
            build_rep = run_implementation_checks(
                repo_root,
                stages=("build",),
                in_container=in_container_build,
            )
            if not build_rep.ok:
                return GateResult(
                    gate="exit",
                    ok=False,
                    messages=["Release candidate build failed before holdout execution."],
                )
        artifact_rel = profile.implementation.artifact.strip()
        if artifact_rel:
            artifact_path = repo_root / artifact_rel
            if raw_holdout_outcomes is None and not artifact_path.exists():
                return GateResult(
                    gate="exit",
                    ok=False,
                    messages=[f"Configured release artifact missing: {artifact_rel}"],
                )
            if artifact_path.is_file():
                artifact_sha = sha256_file(artifact_path)

    outcomes: dict[str, tuple[bool, str]] | dict[str, tuple[str, str]]
    if raw_holdout_outcomes is not None:
        outcomes = raw_holdout_outcomes
    elif manifest.tests:
        outcomes = execute_holdout_manifest(
            repo_root,
            holdout_root,
            manifest,
            artifact_path=artifact_path,
        )
    else:
        outcomes = {}

    feedback = filter_holdout_results(manifest, outcomes) if manifest.tests else []
    non_passing = [item for item in feedback if item.status != "passed"]
    if non_passing:
        messages.extend(
            f"Holdout {item.test_id} [{item.status}] ({','.join(item.req_ids)}): "
            f"{item.observed_behavior}"
            for item in non_passing
        )
        return GateResult(
            gate="exit",
            ok=False,
            messages=messages,
            holdout_feedback=feedback,
        )

    out_dir.mkdir(parents=True, exist_ok=True)
    evidence = {
        "milestone": milestone,
        "generated_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "candidate": {
            "commit_sha": commit_sha,
            "artifact": artifact_rel,
            "artifact_sha256": artifact_sha,
        },
        "validation_ok": True,
        "fitness_ok": True,
        "ratchet_ok": True,
        "expected_test_ids": [entry.test_id for entry in manifest.tests],
        "executed_count": len(feedback),
        "holdout_feedback": [item.model_dump(mode="json") for item in feedback],
    }
    (out_dir / "evidence.json").write_text(
        json.dumps(evidence, indent=2) + "\n",
        encoding="utf-8",
    )
    messages.append(
        f"Release check passed for candidate {commit_sha[:12]} "
        f"({len(feedback)}/{len(manifest.tests)} holdout tests passed); "
        f"evidence written to {out_dir / 'evidence.json'}."
    )
    return GateResult(gate="exit", ok=True, messages=messages, holdout_feedback=feedback)
