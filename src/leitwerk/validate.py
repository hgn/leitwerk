from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import yaml

from leitwerk.config import (
    factory_state_dir,
    load_budgets_config,
    load_fitness_config,
    load_implementation_profile,
    load_project_roles_config,
    load_role_cards,
    load_roles_config,
    parse_yaml_frontmatter,
)
from leitwerk.discovery import (
    DISCOVERY_DIR,
    INITIATIVES_DIR,
    RESEARCH_DIR,
    check_contract_links,
    validate_discovery,
)
from leitwerk.modelprofile import load_profiles, profile_file_errors
from leitwerk.models import (
    DEFAULT_STAGING_EXCLUDES,
    TOOL_NAMES,
    AdrFrontmatter,
    BaselineLock,
    ErrorClassesRegistry,
    ExperimentsRegistry,
    GlossaryFile,
    HlrFile,
    RequirementsFile,
)
from leitwerk.projectblocks import count_lines, project_block_lines

IGNORED_DIRS: frozenset[str] = frozenset(DEFAULT_STAGING_EXCLUDES)
ALLOWED_UNDERSCORE_NAMES: frozenset[str] = frozenset(
    {"__init__.py", "ISSUE_TEMPLATE", "PULL_REQUEST_TEMPLATE.md"}
)
FACTORY_OWNED_ROOTS: frozenset[str] = frozenset(
    {".agents", ".github", ".leitwerk", "specs", "factory", DISCOVERY_DIR}
)
_UNSAFE_SKILL_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("pipe-to-shell installer", re.compile(r"\b(curl|wget)\b[^\n|]*\|\s*(ba)?sh\b", re.I)),
    ("SSH private key read", re.compile(r"~/\.ssh/|/\.ssh/id_", re.I)),
    ("token exfiltration command", re.compile(r"\b(printenv|echo)\b[^\n]*(GH_TOKEN|GITHUB_TOKEN)")),
    ("credentials file read", re.compile(r"\.claude/\.credentials\.json", re.I)),
    ("destructive root wipe", re.compile(r"\brm\s+-rf\s+/\s*(?:$|[;&|])")),
)


@dataclass
class ValidationReport:
    errors: list[str] = field(default_factory=list)
    info: list[str] = field(default_factory=list)  # facts that never fail the check
    warnings: list[str] = field(default_factory=list)  # problems that do not fail the check
    checked_files: int = 0

    @property
    def ok(self) -> bool:
        return len(self.errors) == 0


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _check_line_limit(path: Path, max_lines: int, report: ValidationReport) -> None:
    if not path.is_file():
        report.errors.append(f"Required file missing: {path}")
        return
    report.checked_files += 1
    count = count_lines(path.read_text(encoding="utf-8"))
    if count > max_lines:
        report.errors.append(f"Line limit exceeded: {path} has {count} > {max_lines} lines")


def validate_filenames(repo_root: Path, report: ValidationReport) -> None:
    for dirpath, dirnames, filenames in os.walk(repo_root):
        dirnames[:] = sorted(d for d in dirnames if d not in IGNORED_DIRS)
        base = Path(dirpath)
        for name in sorted([*dirnames, *filenames]):
            path = base / name
            rel = path.relative_to(repo_root)
            is_factory_owned = len(rel.parts) == 1 or rel.parts[0] in FACTORY_OWNED_ROOTS
            if is_factory_owned and "_" in path.name and path.name not in ALLOWED_UNDERSCORE_NAMES:
                report.errors.append(f"Filename uses underscore (use hyphen): {rel.as_posix()}")
            if (
                len(rel.parts) >= 2
                and rel.parts[0] == "factory"
                and rel.parts[1] == "assets"
                and path.suffix.lower() in {".jpg", ".jpeg"}
            ):
                report.errors.append(f"Asset must be lossless PNG (not JPEG): {rel.as_posix()}")


