from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from leitwerk.models import AgentRunResult, RoleModelConfig

_QUOTA_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\b429\b"),
    re.compile(r"rate[\s_-]*limit", re.IGNORECASE),
    re.compile(r"quota[\s_-]*exceeded|resource_exhausted", re.IGNORECASE),
    re.compile(r"(usage|plan|session)[\s_-]*limit[\s_-]*reached", re.IGNORECASE),
    re.compile(r"too many requests|credit balance|overloaded_error", re.IGNORECASE),
    re.compile(r"limit reached.*resets", re.IGNORECASE),
    # Codex: "You've hit your usage limit ... try again at 4:58 PM" (apostrophe may be U+2019).
    re.compile(r"hit your usage limit", re.IGNORECASE),
    re.compile(r"usage limit.*try again", re.IGNORECASE),
)
_RETRY_AT = re.compile(r"try again at (\d{1,2}:\d{2}\s*[AP]M)", re.IGNORECASE)


_AUTH_EXPIRED_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"oauth session expired", re.IGNORECASE),
    re.compile(r"failed to authenticate", re.IGNORECASE),
    re.compile(r"authentication required", re.IGNORECASE),
    re.compile(r"not logged in|please log in|invalid api key", re.IGNORECASE),
)


class QuotaExceededError(RuntimeError):
    """Raised when an LLM CLI hits a provider quota or rate limit (not a ticket strike)."""

    def __init__(self, message: str, adapter: str = "", model_spec: str = "") -> None:
        super().__init__(message)
        self.adapter = adapter
        self.model_spec = model_spec

    @property
    def label(self) -> str:
        """The canonical model spec when known, else the harness name."""
        return self.model_spec or self.adapter


class AuthExpiredError(RuntimeError):
    """Raised when an LLM CLI OAuth session expired (re-run leitwerk auth-<harness>)."""


def detect_quota_or_rate_limit(output_text: str) -> str | None:
    """Return the first matching quota or rate-limit line, or None."""
    for line in output_text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if any(pattern.search(stripped) for pattern in _QUOTA_PATTERNS):
            hit = stripped[:200]
            retry = _RETRY_AT.search(stripped)
            if retry is not None and retry.group(1) not in hit:
                hit += f" (retry at {retry.group(1)})"
            return hit
    return None


def detect_auth_expired(output_text: str) -> str | None:
    """Return the first matching expired-auth line, or None."""
    for line in output_text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if any(pattern.search(stripped) for pattern in _AUTH_EXPIRED_PATTERNS):
            return stripped[:200]
    return None


@dataclass(frozen=True)
class InvocationSpec:
    role: str
    model_cfg: RoleModelConfig
    prompt: str
    schema_path: Path | None = None
    schema_json: str | None = None
    # Generic tool names the role keeps (RoleCard.tools); empty means no restriction.
    tools: tuple[str, ...] = ()


# What a harness has to switch off when a role card leaves a generic tool out.
_CLAUDE_DENIED: dict[str, tuple[str, ...]] = {
    "shell": ("Bash",),
    "write": ("Edit", "Write", "NotebookEdit"),
}


def claude_denied_tools(tools: tuple[str, ...]) -> list[str]:
    if not tools:
        return []
    return [name for tool, names in _CLAUDE_DENIED.items() if tool not in tools for name in names]


@dataclass(frozen=True)
class UsageMetrics:
    """Token usage with one meaning across adapters.

    input_tokens is the uncached input only. Cache reads go to cached_input_tokens and cache
    writes (Claude only) to cache_creation_tokens, so totals compare across adapters.
    """

    input_tokens: int | None = None
    output_tokens: int | None = None
    cost_usd: float | None = None
    cached_input_tokens: int | None = None
    cache_creation_tokens: int | None = None

    def format_compact(self) -> str:
        parts: list[str] = []
        if self.input_tokens is not None or self.output_tokens is not None:
            cached = f"{self.cached_input_tokens}cached/" if self.cached_input_tokens else ""
            parts.append(f"{self.input_tokens or 0}in/{cached}{self.output_tokens or 0}out")
        if self.cost_usd is not None:
            parts.append(f"${self.cost_usd:.4f}")
        return " ".join(parts) if parts else "-"


