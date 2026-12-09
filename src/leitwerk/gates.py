from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import yaml

from leitwerk.models import BaselineLock, HoldoutFeedback, HoldoutManifest
from leitwerk.ratchet import evaluate_ratchet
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
    report = validate_repo(repo_root)
    if not report.ok:
        return GateResult(gate="entry", ok=False, messages=report.errors)

    spec_md = repo_root / "specs/spec.md"
    if has_open_questions(spec_md):
        return GateResult(
            gate="entry",
            ok=False,
            messages=["specs/spec.md still has open questions; cannot freeze baseline."],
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
    )
    lock_path = specs_dir / "baseline.lock.json"
    lock_path.write_text(
        json.dumps(lock.model_dump(mode="json"), indent=2) + "\n",
        encoding="utf-8",
    )
    return GateResult(
        gate="entry",
        ok=True,
        messages=[f"Baseline '{baseline_name}' frozen ({len(file_hashes)} files hashed)."],
    )


def run_ticket_gate(repo_root: Path) -> GateResult:
    lock_path = repo_root / "specs/baseline.lock.json"
    if not lock_path.is_file():
        return GateResult(
            gate="ticket",
            ok=False,
            messages=["specs/baseline.lock.json missing; pass Gate 1 (entry gate) first."],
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
    return GateResult(gate="ticket", ok=True, messages=["Ticket gate passed: baseline intact."])


def filter_holdout_results(
    manifest: HoldoutManifest,
    raw_outcomes: dict[str, tuple[bool, str]],
) -> list[HoldoutFeedback]:
    feedback: list[HoldoutFeedback] = []
    for entry in manifest.tests:
        passed, observed = raw_outcomes.get(
            entry.test_id,
            (False, "Test did not run at Exit Gate."),
        )
        # Emit only the first sanitized behavior line so holdout source never leaks.
        sanitized = observed.splitlines()[0][:240] if observed else ""
        feedback.append(
            HoldoutFeedback(
                test_id=entry.test_id,
                req_ids=entry.req_ids,
                status="passed" if passed else "failed",
                observed_behavior="Passed." if passed else sanitized,
            )
        )
    return feedback


def run_exit_gate(
    repo_root: Path,
    *,
    holdout_root: Path | None,
    milestone: str,
    out_dir: Path,
    raw_holdout_outcomes: dict[str, tuple[bool, str]] | None = None,
) -> GateResult:
    messages: list[str] = []
    report = validate_repo(repo_root)
    if not report.ok:
        return GateResult(gate="exit", ok=False, messages=report.errors)

    ratchet_res = evaluate_ratchet(repo_root, {"factory_validate_errors": 0.0})
    if not ratchet_res.ok:
        return GateResult(gate="exit", ok=False, messages=ratchet_res.regressions)

    feedback: list[HoldoutFeedback] = []
    if holdout_root is not None:
        manifest_path = holdout_root / "manifest.yaml"
        if not manifest_path.is_file():
            return GateResult(
                gate="exit",
                ok=False,
                messages=[f"Holdout manifest missing: {manifest_path}"],
            )
        manifest = HoldoutManifest.model_validate(
            yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
        )
        if manifest.tests:
            feedback = filter_holdout_results(manifest, raw_holdout_outcomes or {})
            failed = [item for item in feedback if item.status == "failed"]
            if failed:
                messages.extend(
                    f"Holdout {item.test_id} ({','.join(item.req_ids)}): {item.observed_behavior}"
                    for item in failed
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
        "validation_ok": True,
        "ratchet_ok": True,
        "holdout_feedback": [item.model_dump(mode="json") for item in feedback],
    }
    (out_dir / "evidence.json").write_text(
        json.dumps(evidence, indent=2) + "\n",
        encoding="utf-8",
    )
    messages.append(f"Exit gate passed; evidence written to {out_dir / 'evidence.json'}.")
    return GateResult(gate="exit", ok=True, messages=messages, holdout_feedback=feedback)