def validate_prose_hygiene(repo_root: Path, report: ValidationReport) -> None:
    targets: list[Path] = [
        repo_root / "AGENTS.md",
        repo_root / "README.md",
        *sorted((repo_root / ".agents").rglob("*.md")),
        *sorted((repo_root / "specs").rglob("*.md")),
        # Research files quote fetched sources, which keep their own punctuation.
        *(
            p
            for p in sorted((repo_root / DISCOVERY_DIR).rglob("*.md"))
            if not p.is_relative_to(repo_root / RESEARCH_DIR)
        ),
        *sorted((repo_root / "factory").glob("*.md")),
    ]
    for path in targets:
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8")
        if "\u2014" in text or "\u2013" in text:
            rel = path.relative_to(repo_root).as_posix()
            report.errors.append(f"Disallowed em-dash or en-dash in {rel}")


def validate_claude_symlink(repo_root: Path, report: ValidationReport) -> None:
    link = repo_root / "CLAUDE.md"
    if link.is_symlink() and link.readlink() == Path("AGENTS.md"):
        return
    report.errors.append(
        "CLAUDE.md must be a symlink to AGENTS.md (merge a regular file into AGENTS.md, "
        "delete it, run `leitwerk upgrade`)"
    )


def validate_agents_and_budgets(repo_root: Path, report: ValidationReport) -> None:
    budgets = load_budgets_config(repo_root)
    limits = budgets.line_limits

    _check_line_limit(repo_root / "AGENTS.md", limits.agents_md, report)
    agents_md = repo_root / "AGENTS.md"
    if agents_md.is_file():
        used = project_block_lines(agents_md.read_text(encoding="utf-8"))
        if used > limits.agents_md_project:
            report.errors.append(
                f"Project blocks in AGENTS.md have {used} > {limits.agents_md_project} lines"
            )
    legacy_factory_readme = repo_root / "factory/README.md"
    if legacy_factory_readme.is_file() and limits.factory_readme_md is not None:
        _check_line_limit(legacy_factory_readme, limits.factory_readme_md, report)

    for rule_file in sorted((repo_root / ".agents/rules").glob("*.md")):
        _check_line_limit(rule_file, limits.rule_md, report)

    skills_dir = repo_root / ".agents/skills"
    available_skills: set[str] = set()
    for skill_dir in sorted(p for p in skills_dir.iterdir() if p.is_dir()):
        skill_md = skill_dir / "SKILL.md"
        _check_line_limit(skill_md, limits.skill_md, report)
        if not skill_md.is_file():
            continue
        try:
            fm, _ = parse_yaml_frontmatter(skill_md)
        except ValueError as exc:
            report.errors.append(str(exc))
            continue
        name = str(fm.get("name", ""))
        desc = str(fm.get("description", "")).strip()
        if name != skill_dir.name:
            report.errors.append(
                f"{skill_md}: frontmatter name '{name}' != directory '{skill_dir.name}'"
            )
        if not desc:
            report.errors.append(f"{skill_md}: frontmatter description missing")
        skill_text = skill_md.read_text(encoding="utf-8")
        for label, pattern in _UNSAFE_SKILL_PATTERNS:
            if pattern.search(skill_text):
                rel_skill = skill_md.relative_to(repo_root).as_posix()
                report.errors.append(f"AST10 unsafe skill pattern ({label}) in {rel_skill}")
        schema_json = skill_dir / "schema.json"
        if schema_json.is_file():
            report.checked_files += 1
            try:
                schema = json.loads(schema_json.read_text(encoding="utf-8"))
                if not isinstance(schema, dict) or "type" not in schema:
                    report.errors.append(f"{schema_json}: schema must be an object with 'type'")
            except Exception as exc:
                report.errors.append(f"{schema_json}: invalid JSON ({exc})")
        available_skills.add(skill_dir.name)

    for role_file in sorted((repo_root / ".agents/roles").glob("*.md")):
        _check_line_limit(role_file, limits.role_md, report)

    try:
        role_cards = load_role_cards(repo_root)
        roles_cfg = load_roles_config(repo_root)
    except Exception as exc:
        report.errors.append(f"Invalid role configuration: {exc}")
        return

    assigned_skills: set[str] = set()
    for role_name, card in role_cards.items():
        if role_name not in roles_cfg.roles:
            report.errors.append(f"Role '{role_name}' missing in factory/config/roles.toml")
        if not card.skills:
            report.errors.append(f"Role card '{role_name}' has no assigned skills")
        for path in sorted(set(card.mount_ro) & set(card.mount_rw)):
            report.errors.append(f"Role card '{role_name}' mounts '{path}' read-only and writable")
        for tool in sorted(set(card.tools) - set(TOOL_NAMES)):
            report.errors.append(f"Role card '{role_name}' lists unknown tool '{tool}'")
        if card.tools and "write" not in card.tools and card.mount_rw:
            report.errors.append(f"Role card '{role_name}' has no write tool but mounts rw paths")
        for path in sorted(set(card.hidden) & {*card.mount_ro, *card.mount_rw}):
            report.errors.append(f"Role card '{role_name}' hides and mounts '{path}'")
        for skill in card.skills:
            if skill not in available_skills:
                report.errors.append(f"Role card '{role_name}' references missing skill '{skill}'")
            else:
                assigned_skills.add(skill)

    for orphan_skill in sorted(available_skills - assigned_skills):
        report.errors.append(f"Orphan skill not assigned to any role: '{orphan_skill}'")

    for cfg_role in roles_cfg.roles:
        if cfg_role not in role_cards:
            report.errors.append(f"roles.toml defines unknown role '{cfg_role}'")

    report.errors.extend(roles_cfg.independence_errors())
    _validate_model_profiles(repo_root, report)


