"""Per-workstation ownership mode for ticket execution."""

import os
from pathlib import Path

from leitwerk.config import factory_state_dir
from leitwerk.modelprofile import load_local, write_local

WORK_MODES = ("individual", "all")


def get_work_mode(repo_root: Path) -> str:
    """Return the configured work mode. Individual mode is the safe default."""
    value = os.environ.get("LEITWERK_WORK_MODE") or load_local(factory_state_dir(repo_root)).get(
        "work_mode", "individual"
    )
    if value not in WORK_MODES:
        raise ValueError(
            f"{factory_state_dir(repo_root) / 'local.toml'}: `work_mode` must be "
            "'individual' or 'all'."
        )
    return value


def set_work_mode(repo_root: Path, mode: str) -> str:
    """Persist work mode in the uncommitted workstation settings."""
    if mode not in WORK_MODES:
        raise ValueError("work mode must be 'individual' or 'all'.")
    write_local(factory_state_dir(repo_root), work_mode=mode)
    return mode
