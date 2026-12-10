from __future__ import annotations

import os
import subprocess
from pathlib import Path

from leitwerk.github import fetch_issue
from leitwerk.models import RoleCard
from leitwerk.podman import StagedWorkspace

REVIEW_DIR = ".review"
MAX_DIFF_BYTES = 400_000
_BASE_CANDIDATES = ("origin/main", "main")
_PATCH_ARGS = [
    "diff",
    "--no-color",
    "--no-ext-diff",
    "--no-renames",
    "--src-prefix=a/",
    "--dst-prefix=b/",
]
_PATHSPEC_BATCH = 500


def _git(root: Path, args: list[str], *, stdin: bytes | None = None) -> tuple[int, bytes]:
    proc = subprocess.run(
        ["git", "-C", str(root), "-c", "core.quotepath=off", "--literal-pathspecs", *args],
        input=stdin,
        capture_output=True,
        check=False,
        env={**os.environ, "LC_ALL": "C"},
    )
    return proc.returncode, proc.stdout


def _is_holdout(rel: str) -> bool:
    return rel == "holdout" or rel.startswith("holdout/")


def readable_paths(card: RoleCard) -> list[str]:
    """Mounted implementation paths of the role, never holdout (it is not part of the work tree)."""
    return [p for p in (*card.mount_ro, *card.mount_rw) if not _is_holdout(p)]


def review_base(root: Path) -> str | None:
    """Merge-base of HEAD with the PR base branch, or HEAD itself when no base branch exists."""
    code, _ = _git(root, ["rev-parse", "--verify", "-q", "HEAD"])
    if code != 0:
        return None
    for ref in _BASE_CANDIDATES:
        code, _ = _git(root, ["rev-parse", "--verify", "-q", ref])
        if code != 0:
            continue
        code, out = _git(root, ["merge-base", "HEAD", ref])
        if code == 0 and out.strip():
            return out.decode().strip()
    return "HEAD"


def _split_nul(raw: bytes) -> list[str]:
    return [p.decode("utf-8", errors="replace") for p in raw.split(b"\0") if p]


def collect_changes(
    root: Path, card: RoleCard, exclude_dirs: frozenset[str]
) -> tuple[str, list[str]]:
    """Return (unified diff, changed paths) of the work tree against the review base."""
    paths = readable_paths(card)
    base = review_base(root)
    if base is None or not paths:
        return "", []
    _, tracked_raw = _git(root, ["diff", "--name-only", "-z", "--no-renames", base, "--", *paths])
    _, untracked_raw = _git(
        root, ["ls-files", "--others", "--exclude-standard", "-z", "--", *paths]
    )
    tracked = _split_nul(tracked_raw)
    untracked = _split_nul(untracked_raw)

    def keep(rel: str) -> bool:
        return not _is_holdout(rel) and not any(part in exclude_dirs for part in Path(rel).parts)

    tracked = sorted(p for p in tracked if keep(p))
    untracked = sorted(p for p in untracked if keep(p) and p not in tracked)

    chunks: list[str] = []
    for start in range(0, len(tracked), _PATHSPEC_BATCH):
        batch = tracked[start : start + _PATHSPEC_BATCH]
        _, diff = _git(root, [*_PATCH_ARGS, base, "--", *batch])
        chunks.append(diff.decode("utf-8", errors="replace"))
    for rel in untracked:
        # --no-index exits 1 when the files differ, which is the expected case here.
        _, diff = _git(root, [*_PATCH_ARGS, "--no-index", "--", "/dev/null", rel])
        chunks.append(diff.decode("utf-8", errors="replace"))
        if sum(len(c) for c in chunks) > MAX_DIFF_BYTES:
            break
    return "".join(chunks), sorted({*tracked, *untracked})


def cap_diff(diff: str) -> str:
    data = diff.encode("utf-8")
    if len(data) <= MAX_DIFF_BYTES:
        return diff
    cut = data[:MAX_DIFF_BYTES].rsplit(b"\n", 1)[0].decode("utf-8", errors="ignore")
    return (
        f"{cut}\n\n[TRUNCATED: diff exceeds {MAX_DIFF_BYTES} bytes. "
        "Read the remaining changed files from changed-files.txt directly.]\n"
    )


def ticket_markdown(root: Path, issue: str | None, *, fetch: bool) -> str:
    if not issue:
        return (
            "# Ticket\n\nNo issue number was given for this review. "
            "The review prompt and the specs define the scope.\n"
        )
    if fetch:
        try:
            gh_issue = fetch_issue(root, issue)
        except (RuntimeError, OSError, ValueError, KeyError) as exc:
            reason = str(exc).strip().splitlines()[0] if str(exc).strip() else type(exc).__name__
            return (
                f"# Ticket #{issue}\n\nThe issue text could not be read on the host ({reason}). "
                "The review prompt and the specs define the scope.\n"
            )
        return f"# Ticket #{gh_issue.number}: {gh_issue.title}\n\n{gh_issue.body.strip()}\n"
    return f"# Ticket #{issue}\n\nThe issue text was not fetched for this run.\n"


def stage_review_context(
    root: Path,
    card: RoleCard,
    staged: StagedWorkspace,
    *,
    issue: str | None,
    fetch_ticket: bool = True,
) -> Path:
    """Write the host-built review context and mount it read-only at /workspace/.review."""
    diff, changed = collect_changes(root, card, staged.exclude_dirs)
    if not diff:
        diff = "# No changes against the review base were found in the readable paths.\n"
    out = staged.root / "review"
    out.mkdir(parents=True, exist_ok=True)
    (out / "diff.patch").write_text(cap_diff(diff), encoding="utf-8")
    (out / "changed-files.txt").write_text("".join(f"{p}\n" for p in changed), encoding="utf-8")
    (out / "ticket.md").write_text(
        ticket_markdown(root, issue, fetch=fetch_ticket), encoding="utf-8"
    )
    staged.ro_mounts.append((out, f"/workspace/{REVIEW_DIR}"))
    return out