def _validate_model_profiles(repo_root: Path, report: ValidationReport) -> None:
    """Every profile must be valid on its own, so a broken one is caught in CI."""
    state_dir = factory_state_dir(repo_root)
    if not (state_dir / "config/model-profiles.toml").is_file():
        report.errors.append("Missing model-profiles.toml. Run `leitwerk upgrade` to create it.")
        return
    report.checked_files += 1
    try:
        data = load_profiles(state_dir)
        project = load_project_roles_config(repo_root)
    except ValueError as exc:
        report.errors.append(str(exc))
        return
    report.errors.extend(profile_file_errors(project, data))


def validate_specs(
    repo_root: Path, report: ValidationReport, *, check_baseline_lock: bool = True
) -> None:
    specs_dir = repo_root / "specs"
    budgets = load_budgets_config(repo_root)

    hlr_path = specs_dir / "hlr.yaml"
    req_path = specs_dir / "requirements.yaml"
    glossary_path = specs_dir / "glossary.yaml"
    spec_md_path = specs_dir / "spec.md"

    for required in (hlr_path, req_path, glossary_path, spec_md_path):
        if not required.is_file():
            report.errors.append(f"Required spec file missing: {required}")
            return
        report.checked_files += 1

    try:
        hlr_file = HlrFile.model_validate(yaml.safe_load(hlr_path.read_text(encoding="utf-8")))
        req_file = RequirementsFile.model_validate(
            yaml.safe_load(req_path.read_text(encoding="utf-8"))
        )
        glossary = GlossaryFile.model_validate(
            yaml.safe_load(glossary_path.read_text(encoding="utf-8"))
        )
    except Exception as exc:
        report.errors.append(f"Invalid spec YAML schema: {exc}")
        return

    hlr_ids = {item.id for item in hlr_file.hlr}
    req_ids: set[str] = set()
    covered_hlrs: set[str] = set()

    for req in req_file.requirements:
        if req.id in req_ids:
            report.errors.append(f"Duplicate requirement ID: {req.id}")
        req_ids.add(req.id)
        if req.parent_id not in hlr_ids:
            report.errors.append(
                f"{req.id}: parent_id '{req.parent_id}' not found in specs/hlr.yaml"
            )
        else:
            covered_hlrs.add(req.parent_id)

    report.errors.extend(check_contract_links(repo_root, hlr_file, req_file))

    if req_file.requirements:
        for missing in sorted(hlr_ids - covered_hlrs):
            report.errors.append(f"{missing} has no derived requirement in specs/requirements.yaml")

        spec_text = spec_md_path.read_text(encoding="utf-8")
        for req_id in sorted(req_ids):
            if req_id not in spec_text:
                report.errors.append(f"{req_id} is not referenced in specs/spec.md")

    forbidden = [
        (term.term, alias)
        for term in glossary.terms
        for alias in term.forbidden_aliases
        if alias.strip()
    ]
    if forbidden:
        scan_files = [hlr_path, req_path, spec_md_path, *sorted((specs_dir / "adr").glob("*.md"))]
        for scan_file in scan_files:
            if not scan_file.is_file() or scan_file.name == "README.md":
                continue
            content = scan_file.read_text(encoding="utf-8")
            for canonical, alias in forbidden:
                pattern = re.compile(rf"\b{re.escape(alias)}\b", re.IGNORECASE)
                if pattern.search(content):
                    report.errors.append(
                        f"Forbidden glossary alias '{alias}' in {scan_file.name} "
                        f"(use '{canonical}')"
                    )

    for adr_file in sorted((specs_dir / "adr").glob("[0-9][0-9][0-9][0-9]-*.md")):
        _check_line_limit(adr_file, budgets.line_limits.adr_md, report)
        try:
            fm, _ = parse_yaml_frontmatter(adr_file)
            AdrFrontmatter.model_validate(fm)
        except Exception as exc:
            report.errors.append(f"Invalid ADR ({adr_file.name}): {exc}")

    lock_path = specs_dir / "baseline.lock.json"
    if check_baseline_lock and lock_path.is_file():
        report.checked_files += 1
        try:
            lock = BaselineLock.model_validate(json.loads(lock_path.read_text(encoding="utf-8")))
        except Exception as exc:
            report.errors.append(f"Invalid baseline.lock.json: {exc}")
            return
        for rel_path, expected_hash in lock.files.items():
            target = repo_root / rel_path
            if not target.is_file():
                report.errors.append(f"Locked baseline file missing: {rel_path}")
            elif sha256_file(target) != expected_hash:
                report.errors.append(
                    f"Locked baseline file modified: {rel_path} (SHA-256 mismatch)"
                )