class AgentAdapter(Protocol):
    name: str

    def build_command(self, spec: InvocationSpec) -> list[str]: ...

    def parse_output(
        self,
        role: str,
        raw_stdout: str,
        *,
        schema_path: Path | None = None,
    ) -> AgentRunResult: ...

    def parse_output_with_usage(
        self,
        role: str,
        raw_stdout: str,
        *,
        schema_path: Path | None = None,
    ) -> tuple[AgentRunResult, UsageMetrics]: ...


def _matches_json_type(value: Any, expected: str) -> bool:
    if expected == "object":
        return isinstance(value, dict)
    if expected == "array":
        return isinstance(value, list)
    if expected == "string":
        return isinstance(value, str)
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if expected == "null":
        return value is None
    return True


def validate_json_schema(data: Any, schema: dict[str, Any], path: str = "$") -> list[str]:
    """Validate JSON data against the skill schema.json subset (single source of truth)."""
    errors: list[str] = []

    expected_type = schema.get("type")
    if isinstance(expected_type, str):
        if not _matches_json_type(data, expected_type):
            return [f"{path}: expected type '{expected_type}', got {type(data).__name__}"]
    elif isinstance(expected_type, list) and not any(
        isinstance(t, str) and _matches_json_type(data, t) for t in expected_type
    ):
        return [f"{path}: expected one of {expected_type}, got {type(data).__name__}"]

    if "const" in schema and data != schema["const"]:
        errors.append(f"{path}: expected const {schema['const']!r}, got {data!r}")

    if "enum" in schema and data not in schema["enum"]:
        errors.append(f"{path}: expected one of {schema['enum']!r}, got {data!r}")

    if isinstance(data, str):
        min_len = schema.get("minLength")
        if isinstance(min_len, int) and len(data) < min_len:
            errors.append(f"{path}: length {len(data)} < minLength {min_len}")
        pattern = schema.get("pattern")
        if isinstance(pattern, str) and re.search(pattern, data) is None:
            errors.append(f"{path}: value {data!r} does not match pattern {pattern!r}")

    if isinstance(data, list):
        min_items = schema.get("minItems")
        if isinstance(min_items, int) and len(data) < min_items:
            errors.append(f"{path}: item count {len(data)} < minItems {min_items}")
        max_items = schema.get("maxItems")
        if isinstance(max_items, int) and len(data) > max_items:
            errors.append(f"{path}: item count {len(data)} > maxItems {max_items}")
        item_schema = schema.get("items")
        if isinstance(item_schema, dict):
            for idx, item in enumerate(data):
                errors.extend(validate_json_schema(item, item_schema, f"{path}[{idx}]"))

    if isinstance(data, dict):
        required = schema.get("required")
        if isinstance(required, list):
            for key in required:
                if isinstance(key, str) and key not in data:
                    errors.append(f"{path}: missing required field '{key}'")

        props = schema.get("properties")
        prop_map = props if isinstance(props, dict) else {}
        if schema.get("additionalProperties") is False:
            for key in sorted(data):
                if key not in prop_map:
                    errors.append(f"{path}: unexpected field '{key}'")

        for key, prop_schema in prop_map.items():
            if key in data and isinstance(prop_schema, dict):
                errors.extend(validate_json_schema(data[key], prop_schema, f"{path}.{key}"))

    return errors


def _parse_json_object_text(text: str) -> dict[str, Any]:
    cleaned = text.strip()
    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start == -1 or end == -1 or end <= start:
            msg = f"No valid JSON in agent output: {cleaned[:200]}"
            raise ValueError(msg) from None
        parsed = json.loads(cleaned[start : end + 1])
    if not isinstance(parsed, dict):
        msg = "Agent output must be a JSON object."
        raise ValueError(msg)
    return dict(parsed)


