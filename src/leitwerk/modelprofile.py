"""Model profiles: who runs which role, chosen per workstation, defined in the project.

`.leitwerk/config/model-profiles.toml` (committed) holds named profiles. A profile row is one
model spec (`maker:model@effort/harness`) per role; the older `{adapter, model, effort}` inline
tables are still read and converted. A profile overlays the model of roles in a complete
profile. Timeouts, skills, mounts and independence pairs always stay in roles.toml. The
selection is workstation specific:
`.leitwerk/local.toml` (not committed) holds `model_profile`.
`LEITWERK_MODEL_PROFILE` overrides the selection for one shell.

All functions take the project state dir (`.leitwerk`).
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from leitwerk import modelspec
from leitwerk.models import RoleModelConfig, RolesConfig

ENV_VAR = "LEITWERK_MODEL_PROFILE"
ADAPTERS = ("agy", "claude", "codex")
LOCAL_FILE = "local.toml"
GITIGNORE_LINE = ".leitwerk/local.toml"
_ENTRY_KEYS = {"adapter", "model", "effort"}


class ModelProfileError(ValueError):
    """A model profile is unknown, malformed or breaks role independence."""


@dataclass(frozen=True)
class ActiveProfile:
    name: str
    source: str  # "env" or "local"


def profiles_path(state_dir: Path) -> Path:
    return state_dir / "config/model-profiles.toml"


def local_path(state_dir: Path) -> Path:
    return state_dir / LOCAL_FILE


def _read_toml(path: Path) -> dict[str, Any]:
    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        raise ModelProfileError(f"{path}: invalid TOML ({exc})") from None


def load_profiles(state_dir: Path) -> dict[str, Any]:
    path = profiles_path(state_dir)
    if not path.is_file():
        raise ModelProfileError(f"{path} is missing. Run `leitwerk upgrade` to create it.")
    return _read_toml(path)


def load_local(state_dir: Path) -> dict[str, Any]:
    path = local_path(state_dir)
    return _read_toml(path) if path.is_file() else {}


def active_profile(state_dir: Path) -> ActiveProfile | None:
    """Environment beats local.toml; no name means: use roles.toml as is."""
    env = os.environ.get(ENV_VAR, "").strip()
    if env:
        return ActiveProfile(env, "env")
    name = load_local(state_dir).get("model_profile")
    if name is None or name == "":
        return None
    if not isinstance(name, str):
        raise ModelProfileError(f"{local_path(state_dir)}: `model_profile` must be a name.")
    return ActiveProfile(name, "local")


def active_profile_name(state_dir: Path) -> str:
    """Name for headers and metrics. Empty when none is active or the files are unreadable."""
    try:
        active = active_profile(state_dir)
    except ModelProfileError:
        return ""
    return active.name if active else ""


def subprocess_env(state_dir: Path) -> dict[str, str]:
    """Environment for a leitwerk child that runs in a worktree or temp copy.

    local.toml is not committed, so such a child cannot see it. The parent resolves the
    active profile and hands it over by name, so the child runs exactly what the header shows.
    """
    env = dict(os.environ)
    name = active_profile_name(state_dir)
    if name:
        env[ENV_VAR] = name
    return env


def header_tag(state_dir: Path) -> str:
    name = active_profile_name(state_dir)
    return f" [model-profile: {name}]" if name else ""


def profile_entries(data: dict[str, Any], name: str) -> dict[str, str | dict[str, Any]]:
    """Role entries of a profile. Every profile defines its own complete role set."""
    profiles = data.get("profiles", {})
    if not isinstance(profiles, dict):
        raise ModelProfileError("model-profiles.toml: `profiles` must be a table of profiles.")
    if name not in profiles:
        known = ", ".join(sorted(profiles)) or "none"
        raise ModelProfileError(f"unknown model profile '{name}'. Known: {known}.")
    body = profiles[name]
    if not isinstance(body, dict):
        raise ModelProfileError(f"model profile '{name}' must be a table of role assignments.")
    entries: dict[str, str | dict[str, Any]] = {}
    for role, value in body.items():
        if role in {"inherits", "fallback"}:
            raise ModelProfileError(
                f"model profile '{name}': `{role}` is no longer supported; define every project "
                "role directly in this profile."
            )
        if not isinstance(value, str | dict):
            raise ModelProfileError(
                f"model profile '{name}': `{role}` is not a role assignment. "
                f"Write it as a model spec string ({modelspec.FORM})."
            )
        entries[role] = value
    return entries


def _entry_role(
    profile: str, role: str, entry: str | dict[str, Any], base: RoleModelConfig
) -> RoleModelConfig:
    where = f"model profile '{profile}', role '{role}'"
    if isinstance(entry, str):
        try:
            spec = modelspec.parse(entry)
        except modelspec.ModelSpecError as exc:
            raise ModelProfileError(f"{where}: {exc}") from None
        return RoleModelConfig.model_validate(
            {"spec": str(spec), "timeout_seconds": base.timeout_seconds}
        )
    unknown = sorted(set(entry) - _ENTRY_KEYS)
    if unknown:
        raise ModelProfileError(f"{where}: unknown key {', '.join(unknown)}.")
    missing = sorted(_ENTRY_KEYS - set(entry))
    if missing:
        raise ModelProfileError(
            f"{where}: missing {', '.join(missing)}. Add adapter, model, and effort explicitly."
        )
    adapter = entry.get("adapter")
    if adapter not in ADAPTERS:
        raise ModelProfileError(
            f"{where}: unknown adapter {adapter!r}. Known: {', '.join(ADAPTERS)}."
        )
    if "model" not in entry:
        raise ModelProfileError(f"{where}: `model` is missing.")
    try:
        return RoleModelConfig.model_validate(
            {
                "adapter": adapter,
                "model": entry["model"],
                "effort": entry["effort"],
                "timeout_seconds": base.timeout_seconds,
            }
        )
    except ValidationError as exc:
        detail = "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors())
        raise ModelProfileError(f"{where}: {detail}") from None


def _entry_spec(entry: str | dict[str, Any]) -> str:
    """Canonical spec of a profile row in either form; the raw text when it is invalid."""
    try:
        if isinstance(entry, str):
            return str(modelspec.parse(entry))
        return str(
            modelspec.from_legacy(
                str(entry.get("adapter", "")),
                str(entry.get("model", "")),
                str(entry.get("effort", "")),
            )
        )
    except modelspec.ModelSpecError:
        return str(entry)


def legacy_files(state_dir: Path) -> list[Path]:
    """Config files of the project that still use the old adapter, model, effort form."""
    found = []
    for rel in ("config/model-profiles.toml", "config/roles.toml"):
        path = state_dir / rel
        if path.is_file() and modelspec.uses_legacy_form(path.read_text(encoding="utf-8")):
            found.append(path)
    return found


def migrate_files(state_dir: Path) -> list[Path]:
    """Rewrite old-form model-profiles.toml and roles.toml to spec strings. Returns changed."""
    changed = []
    for path in legacy_files(state_dir):
        text = path.read_text(encoding="utf-8")
        migrated = modelspec.migrate_profiles_text(modelspec.migrate_roles_text(text))
        path.write_text(migrated, encoding="utf-8")
        changed.append(path)
    return changed


# Roles added after profiles were first written. A profile without them keeps the roles.toml
# model, so an upgrade never makes an older profile file invalid.
OPTIONAL_PROFILE_ROLES: frozenset[str] = frozenset(
    {"researcher", "discoverer", "discovery-auditor"}
)


def effective_roles_config(project: RolesConfig, data: dict[str, Any], name: str) -> RolesConfig:
    """Apply a complete profile; refuses missing roles or broken independence."""
    roles = dict(project.roles)
    entries = profile_entries(data, name)
    unknown = sorted(set(entries) - set(roles))
    if unknown:
        known = ", ".join(sorted(roles))
        raise ModelProfileError(
            f"model profile '{name}' names unknown role '{unknown[0]}'. Known: {known}. Remove "
            "unknown assignments and define each listed project role once."
        )
    missing = sorted(set(roles) - set(entries) - OPTIONAL_PROFILE_ROLES)
    if missing:
        names = ", ".join(missing)
        raise ModelProfileError(
            f"model profile '{name}' is missing roles: {names}. Add every listed role to "
            f"[profiles.{name}] in .leitwerk/config/model-profiles.toml."
        )
    for role, entry in sorted(entries.items()):
        roles[role] = _entry_role(name, role, entry, roles[role])
    result = RolesConfig(distinct_pairs=project.distinct_pairs, roles=roles)
    errors = result.independence_errors()
    if errors:
        raise ModelProfileError(f"model profile '{name}' breaks independence: {'; '.join(errors)}")
    return result


def profile_file_errors(project: RolesConfig, data: dict[str, Any]) -> list[str]:
    """Every profile of the file must be valid on its own, active or not (for `validate`)."""
    errors: list[str] = []
    profiles = data.get("profiles", {})
    for key in data:
        if key != "profiles":
            errors.append(f"model-profiles.toml: unknown top-level key `{key}`.")
    if not isinstance(profiles, dict):
        errors.append("model-profiles.toml: `profiles` must be a table of profiles.")
        return errors
    for name, _body in sorted(profiles.items()):
        try:
            effective_roles_config(project, data, name)
        except ModelProfileError as exc:
            errors.append(str(exc))
    return errors


def apply_active_profile(state_dir: Path, project: RolesConfig) -> RolesConfig:
    active = active_profile(state_dir)
    if active is None:
        return project
    return effective_roles_config(project, load_profiles(state_dir), active.name)


def write_local(state_dir: Path, **values: Any) -> None:
    """Set keys of local.toml; a value of None removes the key. An empty file is deleted."""
    data = load_local(state_dir)
    for key, value in values.items():
        if value is None:
            data.pop(key, None)
        else:
            data[key] = value
    path = local_path(state_dir)
    if not data:
        path.unlink(missing_ok=True)
        return
    lines = ["# Workstation settings of Leitwerk. Not committed.\n"]
    for key, value in sorted(data.items()):
        rendered = "true" if value is True else "false" if value is False else f'"{value}"'
        lines.append(f"{key} = {rendered}\n")
    path.write_text("".join(lines), encoding="utf-8")


def select_profile(state_dir: Path, project: RolesConfig, name: str | None) -> None:
    """Make `name` the selection of this workstation (None clears it). It is checked first."""
    if name is not None:
        effective_roles_config(project, load_profiles(state_dir), name)
    # Remove a legacy opt-in; profile switching is always a human choice now.
    write_local(state_dir, auto_fallback=None, model_profile=name)


def list_profiles(data: dict[str, Any]) -> list[tuple[str, str]]:
    """(name, one line summary) per profile, sorted by name."""
    rows: list[tuple[str, str]] = []
    for name, _body in sorted(data.get("profiles", {}).items()):
        try:
            entries = profile_entries(data, name)
        except ModelProfileError as exc:
            rows.append((name, f"invalid: {exc}"))
            continue
        specs = sorted({_entry_spec(entry) for entry in entries.values()})
        rows.append((name, f"{len(entries)} roles\n" + "\n".join(f"      {s}" for s in specs)))
    return rows