def check_discovery(repo_root: Path, report: ValidationReport) -> None:
    # Imported here: brief and research reach github, which imports this module.
    from leitwerk.brief import validate_briefs
    from leitwerk.research import validate_research

    if not (repo_root / DISCOVERY_DIR).is_dir():
        return
    errors, info = validate_discovery(repo_root)
    report.checked_files += sum(
        1 for name in ("vision.md", "events.yaml") if (repo_root / DISCOVERY_DIR / name).is_file()
    )
    report.errors.extend(errors)
    report.info.extend(info)
    briefs = sorted((repo_root / INITIATIVES_DIR).glob("*.md"))
    report.checked_files += len(briefs)
    report.errors.extend(validate_briefs(repo_root))
    research_files = sorted((repo_root / RESEARCH_DIR).glob("*.md"))
    report.checked_files += len(research_files)
    research_errors, research_warnings = validate_research(repo_root, today())
    report.errors.extend(research_errors)
    report.warnings.extend(research_warnings)


def today() -> date:
    """Calendar day for expiry checks; a function so tests can pin it."""
    return date.today()


def validate_registries(repo_root: Path, report: ValidationReport) -> None:
    state_dir = factory_state_dir(repo_root)
    implementation_profile_path = state_dir / "config/implementation.toml"
    if not implementation_profile_path.is_file():
        report.errors.append(f"Implementation profile missing: {implementation_profile_path}")
    else:
        report.checked_files += 1
        try:
            load_implementation_profile(repo_root)
        except Exception as exc:
            report.errors.append(f"Invalid implementation.toml: {exc}")

    fitness_path = state_dir / "config/fitness.toml"
    if fitness_path.is_file():
        report.checked_files += 1
        try:
            load_fitness_config(repo_root)
        except Exception as exc:
            report.errors.append(f"Invalid fitness.toml: {exc}")

    palette_path = state_dir / "config/diagram-palette.yaml"
    if palette_path.is_file():
        report.checked_files += 1
        try:
            palette = yaml.safe_load(palette_path.read_text(encoding="utf-8"))
            if not isinstance(palette, dict) or "colors" not in palette:
                report.errors.append("diagram-palette.yaml must define a 'colors' mapping")
        except Exception as exc:
            report.errors.append(f"Invalid diagram-palette.yaml: {exc}")

    for path, model_cls in (
        (state_dir / "registry/error-classes.yaml", ErrorClassesRegistry),
        (state_dir / "registry/experiments.yaml", ExperimentsRegistry),
    ):
        if not path.is_file():
            report.errors.append(f"Registry missing: {path}")
            continue
        report.checked_files += 1
        try:
            model_cls.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
        except Exception as exc:
            report.errors.append(f"Invalid registry ({path.name}): {exc}")