def _int_or_none(value: object) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    return None


def _extract_usage(envelope: dict[str, Any]) -> UsageMetrics:
    usage_raw = envelope.get("usage")
    in_tok: int | None = None
    out_tok: int | None = None
    cached_tok: int | None = None
    created_tok: int | None = None
    if isinstance(usage_raw, dict):
        in_tok = _int_or_none(usage_raw.get("input_tokens"))
        out_tok = _int_or_none(usage_raw.get("output_tokens"))
        cached_tok = _int_or_none(usage_raw.get("cache_read_input_tokens"))
        created_tok = _int_or_none(usage_raw.get("cache_creation_input_tokens"))

    cost: float | None = None
    for key in ("total_cost_usd", "cost_usd"):
        raw_cost = envelope.get(key)
        if isinstance(raw_cost, (int, float)) and not isinstance(raw_cost, bool):
            cost = float(raw_cost)
            break

    return UsageMetrics(
        input_tokens=in_tok,
        output_tokens=out_tok,
        cost_usd=cost,
        cached_input_tokens=cached_tok,
        cache_creation_tokens=created_tok,
    )


def _extract_payload_and_usage(raw_stdout: str) -> tuple[dict[str, Any], UsageMetrics]:
    text = raw_stdout.strip()
    if not text:
        msg = "Empty agent output."
        raise ValueError(msg)

    parsed = _parse_json_object_text(text)
    usage = _extract_usage(parsed)

    # Claude CLI with --output-format json --json-schema emits structured_output.
    if isinstance(parsed.get("structured_output"), dict):
        return dict(parsed["structured_output"]), usage
    if isinstance(parsed.get("result"), dict):
        return dict(parsed["result"]), usage
    if isinstance(parsed.get("result"), str) and parsed["result"].strip():
        return _parse_json_object_text(parsed["result"]), usage
    # agy sometimes drops structured_output after long tool runs; the answer is in response.
    if isinstance(parsed.get("response"), str) and parsed["response"].strip():
        return _parse_json_object_text(parsed["response"]), usage
    return parsed, usage


def _validate_and_wrap(
    role: str,
    raw_stdout: str,
    schema_path: Path | None,
) -> tuple[AgentRunResult, UsageMetrics]:
    data, usage = _extract_payload_and_usage(raw_stdout)
    data.setdefault("role", role)
    if schema_path is not None:
        schema = json.loads(schema_path.read_text(encoding="utf-8"))
        if not isinstance(schema, dict):
            msg = f"Invalid JSON schema file: {schema_path}"
            raise ValueError(msg)
        schema_errors = validate_json_schema(data, schema)
        if schema_errors:
            msg = f"Output failed schema {schema_path.name}: " + "; ".join(schema_errors)
            raise ValueError(msg)
    return AgentRunResult.model_validate(data), usage


class _BaseJsonAdapter:
    def parse_output(
        self,
        role: str,
        raw_stdout: str,
        *,
        schema_path: Path | None = None,
    ) -> AgentRunResult:
        result, _ = self.parse_output_with_usage(role, raw_stdout, schema_path=schema_path)
        return result

    def parse_output_with_usage(
        self,
        role: str,
        raw_stdout: str,
        *,
        schema_path: Path | None = None,
    ) -> tuple[AgentRunResult, UsageMetrics]:
        return _validate_and_wrap(role, raw_stdout, schema_path)


class AgyAdapter(_BaseJsonAdapter):
    name = "agy"

    def build_command(self, spec: InvocationSpec) -> list[str]:
        cmd = [
            "agy",
            "--dangerously-skip-permissions",
            "--model",
            spec.model_cfg.model,
            "--effort",
            spec.model_cfg.effort,
            "--output-format",
            "json",
            "--print-timeout",
            f"{spec.model_cfg.timeout_seconds}s",
        ]
        if spec.schema_json is not None:
            compact = json.dumps(json.loads(spec.schema_json), separators=(",", ":"))
            cmd.extend(["--json-schema", compact])
        elif spec.schema_path is not None:
            if not spec.schema_path.is_file():
                msg = (
                    "ClaudeAdapter requires schema_json or a readable local schema_path "
                    f"(claude --json-schema expects raw JSON, not a path): {spec.schema_path}"
                )
                raise ValueError(msg)
            compact = json.dumps(
                json.loads(spec.schema_path.read_text(encoding="utf-8")),
                separators=(",", ":"),
            )
            cmd.extend(["--json-schema", compact])
        cmd.extend(["--print", spec.prompt])
        return cmd


