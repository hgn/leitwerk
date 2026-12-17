from __future__ import annotations

import datetime as dt
import re
from pathlib import Path, PurePosixPath
from typing import Any, Literal

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, field_validator, model_validator

from leitwerk import modelspec

FEATURE_SLICE_PREFIX = "[FEATURE SLICE]"
# Issues created before the rename keep the short prefix, so both must stay recognised.
_TICKET_TITLE_PREFIXES = (FEATURE_SLICE_PREFIX, "[SLICE]")


def strip_ticket_prefix(title: str) -> str:
    """Drop a leading [FEATURE SLICE] or legacy [SLICE] marker (case-insensitive) and trim."""
    text = title.strip()
    for prefix in _TICKET_TITLE_PREFIXES:
        if text.upper().startswith(prefix):
            return text[len(prefix) :].strip()
    return text


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=False)


class HighLevelRequirement(StrictModel):
    id: str = Field(pattern=r"^HLR-\d{4}$")
    title: str = Field(min_length=3)
    statement: str = Field(min_length=5)
    # Origin in discovery: VIS-G<n>, PROP-<n> or INIT-<slug>. Resolved by `leitwerk validate`.
    source: list[str] = Field(default_factory=list)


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
    # Domain origin in discovery/events.yaml: CMD-<name> or EVT-<name>.
    domain_ref: list[str] = Field(default_factory=list)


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
    # Git tree hash of discovery/ at freeze time. Informative: it names the discovery state the
    # baseline rests on and is never verified.
    discovery_tree: str | None = None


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


TOOL_NAMES: tuple[str, ...] = ("read", "write", "shell", "web-search", "web-fetch")


class RoleCard(StrictModel):
    role: str = Field(min_length=2)
    trigger: str = Field(min_length=2)
    mount_ro: list[str] = Field(default_factory=list)
    mount_rw: list[str] = Field(default_factory=list)
    hidden: list[str] = Field(default_factory=list)
    network: Literal["none", "unrestricted"] = "unrestricted"
    skills: list[str] = Field(default_factory=list)
    # Tools the role may use. Empty means the harness default; a card that lists tools gets
    # exactly these (see TOOL_NAMES). "write" and "shell" are left out on purpose for read-only
    # roles such as the researcher.
    tools: list[str] = Field(default_factory=list)
    # Project additions to the template lists. `leitwerk upgrade` never touches them.
    project_mount_ro: list[str] = Field(default_factory=list)
    project_mount_rw: list[str] = Field(default_factory=list)
    project_hidden: list[str] = Field(default_factory=list)
    project_skills: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _merge_project_entries(self) -> RoleCard:
        """Template entries first, then project entries, without duplicates."""
        self.mount_ro = list(dict.fromkeys([*self.mount_ro, *self.project_mount_ro]))
        self.mount_rw = list(dict.fromkeys([*self.mount_rw, *self.project_mount_rw]))
        self.hidden = list(dict.fromkeys([*self.hidden, *self.project_hidden]))
        self.skills = list(dict.fromkeys([*self.skills, *self.project_skills]))
        return self


