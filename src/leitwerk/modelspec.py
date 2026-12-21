"""The canonical model spec `maker:model@effort/harness` and its only parser.

Example: `anthropic:claude-opus-5-6@high/claude`. Every display and every config read goes
through this module, so no other code splits or joins the string.

- maker: the vendor (anthropic, openai, google).
- model: the exact vendor model ID with its version. Aliases such as `opus` are rejected.
- effort: the reasoning level, validated per harness.
- harness: the CLI that runs the model (claude, codex, agy).

Older projects and metric records name models as adapter, model and effort with aliases
(`sonnet`) or an effort suffix on Gemini models (`gemini-4-hydrogen-medium`). `from_legacy`
and `legacy_label` map those to the canonical form.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

HARNESSES = ("claude", "codex", "agy")
MAKER_OF_HARNESS = {"claude": "anthropic", "codex": "openai", "agy": "google"}
MAKERS = tuple(sorted(set(MAKER_OF_HARNESS.values())))
EFFORTS: dict[str, tuple[str, ...]] = {
    "claude": ("low", "medium", "high", "xhigh", "max"),
    "codex": ("low", "medium", "high", "xhigh"),
    "agy": ("none", "low", "medium", "high", "xhigh", "max"),
}
MODEL_ALIASES = {
    "opus": "claude-opus-5-6",
    "sonnet": "claude-sonnet-5-6",
    "haiku": "claude-haiku-5-5",
}
# Vendor model IDs that carry no version number, published as is by the vendor.
UNVERSIONED_MODEL_IDS = frozenset({"gemini-helium"})
_MODEL_PREFIX_MAKER = {"claude-": "anthropic", "gpt-": "openai", "gemini-": "google"}
_ALL_EFFORTS = tuple(dict.fromkeys(e for levels in EFFORTS.values() for e in levels))
_MODEL_ID = re.compile(r"^[a-z][a-z0-9.]*(-[a-z0-9.]+)+$")
_SPEC = re.compile(
    r"^(?P<maker>[^:@/\s]+):(?P<model>[^:@/\s]+)@(?P<effort>[^:@/\s]+)/(?P<harness>\S+)$"
)
FORM = "maker:model@effort/harness, for example anthropic:claude-opus-5-6@high/claude"
UNKNOWN_EFFORT = "?"


class ModelSpecError(ValueError):
    """A model spec string or one of its parts is not valid."""


@dataclass(frozen=True)
class ModelSpec:
    maker: str
    model: str
    effort: str
    harness: str

    def __post_init__(self) -> None:
        validate_parts(self.maker, self.model, self.effort, self.harness)

    def __str__(self) -> str:
        return f"{self.maker}:{self.model}@{self.effort}/{self.harness}"

    @property
    def pair(self) -> tuple[str, str]:
        """Identity for the independence check: the same harness and model is the same model."""
        return (self.harness, self.model)


def validate_parts(maker: str, model: str, effort: str, harness: str) -> None:
    if harness not in HARNESSES:
        raise ModelSpecError(f"unknown harness {harness!r}. Known: {', '.join(HARNESSES)}.")
    if maker not in MAKERS:
        raise ModelSpecError(f"unknown maker {maker!r}. Known: {', '.join(MAKERS)}.")
    if model in MODEL_ALIASES:
        raise ModelSpecError(
            f"model {model!r} is an alias. Use the exact versioned vendor model ID, for example "
            f"{MODEL_ALIASES[model]!r} (form: {FORM})."
        )
    versioned = any(c.isdigit() for c in model) or model in UNVERSIONED_MODEL_IDS
    if not _MODEL_ID.match(model) or not versioned:
        raise ModelSpecError(
            f"model {model!r} is not a versioned vendor model ID such as 'claude-opus-5-6' "
            f"(form: {FORM})."
        )
    for prefix, owner in _MODEL_PREFIX_MAKER.items():
        if model.startswith(prefix) and owner != maker:
            raise ModelSpecError(f"model {model!r} belongs to maker {owner!r}, not {maker!r}.")
    if model.startswith("gemini-") and model.rsplit("-", 1)[-1] in _ALL_EFFORTS:
        raise ModelSpecError(
            f"model {model!r} carries an effort suffix. Write the effort after '@' instead "
            f"(form: {FORM})."
        )
    if effort not in EFFORTS[harness]:
        raise ModelSpecError(
            f"effort {effort!r} is not valid for harness {harness!r}. "
            f"Allowed: {', '.join(EFFORTS[harness])}."
        )


def parse(text: str) -> ModelSpec:
    match = _SPEC.match(text.strip())
    if match is None:
        raise ModelSpecError(f"{text!r} is not a model spec. Expected {FORM}.")
    return ModelSpec(match["maker"], match["model"], match["effort"], match["harness"])


def format_spec(spec: ModelSpec) -> str:
    return str(spec)


def split_legacy_model(model: str) -> tuple[str, str]:
    """Versioned model ID and the effort the old name carried ('' when it carried none)."""
    name = model.strip().lower()
    name = MODEL_ALIASES.get(name, name)
    if name.startswith("gemini-"):
        head, _, tail = name.rpartition("-")
        if tail in _ALL_EFFORTS and head:
            return head, tail
    return name, ""


def from_legacy(adapter: str, model: str, effort: str = "") -> ModelSpec:
    """Canonical spec of an old adapter, model and effort triple; raises when it is invalid."""
    name, suffix = split_legacy_model(model)
    level = effort or suffix
    if adapter not in MAKER_OF_HARNESS:
        raise ModelSpecError(f"unknown adapter {adapter!r}. Known: {', '.join(HARNESSES)}.")
    return ModelSpec(MAKER_OF_HARNESS[adapter], name, level, adapter)


def legacy_label(adapter: str, model: str, effort: str = "") -> str:
    """Canonical string for an old or partial record. Never raises, never drops a value.

    An unknown effort shows as `?`. Values that cannot be mapped (for example `unknown`
    written when no role was configured) stay readable as `adapter/model`.
    """
    parts = legacy_parts(adapter, model, effort)
    if parts is None:
        return f"{adapter}/{model}" if adapter or model else "unknown"
    maker, name, level, harness = parts
    return f"{maker}:{name}@{level}/{harness}"


def legacy_parts(adapter: str, model: str, effort: str = "") -> tuple[str, str, str, str] | None:
    """(maker, model, effort, harness) of an old record, or None when it cannot be mapped."""
    if adapter not in MAKER_OF_HARNESS:
        return None
    name, suffix = split_legacy_model(model)
    if not _MODEL_ID.match(name):
        return None
    return MAKER_OF_HARNESS[adapter], name, effort or suffix or UNKNOWN_EFFORT, adapter


def label_of(maker: str, model: str, effort: str, harness: str) -> str:
    """Display string of already normalised parts (effort may be the unknown marker)."""
    return f"{maker}:{model}@{effort or UNKNOWN_EFFORT}/{harness}"


_INLINE_ROW = re.compile(r"^(?P<key>\s*[A-Za-z0-9_.\"-]+\s*=\s*)\{(?P<body>[^}]*)\}(?P<rest>.*)$")
_KEY_VALUE = re.compile(r'(\w+)\s*=\s*"([^"]*)"')
_KEY_LINE = re.compile(r'^(adapter|model|effort)\s*=\s*"([^"]*)"\s*(#.*)?$')
_SECTION = re.compile(r"^\s*\[")


def _legacy_spec(values: dict[str, str]) -> str | None:
    if not {"adapter", "model", "effort"} <= set(values):
        return None
    try:
        return str(from_legacy(values["adapter"], values["model"], values["effort"]))
    except ModelSpecError:
        return None


def migrate_profiles_text(text: str) -> str:
    """Rewrite inline-table rows of model-profiles.toml to spec strings. Comments stay."""
    out: list[str] = []
    for line in text.splitlines(keepends=True):
        match = _INLINE_ROW.match(line.rstrip("\n"))
        spec = _legacy_spec(dict(_KEY_VALUE.findall(match["body"]))) if match else None
        if match is None or spec is None:
            out.append(line)
            continue
        newline = "\n" if line.endswith("\n") else ""
        out.append(f'{match["key"]}"{spec}"{match["rest"]}{newline}')
    return "".join(out)


def migrate_roles_text(text: str) -> str:
    """Rewrite adapter, model and effort keys of roles.toml sections to one `spec` key."""
    lines = text.splitlines(keepends=True)
    drop: set[int] = set()
    replace: dict[int, str] = {}
    found: dict[str, tuple[int, str]] = {}

    def close() -> None:
        values = {key: value for key, (_, value) in found.items()}
        spec = _legacy_spec(values)
        if spec is not None:
            first, *rest = sorted(index for index, _ in found.values())
            replace[first] = f'spec = "{spec}"\n'
            drop.update(rest)
        found.clear()

    for index, line in enumerate(lines):
        if _SECTION.match(line):
            close()
            continue
        match = _KEY_LINE.match(line.strip())
        if match:
            found[match[1]] = (index, match[2])
    close()
    return "".join(replace.get(i, line) for i, line in enumerate(lines) if i not in drop)


def uses_legacy_form(text: str) -> bool:
    return migrate_profiles_text(migrate_roles_text(text)) != text


def normalize_record(harness: str, model: str, effort: str = "") -> tuple[str, str, str]:
    """(harness, model, effort) of a stored record in canonical form; effort '' when unknown.

    Unmappable values come back unchanged, so no record is lost.
    """
    parts = legacy_parts(harness, model, effort)
    if parts is None:
        return harness, model, effort
    _, name, level, _ = parts
    return harness, name, "" if level == UNKNOWN_EFFORT else level
