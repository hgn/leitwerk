from __future__ import annotations

import datetime as dt
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=False)


class HighLevelRequirement(StrictModel):
    id: str = Field(pattern=r"^HLR-\d{4}$")
    title: str = Field(min_length=3)
    statement: str = Field(min_length=5)


class HlrFile(StrictModel):
    hlr: list[HighLevelRequirement] = Field(default_factory=list)
    non_goals: list[str] = Field(default_factory=list)


class DerivedRequirement(StrictModel):
    id: str = Field(pattern=r"^REQ-\d{4}$")
    parent_id: str = Field(pattern=r"^HLR-\d{4}$")
    title: str = Field(min_length=3)
    statement: str = Field(min_length=5)
    verification: Literal["unit", "component", "acceptance"]
    criterion: str = Field(min_length=3)


class RequirementsFile(StrictModel):
    requirements: list[DerivedRequirement] = Field(default_factory=list)


class GlossaryTerm(StrictModel):
    term: str = Field(min_length=1)
    definition: str = Field(min_length=3)
    forbidden_aliases: list[str] = Field(default_factory=list)


class GlossaryFile(StrictModel):
    terms: list[GlossaryTerm] = Field(default_factory=list)


class BaselineLock(StrictModel):
    baseline: str = Field(min_length=1)
    frozen_at: str = Field(min_length=1)
    files: dict[str, str] = Field(default_factory=dict)


class AdrFrontmatter(StrictModel):
    id: str = Field(pattern=r"^ADR-\d{4}$")
    status: Literal["proposed", "accepted", "superseded"]
    date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    supersedes: str | None = None

    @field_validator("date", mode="before")
    @classmethod
    def _coerce_yaml_date(cls, value: Any) -> Any:
        if isinstance(value, dt.datetime):
            return value.date().isoformat()
        if isinstance(value, dt.date):
            return value.isoformat()
        return value


class RoleCard(StrictModel):
    role: str = Field(min_length=2)
    trigger: str = Field(min_length=2)
    mount_ro: list[str] = Field(default_factory=list)
    mount_rw: list[str] = Field(default_factory=list)
    hidden: list[str] = Field(default_factory=list)
    network: Literal["none", "unrestricted"] = "unrestricted"
    skills: list[str] = Field(default_factory=list)


class RoleModelConfig(StrictModel):
    adapter: Literal["agy", "claude", "codex"] = "agy"
    model: str = Field(min_length=2)
    family: str = Field(min_length=2)
    effort: Literal["low", "medium", "high", "xhigh", "max"] = "high"
    timeout_seconds: int = Field(ge=30, le=7200)


class RolesConfig(StrictModel):
    distinct_pairs: list[tuple[str, str]] = Field(default_factory=list)
    roles: dict[str, RoleModelConfig] = Field(default_factory=dict)


class LoopBudget(StrictModel):
    max_strikes_same_finding: int = Field(ge=1, le=10)
    max_iterations_per_ticket: int = Field(ge=1, le=20)
    max_runtime_seconds_per_run: int = Field(ge=60)
    max_tokens_per_ticket: int = Field(ge=1000)


class ContainerBudget(StrictModel):
    image_agent: str
    image_verify: str
    memory_limit: str
    cpu_limit: str
    pids_limit: int = Field(ge=32)


class LineLimits(StrictModel):
    agents_md: int = Field(ge=20)
    readme_md: int = Field(ge=20)
    rule_md: int = Field(ge=20)
    role_md: int = Field(ge=20)
    skill_md: int = Field(ge=30)
    adr_md: int = Field(ge=20)
    factory_readme_md: int | None = Field(default=None, ge=100)


class BudgetsConfig(StrictModel):
    loop: LoopBudget
    container: ContainerBudget
    line_limits: LineLimits


class ProductMeta(StrictModel):
    name: str = Field(min_length=1)
    language: str = Field(min_length=1)
    artifact: str = ""


class ProductCommands(StrictModel):
    build: list[str] = Field(default_factory=list)
    unit_test: list[str] = Field(default_factory=list)
    component_test: list[str] = Field(default_factory=list)
    holdout_test: list[str] = Field(default_factory=list)
    lint: list[str] = Field(default_factory=list)


class ProductProfile(StrictModel):
    product: ProductMeta
    commands: ProductCommands = Field(default_factory=ProductCommands)


class RatchetMetric(StrictModel):
    direction: Literal["higher_is_better", "lower_is_better"]
    value: float


class RatchetBaseline(StrictModel):
    schema_version: int = 1
    updated_at: str
    metrics: dict[str, RatchetMetric]


class Finding(StrictModel):
    id: str
    stage: Literal["spec-compliance", "code-quality"] | None = None
    severity: Literal["blocker", "major", "minor"] = "major"
    location: str
    rule_or_req: str
    expected: str
    actual: str


class AgentRunResult(BaseModel):
    """Minimal envelope shared by all roles; role-specific fields follow skill schema.json."""

    model_config = ConfigDict(extra="allow", strict=False)

    role: str
    status: Literal["ok", "changes_requested", "halt"]
    summary: str
    kind: Literal["handoff", "review", "clarification", "halt", "audit"] = "handoff"
    req_ids: list[str] = Field(default_factory=list)
    changed_files: list[str] = Field(default_factory=list)


class HoldoutTestEntry(StrictModel):
    test_id: str = Field(min_length=2)
    req_ids: list[str] = Field(min_length=1)
    hlr_only: bool = False
    description: str = Field(min_length=3)


class HoldoutManifest(StrictModel):
    tests: list[HoldoutTestEntry] = Field(default_factory=list)


class HoldoutFeedback(StrictModel):
    test_id: str
    req_ids: list[str]
    status: Literal["passed", "failed"]
    observed_behavior: str


class ErrorClass(StrictModel):
    id: str = Field(pattern=r"^EC-\d{4}$")
    cause: Literal["requirement", "test", "harness", "implementation"]
    description: str = Field(min_length=5)
    guard: str = Field(min_length=3)
    occurrences: int = Field(ge=1)


class ErrorClassesRegistry(StrictModel):
    error_classes: list[ErrorClass] = Field(default_factory=list)


class ExperimentEntry(StrictModel):
    id: str = Field(pattern=r"^EXP-\d{4}$")
    date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    outcome: Literal["success", "failure", "partial"]
    cause: str = Field(min_length=3)
    lesson: str = Field(min_length=3)

    @field_validator("date", mode="before")
    @classmethod
    def _coerce_yaml_date(cls, value: Any) -> Any:
        if isinstance(value, dt.datetime):
            return value.date().isoformat()
        if isinstance(value, dt.date):
            return value.isoformat()
        return value


class ExperimentsRegistry(StrictModel):
    experiments: list[ExperimentEntry] = Field(default_factory=list)
