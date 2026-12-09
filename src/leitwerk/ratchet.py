from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from leitwerk.config import load_ratchet_baseline, save_ratchet_baseline


@dataclass(frozen=True)
class RatchetResult:
    ok: bool
    regressions: list[str]
    improvements: list[str]


def evaluate_ratchet(
    repo_root: Path,
    observed: dict[str, float],
    *,
    allow_override: bool = False,
) -> RatchetResult:
    baseline = load_ratchet_baseline(repo_root)
    regressions: list[str] = []
    improvements: list[str] = []

    for name, metric in baseline.metrics.items():
        if name not in observed:
            continue
        current = observed[name]
        target = metric.value
        if metric.direction == "higher_is_better":
            if current < target:
                regressions.append(f"{name}: {current} < baseline {target}")
            elif current > target:
                improvements.append(f"{name}: {target} -> {current}")
        else:
            if current > target:
                regressions.append(f"{name}: {current} > baseline {target}")
            elif current < target:
                improvements.append(f"{name}: {target} -> {current}")

    ok = len(regressions) == 0 or allow_override
    return RatchetResult(ok=ok, regressions=regressions, improvements=improvements)


def update_ratchet(
    repo_root: Path,
    observed: dict[str, float],
    *,
    allow_override: bool = False,
) -> RatchetResult:
    result = evaluate_ratchet(repo_root, observed, allow_override=allow_override)
    if not result.ok:
        return result

    baseline = load_ratchet_baseline(repo_root)
    changed = False
    for name, metric in baseline.metrics.items():
        if name not in observed:
            continue
        current = observed[name]
        is_better = (
            current > metric.value
            if metric.direction == "higher_is_better"
            else current < metric.value
        )
        if is_better or (allow_override and current != metric.value):
            metric.value = current
            changed = True

    if changed:
        baseline.updated_at = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        save_ratchet_baseline(repo_root, baseline)

    return result