def validate_repo(repo_root: Path, *, check_baseline_lock: bool = True) -> ValidationReport:
    report = ValidationReport()
    validate_filenames(repo_root, report)
    validate_prose_hygiene(repo_root, report)
    validate_claude_symlink(repo_root, report)
    validate_agents_and_budgets(repo_root, report)
    validate_specs(repo_root, report, check_baseline_lock=check_baseline_lock)
    check_discovery(repo_root, report)
    validate_registries(repo_root, report)
    return report


def is_path_allowed_for_role(rel_path: str, allowed_rw: list[str]) -> bool:
    norm = Path(rel_path).as_posix()
    for prefix in allowed_rw:
        clean = Path(prefix).as_posix().strip("/")
        if norm == clean or norm.startswith(f"{clean}/"):
            return True
    return False


def validate_changed_paths(
    repo_root: Path,
    role: str,
    changed_files: list[str],
) -> list[str]:
    if role == "human":
        return []
    cards = load_role_cards(repo_root)
    if role not in cards:
        return [f"Unknown role: {role}"]
    allowed_rw = cards[role].mount_rw
    violations: list[str] = []
    for rel in changed_files:
        if not is_path_allowed_for_role(rel, allowed_rw):
            violations.append(
                f"Path guard violated: role '{role}' cannot modify '{rel}' "
                f"(allowed: {allowed_rw or 'none'})"
            )
    return violations


def validate_git_diff(repo_root: Path, role: str, base: str, head: str) -> list[str]:
    proc = subprocess.run(
        ["git", "-C", str(repo_root), "diff", "--name-only", f"{base}..{head}"],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        return [f"git diff failed: {proc.stderr.strip()}"]
    changed = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
    if role == "implementer":
        return _validate_ticket_commits(repo_root, base, head, changed)
    return validate_changed_paths(repo_root, role, changed)


def _validate_ticket_commits(
    repo_root: Path, base: str, head: str, changed: list[str]
) -> list[str]:
    """A ticket PR carries implementer commits and the blind component-test-author commits.

    Each commit must stay inside one of the two roles' paths, so test and code never mix.
    """
    cards = load_role_cards(repo_root)
    author = cards.get("component-test-author")
    if author is None or not author.mount_rw:
        return validate_changed_paths(repo_root, "implementer", changed)
    log = subprocess.run(
        [
            "git",
            "-C",
            str(repo_root),
            "log",
            "--no-merges",
            "--name-only",
            "--format=%x00%H",
            f"{base}..{head}",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if log.returncode != 0:
        return [f"git log failed: {log.stderr.strip()}"]
    violations: list[str] = []
    for chunk in log.stdout.split("\0")[1:]:
        sha, *files = [line.strip() for line in chunk.splitlines() if line.strip()]
        if files and all(is_path_allowed_for_role(f, author.mount_rw) for f in files):
            continue
        violations.extend(
            f"{item} in commit {sha[:12]}"
            for item in validate_changed_paths(repo_root, "implementer", files)
        )
    return violations
