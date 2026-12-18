"""Check results Leitwerk gated on, written for a reviewer that cannot run anything itself.

The reviewer sandbox has no git, no GitHub, no Leitwerk and none of the project's tools, so
its prompt carries the outcome of the checks Leitwerk ran outside the sandbox. Without it the
review skill asks for test and lint evidence the reviewer has no way to find.

Only the static fitness scan and the container verify result are reported. Project commands run
on the host (fitness command checks) are left out: they lack the container toolchain and would
show failures the real gate does not have.
"""

from __future__ import annotations

from leitwerk.fitness import FitnessReport
from leitwerk.localverify import LocalVerifyResult

HEADING = "Deterministic checks Leitwerk ran on this commit"


def format_check_evidence(
    fitness: FitnessReport | None,
    verify: LocalVerifyResult | None,
    *,
    extra: tuple[str, ...] = (),
) -> str:
    """The prompt block with one line per check. `None` means the check did not run."""
    lines = [
        f"{HEADING} (outside your sandbox). Treat these results as the test, lint "
        "and build evidence. You cannot rerun them and need not ask for more:"
    ]
    if fitness is None:
        lines.append("- Fitness and secret scan: not run.")
    elif fitness.ok:
        lines.append(
            f"- Fitness and secret scan: passed ({fitness.checked_files} files checked, "
            "no violations)."
        )
    else:
        lines.append("- Fitness and secret scan: FAILED:")
        lines.extend(f"  - {ln}" for ln in fitness.format_feedback().splitlines())
    if verify is None:
        lines.append("- Project checks (setup, lint, build, unit and component tests): not run.")
    elif verify.status == "passed":
        lines.append(
            "- Project checks (setup, lint, build, unit and component tests): passed, "
            f"{verify.detail}."
        )
    elif verify.status == "skipped":
        lines.append(
            f"- Project checks (setup, lint, build, unit and component tests): {verify.detail}. "
            "No result exists, so do not ask for one."
        )
    else:
        lines.append(
            "- Project checks (setup, lint, build, unit and component tests): "
            f"{verify.status.upper()}, {verify.detail}."
        )
        if verify.excerpt:
            lines.append("  Output excerpt:")
            lines.extend(f"    {ln}" for ln in verify.excerpt.splitlines()[-40:])
    lines.extend(f"- {item}" for item in extra)
    return "\n".join(lines)
