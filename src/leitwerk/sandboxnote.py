"""The facts about the sandbox that a ticket role needs in its prompt.

Roles used to look for the issue on disk, ask for tools the sandbox does not have and halt
with "Leitwerk is unavailable". The note says up front what exists and where the inputs are.
"""

from __future__ import annotations

from pathlib import Path

from leitwerk.implementation import CI_STAGES, collect_implementation_steps
from leitwerk.models import RoleCard

# Roles that work on a ticket. The others (discovery, specs) run `leitwerk` on purpose.
TICKET_ROLES = frozenset({"planner", "implementer", "reviewer", "component-test-author"})


def sandbox_note(root: Path, card: RoleCard) -> str:
    """Empty for roles outside a ticket run."""
    if card.role not in TICKET_ROLES:
        return ""
    readable = ", ".join(sorted({*card.mount_ro, *card.mount_rw} - {"holdout"}))
    writable = ", ".join(sorted(card.mount_rw)) or "nothing"
    note = (
        f"Sandbox facts: your workspace holds only {readable} (plus .agents and AGENTS.md). "
        f"You can write to: {writable}. There is no git history, no GitHub access, no "
        "`leitwerk` command, and no other project files such as a Makefile or tools/. Do not "
        "run `leitwerk`, `git` or `gh`, and do not search the disk for the issue. The ticket "
        "text and every other input are in this prompt. Leitwerk runs the fitness gate and the "
        "project checks itself, outside your sandbox, and sends you the failures. Never halt "
        "only because a command from the project docs is missing here."
    )
    if card.role == "implementer":
        try:
            steps = collect_implementation_steps(root, CI_STAGES)
        except (OSError, ValueError):
            steps = []
        if steps:
            listed = "; ".join(f"[{stage}] {' '.join(argv)}" for stage, argv in steps)
            note += (
                " Project check commands Leitwerk runs after you (run those that work in your "
                f"sandbox first): {listed}"
            )
    return note