class ClaudeAdapter(_BaseJsonAdapter):
    name = "claude"

    def build_command(self, spec: InvocationSpec) -> list[str]:
        cmd = [
            "claude",
            "-p",
            "--dangerously-skip-permissions",
            "--model",
            spec.model_cfg.model,
            "--effort",
            spec.model_cfg.effort,
        ]
        denied = claude_denied_tools(spec.tools)
        if denied:
            # Variadic option: the next flag ends its list, so it must not be the last one
            # before the positional prompt.
            cmd.extend(["--disallowedTools", *denied])
        cmd.extend(["--output-format", "json", "--no-session-persistence"])
        if spec.schema_json is not None:
            compact = json.dumps(json.loads(spec.schema_json), separators=(",", ":"))
            cmd.extend(["--json-schema", compact])
        elif spec.schema_path is not None:
            if not spec.schema_path.is_file():
                msg = (
                    "ClaudeAdapter requires schema_json or a readable local schema_path "
                    f"(claude --json-schema expects raw JSON, not a path): {spec.schema_path}"
                )
                raise ValueError(msg)
            compact = json.dumps(
                json.loads(spec.schema_path.read_text(encoding="utf-8")),
                separators=(",", ":"),
            )
            cmd.extend(["--json-schema", compact])
        cmd.append(spec.prompt)
        return cmd


# Envelope schema for claude and agy when a role has no single skill schema. Codex is left
# out: its strict mode forbids the role-specific extra keys this schema leaves open.
BASE_SCHEMA_ADAPTERS = ("claude", "agy")
BASE_RESULT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["role", "status", "summary"],
    "properties": {
        "role": {"type": "string"},
        "status": {"type": "string", "enum": ["ok", "changes_requested", "halt"]},
        "summary": {"type": "string"},
        "kind": {
            "type": "string",
            "enum": ["handoff", "review", "clarification", "halt", "audit"],
        },
        "req_ids": {"type": "array", "items": {"type": "string"}},
        "changed_files": {"type": "array", "items": {"type": "string"}},
    },
}


def strictify_schema_for_openai(schema: Any) -> Any:
    """Return a copy of a JSON schema compliant with OpenAI strict response_format rules."""
    if isinstance(schema, list):
        return [strictify_schema_for_openai(item) for item in schema]
    if not isinstance(schema, dict):
        return schema
    out: dict[str, Any] = {k: strictify_schema_for_openai(v) for k, v in schema.items()}
    if "const" in out:
        val = out.pop("const")
        out["enum"] = [val]
        if "type" not in out:
            if isinstance(val, bool):
                out["type"] = "boolean"
            elif isinstance(val, int):
                out["type"] = "integer"
            elif isinstance(val, float):
                out["type"] = "number"
            elif isinstance(val, str):
                out["type"] = "string"
            elif val is None:
                out["type"] = "null"
    if "enum" in out and "type" not in out and isinstance(out["enum"], list) and out["enum"]:
        first = out["enum"][0]
        if isinstance(first, str):
            out["type"] = "string"
    if out.get("type") == "object" and isinstance(out.get("properties"), dict):
        props = out["properties"]
        out["additionalProperties"] = False
        out["required"] = sorted(props.keys())
    return out


