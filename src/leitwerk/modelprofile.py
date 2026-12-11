"""Per-user model profiles: who runs which role is a choice of the user, not of the repo.

The user file `$XDG_CONFIG_HOME/leitwerk/model-profiles.toml` holds named profiles and the
active one. A profile overlays adapter, model and effort of roles on top of the project
roles.toml. Timeouts, skills, mounts and independence pairs always stay with the project.
"""

from __future__ import annotations

import json
import os
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from leitwerk.models import RoleModelConfig, RolesConfig

ENV_VAR = "LEITWERK_MODEL_PROFILE"
ADAPTERS = ("agy", "claude", "codex")
_PROFILE_KEYS = {"inherits", "fallback"}
_ENTRY_KEYS = {"adapter", "model", "effort"}
_BUILTIN = Path(__file__).resolve().parent / "templates/user/model-profiles.toml"
_ACTIVE_VALUE = re.compile(r'^(active[ \t]*=[ \t]*)"[^"\n]*"', flags=re.M)
_ACTIVE_LINE = re.compile(r"^active[ \t]*=.*\n\n?", flags=re.M)
_FIRST_TABLE = re.compile(r"^\[", flags=re.M)


class ModelProfileError(ValueError):
    """A model profile is unknown, malformed or breaks role independence."""


@dataclass(frozen=True)
class ActiveProfile:
    name: str
    source: str  # "env" or "file"


def user_file_path() -> Path:
    xdg = os.environ.get("XDG_CONFIG_HOME", "")
    base = Path(xdg) if xdg else Path.home() / ".config"
    return base / "leitwerk/model-profiles.toml"


def builtin_text() -> str:
    return _BUILTIN.read_text(encoding="utf-8")


def _file_text() -> str:
    """The user file, or the built-in profiles while the user has no file yet."""
    path = user_file_path()
    return path.read_text(encoding="utf-8") if path.is_file() else builtin_text()


def load_user_data() -> dict[str, Any]:
    try:
        return tomllib.loads(_file_text())
    except tomllib.TOMLDecodeError as exc:
        raise ModelProfileError(f"{user_file_path()}: invalid TOML ({exc})") from None


def init_user_file() -> Path | None:
    """Install the built-in profiles. Returns None when the file already exists."""
    path = user_file_path()
    if path.exists():
        return None
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(builtin_text(), encoding="utf-8")
    return path


def active_profile() -> ActiveProfile | None:
    """Environment beats the file; no name means: use the project roles.toml as is."""
    env = os.environ.get(ENV_VAR, "").strip()
    if env:
        return ActiveProfile(env, "env")
    if not user_file_path().is_file():
        return None
    name = load_user_data().get("active")
    if name is None or name == "":
        return None
    if not isinstance(name, str):
        raise ModelProfileError(f"{user_file_path()}: `active` must be a profile name.")
    return ActiveProfile(name, "file")


def active_profile_name() -> str:
    """Name for headers and metrics. Empty when none is active or the file is unreadable."""
    try:
        active = active_profile()
    except ModelProfileError:
        return ""
    return active.name if active else ""


def header_tag() -> str:
    name = active_profile_name()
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
        known = ", ".join(ADAPTERS)
        raise ModelProfileError(f"{where}: unknown adapter {adapter!r}. Known: {known}.")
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


def apply_active_profile(project: RolesConfig) -> RolesConfig:
    active = active_profile()
    if active is None:
        return project
    return effective_roles_config(project, load_user_data(), active.name)


def _head_and_rest(text: str) -> tuple[str, str]:
    """Split before the first table header; a top-level key lives in the head."""
    match = _FIRST_TABLE.search(text)
    cut = match.start() if match else len(text)
    return text[:cut], text[cut:]


def _set_active_text(text: str, name: str | None) -> str:
    head, rest = _head_and_rest(text)
    if name is None:
        return _ACTIVE_LINE.sub("", head, count=1) + rest
    quoted = json.dumps(name)
    if _ACTIVE_VALUE.search(head):
        return _ACTIVE_VALUE.sub(lambda m: f"{m.group(1)}{quoted}", head, count=1) + rest
    lines = head.splitlines(keepends=True)
    comments = 0
    while comments < len(lines) and lines[comments].lstrip().startswith("#"):
        comments += 1
    after = lines[comments:]
    inserted = ["\n"] if comments else []
    inserted.append(f"active = {quoted}\n")
    if not after or after[0].strip():
        inserted.append("\n")
    return "".join(lines[:comments] + inserted + after) + rest


def select_profile(project: RolesConfig, name: str | None) -> Path:
    """Make `name` active in the user file (None clears it). The profile is checked first."""
    if name is not None:
        effective_roles_config(project, load_user_data(), name)
    path = user_file_path()
    text = _set_active_text(_file_text(), name)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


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


def quota_next_step(adapter: str) -> str | None:
    """Hint for a run paused on quota: the fallback profile of the active one, if it has any."""
    try:
        active = active_profile()
        if active is None:
            return None
        body = load_user_data().get("profiles", {}).get(active.name, {})
    except ModelProfileError:
        return None
    fallback = body.get("fallback")
    if not fallback:
        return None
    who = f" for {adapter}" if adapter else ""
    return f"Quota reached{who}. Switch with: leitwerk model-profile {fallback}"


def auto_fallback_target() -> tuple[str, str] | None:
    """(active, fallback) when the user file allows an automatic switch, else None.

    An environment override is never rewritten: the user chose it for one shell.
    """
    try:
        active = active_profile()
        if active is None or active.source != "file":
            return None
        data = load_user_data()
    except ModelProfileError:
        return None
    fallback = data.get("profiles", {}).get(active.name, {}).get("fallback")
    if data.get("auto_fallback") is True and fallback:
        return active.name, str(fallback)
    return None
