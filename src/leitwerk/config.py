from __future__ import annotations

import json
import re
import tomllib
from pathlib import Path
from typing import Any

import yaml

from leitwerk.modelprofile import apply_active_profile
from leitwerk.models import (
    BudgetsConfig,
    FitnessConfig,
    ImplementationCache,
    ImplementationProfile,
    ImplementationRuntime,
    RatchetBaseline,
    RoleCard,
    RoleModelConfig,
    RolesConfig,
)


def factory_state_dir(repo_root: Path) -> Path:
    """Return project state dir ('.leitwerk' preferred, legacy 'factory' fallback)."""
    leitwerk_dir = repo_root / ".leitwerk"
    if (leitwerk_dir / "config").is_dir():
        return leitwerk_dir
    legacy_dir = repo_root / "factory"
    if (legacy_dir / "config").is_dir():
        return legacy_dir
    return leitwerk_dir


def find_repo_root(start: Path | None = None) -> Path:
    current = (start or Path.cwd()).resolve()
    for candidate in (current, *current.parents):
        has_agents = (candidate / "AGENTS.md").is_file()
        has_state = (candidate / ".leitwerk").is_dir() or (candidate / "factory").is_dir()
        if has_agents and has_state:
            return candidate
    msg = f"No Leitwerk project root found above {current}."
    raise FileNotFoundError(msg)


def parse_yaml_frontmatter(path: Path) -> tuple[dict[str, Any], str]:
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        msg = f"{path}: missing YAML frontmatter ('---')."
        raise ValueError(msg)
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            raw_yaml = "\n".join(lines[1:idx])
            body = "\n".join(lines[idx + 1 :])
            data = yaml.safe_load(raw_yaml) or {}
            if not isinstance(data, dict):
                msg = f"{path}: frontmatter must be a YAML mapping."
                raise ValueError(msg)
            return data, body
    msg = f"{path}: unclosed YAML frontmatter."
    raise ValueError(msg)


def load_project_roles_config(repo_root: Path) -> RolesConfig:
    """roles.toml of the project, without the model profile of the user."""
    path = factory_state_dir(repo_root) / "config/roles.toml"
    raw = tomllib.loads(path.read_text(encoding="utf-8"))
    pairs_raw = raw.get("independence", {}).get("distinct_pairs", [])
    pairs: list[tuple[str, str]] = [(str(a), str(b)) for a, b in pairs_raw]
    roles_raw = raw.get("roles", {})
    roles = {name: RoleModelConfig.model_validate(cfg) for name, cfg in roles_raw.items()}
    return RolesConfig(distinct_pairs=pairs, roles=roles)


def load_roles_config(repo_root: Path) -> RolesConfig:
    """Effective role config: the project roles.toml overlaid by the active model profile."""
    return apply_active_profile(factory_state_dir(repo_root), load_project_roles_config(repo_root))


def load_budgets_config(repo_root: Path) -> BudgetsConfig:
    path = factory_state_dir(repo_root) / "config/budgets.toml"
    raw = tomllib.loads(path.read_text(encoding="utf-8"))
    return BudgetsConfig.model_validate(raw)


def load_implementation_profile(repo_root: Path) -> ImplementationProfile:
    path = factory_state_dir(repo_root) / "config/implementation.toml"
    raw = tomllib.loads(path.read_text(encoding="utf-8"))
    return ImplementationProfile.model_validate(raw)


def load_cache_runtime(repo_root: Path) -> tuple[ImplementationCache, ImplementationRuntime]:
    """The `[cache]` and `[runtime]` tables; both are empty without implementation.toml."""
    if not (factory_state_dir(repo_root) / "config/implementation.toml").is_file():
        return ImplementationCache(), ImplementationRuntime()
    profile = load_implementation_profile(repo_root)
    return profile.cache, profile.runtime


def load_fitness_config(repo_root: Path) -> FitnessConfig:
    path = factory_state_dir(repo_root) / "config/fitness.toml"
    if not path.is_file():
        return FitnessConfig()
    raw = tomllib.loads(path.read_text(encoding="utf-8"))
    return FitnessConfig.model_validate(raw)


def load_ratchet_baseline(repo_root: Path) -> RatchetBaseline:
    path = factory_state_dir(repo_root) / "config/ratchet.json"
    raw = json.loads(path.read_text(encoding="utf-8"))
    return RatchetBaseline.model_validate(raw)


def save_ratchet_baseline(repo_root: Path, baseline: RatchetBaseline) -> None:
    path = factory_state_dir(repo_root) / "config/ratchet.json"
    path.write_text(
        json.dumps(baseline.model_dump(mode="json"), indent=2) + "\n",
        encoding="utf-8",
    )