def extract_cli_error(combined: str) -> str:
    """Extract the most actionable error line from adapter stdout/stderr (incl. Codex JSONL)."""
    codex_errors: list[str] = []
    for line in combined.splitlines():
        stripped = line.strip()
        if not stripped.startswith("{"):
            continue
        try:
            event = json.loads(stripped)
        except json.JSONDecodeError:
            continue
        if not isinstance(event, dict):
            continue
        if event.get("type") == "turn.failed" and isinstance(event.get("error"), dict):
            msg = event["error"].get("message")
            if isinstance(msg, str) and msg.strip():
                codex_errors.append(msg.strip())
        elif event.get("type") == "error" and isinstance(event.get("message"), str):
            codex_errors.append(event["message"].strip())
    if codex_errors:
        return codex_errors[-1]
    return combined


def _extract_codex_jsonl(raw_stdout: str) -> tuple[str, UsageMetrics] | None:
    """Parse `codex exec --json` JSONL events into final agent text and summed token usage."""
    last_message: str | None = None
    in_tokens = 0
    cached_tokens = 0
    out_tokens = 0
    saw_event = False
    for line in raw_stdout.splitlines():
        stripped = line.strip()
        if not stripped.startswith("{"):
            continue
        try:
            event = json.loads(stripped)
        except json.JSONDecodeError:
            continue
        if not isinstance(event, dict) or "type" not in event:
            continue
        ev_type = event.get("type")
        if ev_type == "item.completed":
            saw_event = True
            item = event.get("item")
            if isinstance(item, dict) and item.get("type") == "agent_message":
                text = item.get("text")
                if isinstance(text, str) and text.strip():
                    last_message = text
        elif ev_type == "turn.completed":
            saw_event = True
            usage = event.get("usage")
            if isinstance(usage, dict):
                # Codex input_tokens includes cached_input_tokens; split them like Claude does.
                raw_cached = usage.get("cached_input_tokens")
                cached = raw_cached if isinstance(raw_cached, int) else 0
                if isinstance(usage.get("input_tokens"), int):
                    in_tokens += max(0, usage["input_tokens"] - cached)
                cached_tokens += cached
                if isinstance(usage.get("output_tokens"), int):
                    out_tokens += usage["output_tokens"]
        elif ev_type in ("thread.started", "turn.started"):
            saw_event = True
    if not saw_event or last_message is None:
        return None
    usage_metrics = UsageMetrics(
        input_tokens=in_tokens if in_tokens > 0 else None,
        output_tokens=out_tokens if out_tokens > 0 else None,
        cached_input_tokens=cached_tokens if cached_tokens > 0 else None,
    )
    return last_message, usage_metrics


class CodexAdapter(_BaseJsonAdapter):
    name = "codex"

    def build_command(self, spec: InvocationSpec) -> list[str]:
        cmd = [
            "codex",
            "exec",
            "--dangerously-bypass-approvals-and-sandbox",
            "--skip-git-repo-check",
            "--ephemeral",
            "--ignore-user-config",
            "--ignore-rules",
            "--json",
            "--model",
            spec.model_cfg.model,
            "-c",
            f"model_reasoning_effort={spec.model_cfg.effort}",
        ]
        if spec.schema_path is not None:
            cmd.extend(["--output-schema", str(spec.schema_path)])
        cmd.append(spec.prompt)
        return cmd

    def parse_output_with_usage(
        self,
        role: str,
        raw_stdout: str,
        *,
        schema_path: Path | None = None,
    ) -> tuple[AgentRunResult, UsageMetrics]:
        extracted = _extract_codex_jsonl(raw_stdout)
        if extracted is None:
            return _validate_and_wrap(role, raw_stdout, schema_path)
        message_text, usage = extracted
        result, _ = _validate_and_wrap(role, message_text, schema_path)
        return result, usage


def get_adapter(adapter_name: str) -> AgentAdapter:
    adapters: dict[str, AgentAdapter] = {
        "agy": AgyAdapter(),
        "claude": ClaudeAdapter(),
        "codex": CodexAdapter(),
    }
    if adapter_name not in adapters:
        msg = f"Unknown agent adapter: {adapter_name}"
        raise ValueError(msg)
    return adapters[adapter_name]
