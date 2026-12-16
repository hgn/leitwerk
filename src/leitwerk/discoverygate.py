"""What the entry gate asks of discovery: the origin tree hash and the phase-dependent checks."""

from __future__ import annotations

import os
import subprocess
import tempfile
from pathlib import Path

import yaml

from leitwerk.discovery import (
    DISCOVERY_DIR,
    count_open_markers,
    hotspots_touching,
    load_event_model,
)
from leitwerk.models import HlrFile, ProjectPhase, RequirementsFile


def _git(
    root: Path, *args: str, env: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, text=True, check=False, env=env
    )


def discovery_tree(root: Path) -> str | None:
    """Git tree hash of the working copy of discovery/, or None without a repository or files.

    A scratch index keeps the real index untouched, so the hash also covers edits that are not
    staged yet. Git picks sha1 or sha256 from the repository, so the hash fits either kind.
    """
    if not (root / DISCOVERY_DIR).is_dir():
        return None
    with tempfile.TemporaryDirectory(prefix="leitwerk-tree-") as tmp:
        env = {**os.environ, "GIT_INDEX_FILE": str(Path(tmp) / "index")}
        if _git(root, "add", "-A", "--", DISCOVERY_DIR, env=env).returncode != 0:
            return None
        done = _git(root, "write-tree", f"--prefix={DISCOVERY_DIR}/", env=env)
    return done.stdout.strip() if done.returncode == 0 and done.stdout.strip() else None


def previous_hlr_ids(root: Path) -> set[str]:
    """HLR IDs of the last committed baseline; empty when there is none, so all are new."""
    lock = "specs/baseline.lock.json"
    if not (root / lock).is_file():
        return set()
    commit = _git(root, "log", "-1", "--format=%H", "--", lock).stdout.strip()
    if not commit:
        return set()
    shown = _git(root, "show", f"{commit}:specs/hlr.yaml")
    if shown.returncode != 0:
        return set()
    try:
        data = yaml.safe_load(shown.stdout) or {}
        return {item.id for item in HlrFile.model_validate(data).hlr}
    except (yaml.YAMLError, ValueError):
        return set()


def discovery_findings(root: Path, hlr_file: HlrFile, req_file: RequirementsFile) -> list[str]:
    """Open points in discovery. The entry gate reports them as warnings or errors."""
    findings: list[str] = []
    vision = root / DISCOVERY_DIR / "vision.md"
    if vision.is_file():
        markers = count_open_markers(vision.read_text(encoding="utf-8"))
        if markers:
            findings.append(f"discovery/vision.md still has {markers} [OPEN] marker(s)")
    model = load_event_model(root)
    if model is not None:
        for hlr_id, spots in sorted(hotspots_touching(model, hlr_file, req_file).items()):
            findings.append(f"{hlr_id} is touched by open hotspot(s) {', '.join(spots)}")
    old = previous_hlr_ids(root)
    findings.extend(
        f"{hlr.id} is new in this baseline and has no `source`"
        for hlr in hlr_file.hlr
        if hlr.id not in old and not hlr.source
    )
    return findings


def entry_findings(root: Path, phase: ProjectPhase) -> tuple[list[str], list[str]]:
    """(errors, warnings): the same findings are warnings in pilot and errors in maintain."""
    try:
        hlr_file = HlrFile.model_validate(
            yaml.safe_load((root / "specs/hlr.yaml").read_text(encoding="utf-8")) or {}
        )
        req_file = RequirementsFile.model_validate(
            yaml.safe_load((root / "specs/requirements.yaml").read_text(encoding="utf-8")) or {}
        )
    except (OSError, yaml.YAMLError, ValueError):
        return [], []  # validate_repo reports unreadable specs before this runs
    findings = discovery_findings(root, hlr_file, req_file)
    return (findings, []) if phase == "maintain" else ([], findings)
