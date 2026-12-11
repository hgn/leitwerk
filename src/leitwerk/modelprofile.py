"""Model profiles: who runs which role, chosen per workstation, defined in the project.

`.leitwerk/config/model-profiles.toml` (committed) holds named profiles. A profile overlays
adapter, model and effort of roles on top of roles.toml. Timeouts, skills, mounts and
independence pairs always stay in roles.toml. The selection is workstation specific:
`.leitwerk/local.toml` (not committed) holds `model_profile` and optionally `auto_fallback`.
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

from leitwerk.models import RoleModelConfig, RolesConfig

ENV_VAR = "LEITWERK_MODEL_PROFILE"
ADAPTERS = ("agy", "claude", "codex")
LOCAL_FILE = "local.toml"
GITIGNORE_LINE = ".leitwerk/local.toml"
_PROFILE_KEYS = {"inherits", "fallback"}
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


def profile_entries(data: dict[str, Any], name: str) -> dict[str, dict[str, Any]]:
    """Role entries of a profile after `inherits`; a child entry replaces the parent's."""
    profiles = data.get("profiles", {})
    chain: list[str] = []
    current: str | None = name
    while current is not None:
        if current in chain:
            cycle = " -> ".join([*chain, current])
            raise ModelProfileError(f"model profiles inherit in a cycle: {cycle}")
        if current not in profiles:
            if not chain:
                known = ", ".join(sorted(profiles)) or "none"
                raise ModelProfileError(f"unknown model profile '{name}'. Known: {known}.")
            raise ModelProfileError(f"model profile '{chain[-1]}' inherits unknown '{current}'.")
        chain.append(current)
        parent = profiles[current].get("inherits")
        current = str(parent) if parent is not None else None
    entries: dict[str, dict[str, Any]] = {}
    for profile_name in reversed(chain):
        for key, value in profiles[profile_name].items():
            if key in _PROFILE_KEYS:
                continue
            if not isinstance(value, dict):
                raise ModelProfileError(f"model profile '{profile_name}': `{key}` is not a role.")
            entries[key] = value
    return entries


def _entry_role(
    profile: str, role: str, entry: dict[str, Any], base: RoleModelConfig
) -> RoleModelConfig:
    where = f"model profile '{profile}', role '{role}'"
    unknown = sorted(set(entry) - _ENTRY_KEYS)
    if unknown:
        raise ModelProfileError(f"{where}: unknown key {', '.join(unknown)}.")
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
                "effort": entry.get("effort", base.effort),
                "timeout_seconds": base.timeout_seconds,
            }
        )
    except ValidationError as exc:
        detail = "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors())
        raise ModelProfileError(f"{where}: {detail}") from None


def effective_roles_config(project: RolesConfig, data: dict[str, Any], name: str) -> RolesConfig:
    """Project roles overlaid by the profile; refuses a result that breaks independence."""
    roles = dict(project.roles)
    for role, entry in sorted(profile_entries(data, name).items()):
        if role not in roles:
            known = ", ".join(sorted(roles))
            raise ModelProfileError(
                f"model profile '{name}' names unknown role '{role}'. Known: {known}."
            )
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
    for name, body in sorted(profiles.items()):
        fallback = body.get("fallback") if isinstance(body, dict) else None
        if fallback is not None and fallback not in profiles:
            errors.append(f"model profile '{name}': fallback '{fallback}' does not exist.")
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
    write_local(state_dir, model_profile=name)


def list_profiles(data: dict[str, Any]) -> list[tuple[str, str]]:
    """(name, one line summary) per profile, sorted by name."""
    rows: list[tuple[str, str]] = []
    for name, body in sorted(data.get("profiles", {}).items()):
        try:
            entries = profile_entries(data, name)
        except ModelProfileError as exc:
            rows.append((name, f"invalid: {exc}"))
            continue
        counts: dict[str, int] = {}
        for entry in entries.values():
            adapter = str(entry.get("adapter", "?"))
            counts[adapter] = counts.get(adapter, 0) + 1
        mix = ", ".join(f"{adapter} {n}" for adapter, n in sorted(counts.items()))
        extras = [f"{key} {body[key]}" for key in ("inherits", "fallback") if key in body]
        tail = f"; {'; '.join(extras)}" if extras else ""
        rows.append((name, f"{len(entries)} roles ({mix}){tail}"))
    return rows


def quota_next_step(state_dir: Path, adapter: str) -> str | None:
    """Hint for a run paused on quota: the fallback profile of the active one, if it has any."""
    try:
        active = active_profile(state_dir)
        if active is None:
            return None
        body = load_profiles(state_dir).get("profiles", {}).get(active.name, {})
    except ModelProfileError:
        return None
    fallback = body.get("fallback")
    if not fallback:
        return None
    who = f" for {adapter}" if adapter else ""
    return f"Quota reached{who}. Switch with: leitwerk model-profile {fallback}"


def auto_fallback_target(state_dir: Path) -> tuple[str, str] | None:
    """(active, fallback) when local.toml allows an automatic switch, else None.

    An environment override is never rewritten: the user chose it for one shell.
    """
    try:
        active = active_profile(state_dir)
        if active is None or active.source != "local":
            return None
        local = load_local(state_dir)
        profiles = load_profiles(state_dir).get("profiles", {})
    except ModelProfileError:
        return None
    fallback = profiles.get(active.name, {}).get("fallback")
    if local.get("auto_fallback") is True and fallback:
        return active.name, str(fallback)
    return None