class RoleModelConfig(StrictModel):
    """One role's model. Parts are stored split; `spec` is the canonical string form.

    Input is either `spec = "maker:model@effort/harness"` or the older adapter, model and
    effort keys (aliases and Gemini effort suffixes are converted).
    """

    adapter: str = "agy"
    model: str = Field(min_length=2)
    effort: str = "high"
    timeout_seconds: int = Field(ge=30, le=7200)

    @model_validator(mode="before")
    @classmethod
    def _expand_spec(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        data = dict(data)
        try:
            if "spec" in data:
                spec = modelspec.parse(str(data.pop("spec")))
            elif "model" in data:
                spec = modelspec.from_legacy(
                    str(data.get("adapter", "agy")),
                    str(data["model"]),
                    str(data.get("effort", "high")),
                )
            else:
                return data
        except modelspec.ModelSpecError as exc:
            raise ValueError(str(exc)) from None
        data.update(adapter=spec.harness, model=spec.model, effort=spec.effort)
        return data

    @property
    def spec(self) -> modelspec.ModelSpec:
        return modelspec.ModelSpec(
            modelspec.MAKER_OF_HARNESS[self.adapter], self.model, self.effort, self.adapter
        )


class RolesConfig(StrictModel):
    distinct_pairs: list[tuple[str, str]] = Field(default_factory=list)
    roles: dict[str, RoleModelConfig] = Field(default_factory=dict)

    def independence_errors(self) -> list[str]:
        """Author and verifier pairs must never run the same model (same family is fine)."""
        errors: list[str] = []
        for author, verifier in self.distinct_pairs:
            if author not in self.roles or verifier not in self.roles:
                errors.append(f"Unknown independence pair: {author} vs {verifier}")
                continue
            a_cfg = self.roles[author]
            v_cfg = self.roles[verifier]
            if a_cfg.spec.pair == v_cfg.spec.pair:
                errors.append(
                    f"Model independence violated: {author} and {verifier} both use {a_cfg.spec}"
                )
        return errors


class LoopBudget(StrictModel):
    max_strikes_same_finding: int = Field(ge=1, le=10)
    max_iterations_per_ticket: int = Field(ge=1, le=20)
    max_runtime_seconds_per_run: int = Field(ge=60)
    max_tokens_per_ticket: int = Field(ge=1000)


RuntimeBackend = Literal["podman", "bwrap", "unboxed"]
ForgeBackend = Literal["github", "gitlab", "gitea", "jira", "none"]
SUPPORTED_FORGES: tuple[str, ...] = ("github", "none")
PLANNED_FORGES: tuple[str, ...] = ("gitlab", "gitea", "jira")


class ContainerBudget(StrictModel):
    runtime: RuntimeBackend = "podman"
    image_agent: str
    image_verify: str
    memory_limit: str
    cpu_limit: str
    pids_limit: int = Field(ge=32)


class LineLimits(StrictModel):
    agents_md: int = Field(ge=20)
    # Content lines of all project blocks in AGENTS.md together (markers not counted).
    agents_md_project: int = Field(default=40, ge=5)
    # Legacy key: the README.md cap was dropped in 0.21.2. Accepted so old budgets.toml still load.
    readme_md: int | None = Field(default=None, exclude=True)
    rule_md: int = Field(ge=20)
    role_md: int = Field(ge=20)
    skill_md: int = Field(ge=30)
    adr_md: int = Field(ge=20)
    factory_readme_md: int | None = Field(default=None, ge=100)


FlightLevel = Literal["manual", "queue", "fleet"]


class FlightConfig(StrictModel):
    level: FlightLevel = "manual"
    max_parallel: int = Field(default=1, ge=1, le=8)
    auto_merge: bool = False
    check_path_disjoint: bool = True
    max_concurrent_reviews: int = Field(default=1, ge=1, le=4)
    poll_interval_seconds: int = Field(default=30, ge=5, le=600)


ProjectPhase = Literal["concept", "develop", "maintain"]
PROJECT_PHASES: tuple[ProjectPhase, ...] = ("concept", "develop", "maintain")


class PhaseConfig(StrictModel):
    """Shared review round limits. The phase itself lives in local.toml, per checkout."""

    develop_review_rounds: int = Field(
        default=2,
        ge=1,
        le=10,
        validation_alias=AliasChoices("develop_review_rounds", "pilot_review_rounds"),
    )
    maintain_review_rounds: int = Field(default=4, ge=1, le=10)
    # REQs that one agent run rates for test maturity in the quality check.
    quality_batch_size: int = Field(default=20, ge=1, le=100)

    @model_validator(mode="before")
    @classmethod
    def _drop_legacy_current(cls, data: Any) -> Any:
        # `current` moved to local.toml in 0.23.0; an un-upgraded budgets.toml still loads.
        if isinstance(data, dict) and "current" in data:
            data = {key: value for key, value in data.items() if key != "current"}
        return data

    def review_rounds(self, phase: str) -> int:
        return self.maintain_review_rounds if phase == "maintain" else self.develop_review_rounds


class FastTrackBudget(StrictModel):
    max_changed_files: int = Field(default=8, ge=1, le=50)
    max_diff_lines: int = Field(default=300, ge=20, le=5000)
    max_iterations: int = Field(default=2, ge=1, le=5)
    require_human_merge: bool = True


class GitConfig(StrictModel):
    off_hours: bool = False


class DiscoveryConfig(StrictModel):
    # Aggregates and bounded contexts in events.yaml, for business applications only.
    aggregates: bool = False
    # Months a research file in discovery/research/ stays valid before it is flagged expired.
    research_expiry_months: int = Field(default=12, ge=1, le=120)
    # Legacy keys of the removed date switch. They still load and are ignored: the proposal
    # gate always enforces.
    proposal_gate: Literal["warn", "enforce"] | None = Field(default=None, exclude=True)
    proposal_gate_since: dt.date | None = Field(default=None, exclude=True)


class GithubConfig(StrictModel):
    # Job check names as GitHub reports them: "<caller job id> / <reusable job id>".
    # The leitwerk/review commit status is always required on top of these.
    required_checks: list[str] = Field(
        default_factory=lambda: ["governance / governance", "verify / verify"]
    )


DEFAULT_LOCAL_VERIFY_TIMEOUT_MINUTES = 30


class LocalVerifyConfig(StrictModel):
    # Run the CI container checks on the host after the implementer and before any push.
    enabled: bool = True
    max_fix_rounds: int = Field(default=2, ge=0, le=5)
    timeout_minutes: int = Field(default=DEFAULT_LOCAL_VERIFY_TIMEOUT_MINUTES, ge=1)


class UsageConfig(StrictModel):
    # Days of run history shown per task in the dashboard; older runs collapse into one row.
    days: int = Field(default=30, ge=1, le=3650)


class BudgetsConfig(StrictModel):
    loop: LoopBudget
    container: ContainerBudget
    line_limits: LineLimits
    flight: FlightConfig = Field(default_factory=FlightConfig)
    phase: PhaseConfig = Field(default_factory=PhaseConfig)
    fast_track: FastTrackBudget = Field(default_factory=FastTrackBudget)
    git: GitConfig = Field(default_factory=GitConfig)
    discovery: DiscoveryConfig = Field(default_factory=DiscoveryConfig)
    github: GithubConfig = Field(default_factory=GithubConfig)
    usage: UsageConfig = Field(default_factory=UsageConfig)
    local_verify: LocalVerifyConfig = Field(default_factory=LocalVerifyConfig)


class SecurityFitnessConfig(StrictModel):
    block_secrets: bool = True


class BoundaryRule(StrictModel):
    id: str = Field(min_length=1)
    description: str = ""
    paths: list[str] = Field(min_length=1)
    exclude_paths: list[str] = Field(default_factory=list)
    forbid_patterns: list[str] = Field(min_length=1)


class PatternRule(StrictModel):
    id: str = Field(min_length=1)
    description: str = ""
    paths: list[str] = Field(min_length=1)
    exclude_paths: list[str] = Field(default_factory=list)
    forbid_patterns: list[str] = Field(min_length=1)


class CommandCheckRule(StrictModel):
    id: str = Field(min_length=1)
    description: str = ""
    command: list[str] = Field(min_length=1)


DEFAULT_FITNESS_SCAN_ROOTS: tuple[str, ...] = ("implementation", "tests/component")


class FitnessConfig(StrictModel):
    scan_roots: list[str] = Field(default_factory=lambda: list(DEFAULT_FITNESS_SCAN_ROOTS))
    # Legacy [size_limits] of fitness.toml is accepted and ignored since 0.23.0.
    size_limits: dict[str, Any] | None = Field(default=None, exclude=True)
    security: SecurityFitnessConfig = Field(default_factory=SecurityFitnessConfig)
    boundary_rules: list[BoundaryRule] = Field(default_factory=list)
    pattern_rules: list[PatternRule] = Field(default_factory=list)
    command_checks: list[CommandCheckRule] = Field(default_factory=list)

    @field_validator("scan_roots")
    @classmethod
    def _roots_stay_inside_repo(cls, roots: list[str]) -> list[str]:
        for root in roots:
            parts = Path(root).parts
            if not root.strip() or Path(root).is_absolute() or ".." in parts:
                msg = f"scan_roots entry {root!r} must be a non-empty path inside the repository."
                raise ValueError(msg)
        return roots


DEFAULT_STAGING_EXCLUDES: tuple[str, ...] = (
    ".git",
    ".hg",
    ".svn",
    ".venv",
    "venv",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".tox",
    ".nox",
    ".hypothesis",
    ".cache",
    "node_modules",
    ".npm",
    ".pnpm-store",
    ".yarn",
    ".next",
    ".nuxt",
    ".svelte-kit",
    ".turbo",
    ".vite",
    ".parcel-cache",
    "target",
    ".gradle",
    ".mvn",
    "CMakeFiles",
    ".zig-cache",
    "zig-out",
    "_build",
    ".dart_tool",
)

CommandSpec = list[str] | list[list[str]]


class ReportGroup(StrictModel):
    name: str = Field(min_length=1)
    path: str = Field(min_length=1)


class ReportConfig(StrictModel):
    """`[implementation.report]`: files the project's own test step leaves for the PR report."""

    lcov: str = ""
    junit: list[str] = Field(default_factory=list)
    metrics: str = ""
    group_by: list[ReportGroup] = Field(default_factory=list)
    loc_paths: list[str] = Field(default_factory=list)
    test_globs: list[str] = Field(default_factory=list)


class SecurityConfig(StrictModel):
    """`[implementation.security]`: commands for the nightly advisory scan and the release SBOM."""

    advisories: list[str] = Field(default_factory=list)
    sbom: list[str] = Field(default_factory=list)
    sbom_file: str = ""

    @model_validator(mode="after")
    def _sbom_needs_file(self) -> SecurityConfig:
        if self.sbom and not self.sbom_file:
            msg = "implementation.security.sbom needs implementation.security.sbom_file"
            raise ValueError(msg)
        return self


class TicketTestFirst(StrictModel):
    """`[implementation.test_first]`: blind component tests before and at merge of a ticket."""

    enabled: bool = True
    labels: list[str] = Field(default_factory=lambda: ["type:slice"])
    # Merge gate scope. Empty means every PR that matches the trigger is checked.
    contract_paths: list[str] = Field(default_factory=list)
    waiver_label: str = "test-first:waived"


class ImplementationMeta(StrictModel):
    name: str = Field(min_length=1)
    language: str = "unconfigured"
    languages: list[str] = Field(default_factory=list)
    artifact: str = ""
    report: ReportConfig | None = None
    security: SecurityConfig | None = None
    test_first: TicketTestFirst = Field(default_factory=TicketTestFirst)

    @property
    def effective_languages(self) -> list[str]:
        if self.languages:
            return list(self.languages)
        if self.language and self.language != "unconfigured":
            return [self.language]
        return []

    @property
    def display_languages(self) -> str:
        langs = self.effective_languages
        return ", ".join(langs) if langs else "unconfigured"


class ImplementationStaging(StrictModel):
    exclude_dirs: list[str] = Field(default_factory=list)
    keep_dirs: list[str] = Field(default_factory=list)

    def effective_excludes(self) -> frozenset[str]:
        return (frozenset(DEFAULT_STAGING_EXCLUDES) | frozenset(self.exclude_dirs)) - frozenset(
            self.keep_dirs
        )


class ImplementationCommands(StrictModel):
    setup: CommandSpec = Field(default_factory=list)
    build: CommandSpec = Field(default_factory=list)
    unit_test: CommandSpec = Field(default_factory=list)
    component_test: CommandSpec = Field(default_factory=list)
    holdout_test: CommandSpec = Field(default_factory=list)
    lint: CommandSpec = Field(default_factory=list)
    format: CommandSpec = Field(default_factory=list)

    def steps(self, stage: str) -> list[list[str]]:
        raw: object = getattr(self, stage)
        if not isinstance(raw, list) or not raw:
            return []
        if isinstance(raw[0], str):
            return [[str(tok) for tok in raw]]
        result: list[list[str]] = []
        for item in raw:
            if isinstance(item, list) and item:
                result.append([str(tok) for tok in item])
        return result

    def has_ci_commands(self) -> bool:
        return any(
            bool(self.steps(s)) for s in ("setup", "lint", "build", "unit_test", "component_test")
        )


_ENV_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _check_bind_path(value: str) -> str:
    if not (value.startswith("/") or value.startswith("~/")):
        msg = f"{value!r}: use an absolute path or one starting with ~/ (the home of the operator)"
        raise ValueError(msg)
    return value


class ImplementationCache(StrictModel):
    """Build caches that live in the project: env var name -> directory in the main checkout."""

    env: dict[str, str] = Field(default_factory=dict)

    @field_validator("env")
    @classmethod
    def _check_env(cls, value: dict[str, str]) -> dict[str, str]:
        for name, rel in value.items():
            parts = PurePosixPath(rel).parts
            if not _ENV_NAME.match(name):
                raise ValueError(f"{name!r} is not an environment variable name")
            if (
                not rel
                or rel.startswith("/")
                or ".." in parts
                or PurePosixPath(rel).as_posix() != rel
            ):
                raise ValueError(f"{name}: {rel!r} must be a plain path inside the project")
        return value


class ImplementationRuntime(StrictModel):
    """Extra host paths and settings for the `bwrap` runtime.

    Paths start with `/` (same path in the sandbox) or `~/` (the operator's home on the host,
    /home/agent in the sandbox). A host path that does not exist is skipped.
    """

    bwrap_binds: list[str] = Field(default_factory=list)  # read-only
    bwrap_rw_binds: list[str] = Field(default_factory=list)
    path_prepend: list[str] = Field(default_factory=list)  # sandbox paths, front of PATH
    env: dict[str, str] = Field(default_factory=dict)  # values may start with ~/

    @field_validator("bwrap_binds", "bwrap_rw_binds", "path_prepend")
    @classmethod
    def _check_paths(cls, value: list[str]) -> list[str]:
        return [_check_bind_path(item) for item in value]

    @field_validator("env")
    @classmethod
    def _check_env(cls, value: dict[str, str]) -> dict[str, str]:
        for name in value:
            if not _ENV_NAME.match(name):
                raise ValueError(f"{name!r} is not an environment variable name")
        return value


class ImplementationProfile(StrictModel):
    implementation: ImplementationMeta
    staging: ImplementationStaging = Field(default_factory=ImplementationStaging)
    commands: ImplementationCommands = Field(default_factory=ImplementationCommands)
    cache: ImplementationCache = Field(default_factory=ImplementationCache)
    runtime: ImplementationRuntime = Field(default_factory=ImplementationRuntime)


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
    command: list[str] = Field(default_factory=list)


class HoldoutManifest(StrictModel):
    tests: list[HoldoutTestEntry] = Field(default_factory=list)


class HoldoutFeedback(StrictModel):
    test_id: str
    req_ids: list[str]
    status: Literal["passed", "failed", "skipped"]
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