def load_role_cards(repo_root: Path) -> dict[str, RoleCard]:
    cards: dict[str, RoleCard] = {}
    roles_dir = repo_root / ".agents/roles"
    for md in sorted(roles_dir.glob("*.md")):
        frontmatter, _ = parse_yaml_frontmatter(md)
        card = RoleCard.model_validate(frontmatter)
        if card.role != md.stem:
            msg = f"{md}: role '{card.role}' does not match filename '{md.stem}'."
            raise ValueError(msg)
        cards[card.role] = card
    return cards


def project_name(repo_root: Path) -> str:
    """Name from .leitwerk/version.toml; the directory name is wrong in temp worktrees."""
    path = repo_root / ".leitwerk/version.toml"
    try:
        name = str(tomllib.loads(path.read_text(encoding="utf-8")).get("project_name", ""))
    except (OSError, tomllib.TOMLDecodeError):
        name = ""
    return name or repo_root.resolve().name


USAGE_TABLE = (
    "[usage]\n"
    "# Dashboard: show runs of the last N days per task; older runs become one summary row.\n"
    "days = 30\n"
)
_USAGE_SECTION = re.compile(r"^\[usage\][ \t]*$", flags=re.M)


def ensure_usage_table(repo_root: Path) -> bool:
    """Append the [usage] table (default 30 days) when budgets.toml lacks it."""
    path = factory_state_dir(repo_root) / "config/budgets.toml"
    text = path.read_text(encoding="utf-8")
    if _USAGE_SECTION.search(text):
        return False
    if text and not text.endswith("\n"):
        text += "\n"
    sep = "\n" if text else ""
    path.write_text(f"{text}{sep}{USAGE_TABLE}", encoding="utf-8")
    return True


_LINE_LIMITS_SECTION = re.compile(r"^\[line_limits\][ \t]*\n.*?(?=^\[|\Z)", flags=re.M | re.S)
_AGENTS_MD_PROJECT = "agents_md_project"


def ensure_agents_md_project_key(repo_root: Path) -> bool:
    """Add `agents_md_project = 40` to [line_limits] when missing; other values stay as they are."""
    path = factory_state_dir(repo_root) / "config/budgets.toml"
    text = path.read_text(encoding="utf-8")
    section = _LINE_LIMITS_SECTION.search(text)
    if section is None or re.search(rf"^{_AGENTS_MD_PROJECT}\s*=", section.group(0), flags=re.M):
        return False
    body = section.group(0)
    content = body.rstrip("\n")
    separator = body[len(content) :][1:]  # blank lines before the next table
    path.write_text(
        f"{text[: section.start()]}{content}\n{_AGENTS_MD_PROJECT} = 40\n{separator}"
        f"{text[section.end() :]}",
        encoding="utf-8",
    )
    return True


_FAMILY_LINE = re.compile(r"^family[ \t]*=.*\n", flags=re.M)


def remove_family_keys(repo_root: Path) -> bool:
    """Drop the `family` keys that roles.toml carried until v0.11. Independence is per model."""
    path = factory_state_dir(repo_root) / "config/roles.toml"
    text = path.read_text(encoding="utf-8")
    cleaned = _FAMILY_LINE.sub("", text)
    if cleaned == text:
        return False
    path.write_text(cleaned, encoding="utf-8")
    return True


DISCOVERY_ROLES = (
    '\n[roles.discoverer]\nspec = "google:gemini-4-neon@xhigh/agy"\ntimeout_seconds = 600\n'
    '\n[roles.discovery-auditor]\nspec = "anthropic:claude-sonnet-5-6@high/claude"\n'
    "timeout_seconds = 600\n"
)
_PAIRS_END = re.compile(r"(distinct_pairs\s*=\s*\[.*?)(\n\])", flags=re.S)


def ensure_discovery_roles(repo_root: Path) -> bool:
    """Add the discoverer roles and their independence pair to a roles.toml that predates them."""
    path = factory_state_dir(repo_root) / "config/roles.toml"
    text = path.read_text(encoding="utf-8")
    if "[roles.discoverer]" in text:
        return False
    pair = '  ["discoverer", "discovery-auditor"],'
    if _PAIRS_END.search(text):
        text = _PAIRS_END.sub(lambda m: f"{m.group(1)}\n{pair}{m.group(2)}", text, count=1)
    else:
        text = f"[independence]\ndistinct_pairs = [\n{pair}\n]\n\n{text}"
    path.write_text(text.rstrip("\n") + "\n" + DISCOVERY_ROLES, encoding="utf-8")
    return True


RESEARCHER_ROLE = (
    '\n[roles.researcher]\nspec = "google:gemini-4-hydrogen@low/agy"\ntimeout_seconds = 450\n'
)


def ensure_researcher_role(repo_root: Path) -> bool:
    """Add the researcher role to a roles.toml that predates it. Profiles stay as they are."""
    path = factory_state_dir(repo_root) / "config/roles.toml"
    text = path.read_text(encoding="utf-8")
    if "[roles.researcher]" in text:
        return False
    path.write_text(text.rstrip("\n") + "\n" + RESEARCHER_ROLE, encoding="utf-8")
    return True
