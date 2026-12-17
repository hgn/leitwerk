from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import tempfile
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from leitwerk import __version__
from leitwerk.cachemigrate import migrate_build_cache
from leitwerk.config import (
    ensure_agents_md_project_key,
    ensure_discovery_roles,
    ensure_researcher_role,
    ensure_usage_table,
    factory_state_dir,
    remove_family_keys,
)
from leitwerk.discovery import RENDERED_TEMPLATES
from leitwerk.gitcommit import git_commit, off_hours_enabled
from leitwerk.github import FACTORY_LABELS, init_github_labels
from leitwerk.implementation import build_layered_images
from leitwerk.journal import ensure_journal_files
from leitwerk.mergegate import apply_protection, default_branch
from leitwerk.modelprofile import GITIGNORE_LINE, legacy_files, load_local
from leitwerk.models import (
    PLANNED_FORGES,
    SUPPORTED_FORGES,
    ForgeBackend,
    RuntimeBackend,
)
from leitwerk.phase import legacy_phase, migrate_phase_settings, set_phase
from leitwerk.phasechecks import record_path, save_phase_checks, seed_record
from leitwerk.projectblocks import (
    BEGIN,
    END,
    adopt_layout_lines,
    canonical,
    extra_layout_lines,
    merge_project_parts,
    migrate_role_card,
)
from leitwerk.qualitycheck import built_requirements
from leitwerk.runtime import update_runtime_config

TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"
DEFAULT_LEITWERK_REPO = "hgn/leitwerk"
DEFAULT_LEITWERK_REF = f"v{__version__}"


@dataclass
class ScaffoldReport:
    created: list[str] = field(default_factory=list)
    updated: list[str] = field(default_factory=list)
    skipped_existing: list[str] = field(default_factory=list)
    skipped_modified: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _managed_hash(rel_dst: str, data: bytes) -> str:
    """Markdown hashes ignore the project parts, so a project edit there is no local change."""
    if rel_dst.endswith(".md"):
        return _sha256_bytes(canonical(data.decode("utf-8")).encode("utf-8"))
    return _sha256_bytes(data)


# Managed files that a release renamed. An unmodified old copy is removed on upgrade.
RETIRED_MANAGED_FILES = (
    ".agents/skills/review-pilot-exit/SKILL.md",
    ".agents/skills/review-pilot-exit/schema.json",
)


def _retired_skill_names(prev_hashes: dict[str, str], shipped: set[str]) -> frozenset[str]:
    """Skills that an earlier release wrote (manifest) or renamed and that no template ships."""
    names = {
        rel.split("/")[2]
        for rel in [*prev_hashes, *RETIRED_MANAGED_FILES]
        if rel.startswith(".agents/skills/") and rel.count("/") >= 3
    }
    return frozenset(n for n in names if f".agents/skills/{n}/SKILL.md" not in shipped)


def _retire_managed_files(
    root: Path,
    prev_hashes: dict[str, str],
    new_hashes: dict[str, str],
    force: bool,
    report: ScaffoldReport,
    shipped: set[str],
) -> None:
    retired = sorted(
        {rel for rel in prev_hashes if rel.startswith(".agents/skills/")}
        | set(RETIRED_MANAGED_FILES)
    )
    for rel in retired:
        if rel in shipped:
            continue
        path = root / rel
        if not path.is_file():
            new_hashes.pop(rel, None)
            continue
        skill = path.parent.name
        if any(
            skill in card.read_text(encoding="utf-8")
            for card in (root / ".agents/roles").glob("*.md")
        ):
            # A role card that was edited locally may still name the old skill.
            report.notes.append(f"Kept {rel}: a role card still names the skill `{skill}`.")
            continue
        known = prev_hashes.get(rel)
        if force or (known is not None and _managed_hash(rel, path.read_bytes()) == known):
            path.unlink()
            new_hashes.pop(rel, None)
            if not any(path.parent.iterdir()):
                path.parent.rmdir()
            report.notes.append(f"Removed {rel} (replaced in this release).")
        else:
            report.notes.append(f"Kept {rel}: it was modified. It is no longer used; delete it.")


def _seed_phase_checks(root: Path, old_phase: str | None, report: ScaffoldReport) -> None:
    """Create phase-checks.yaml (0.24.0): every element counts as concept checked.

    A project in `maintain` also gets the quality pass for every built REQ; a project in
    `develop` or `pilot` gets none. Without GitHub the built REQs are unknown, so a maintain
    project waits for the next upgrade instead of getting a wrong record.
    """
    if record_path(root).is_file():
        return
    phase = old_phase or str(load_local(factory_state_dir(root)).get("phase", ""))
    built: list[str] = []
    if phase == "maintain":
        try:
            built = built_requirements(root)
        except (RuntimeError, ValueError, OSError) as exc:
            detail = str(exc).splitlines()[0] if str(exc) else type(exc).__name__
            report.notes.append(
                f"Did not create .leitwerk/phase-checks.yaml: the built REQs need GitHub "
                f"({detail}). "
                "Run `leitwerk upgrade` again when GitHub is reachable."
            )
            return
    checks = seed_record(root, quality_for=built)
    save_phase_checks(root, checks)
    report.created.append(record_path(root).relative_to(root).as_posix())
    report.notes.append(
        f"Created phase-checks.yaml: {len(checks.concept)} element(s) count as concept checked; "
        + (
            f"quality pass for {len(checks.quality)} built REQ(s)."
            if phase == "maintain"
            else "no quality pass yet."
        )
    )


def _slugify_image_name(name: str) -> str:
    slug = re.sub(r"[^a-z0-9-]+", "-", name.lower()).strip("-")
    return slug or "leitwerk"


def _detect_git_hash(target_dir: Path) -> str:
    proc = subprocess.run(
        ["git", "-C", str(target_dir), "rev-parse", "--show-object-format"],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode == 0 and proc.stdout.strip() in {"sha1", "sha256"}:
        return proc.stdout.strip()
    return "sha1"


def _is_git_repo(target_dir: Path) -> bool:
    proc = subprocess.run(
        ["git", "-C", str(target_dir), "rev-parse", "--is-inside-work-tree"],
        capture_output=True,
        text=True,
        check=False,
    )
    return proc.returncode == 0 and proc.stdout.strip() == "true"


CACHE_GITIGNORE_LINE = ".cache/"
CLAUDE_LINK = "CLAUDE.md"
CLAUDE_LINK_TARGET = "AGENTS.md"


def _ensure_claude_symlink(root: Path, report: ScaffoldReport, hashes: dict[str, str]) -> None:
    """Link CLAUDE.md to AGENTS.md; never replace a regular file the user wrote."""
    link = root / CLAUDE_LINK
    if link.is_symlink():
        if link.readlink() != Path(CLAUDE_LINK_TARGET):
            link.unlink()
            link.symlink_to(CLAUDE_LINK_TARGET)
            report.updated.append(CLAUDE_LINK)
    elif link.exists():
        report.notes.append(
            f"WARNING: {CLAUDE_LINK} is a regular file and was left alone. Merge it into "
            f"{CLAUDE_LINK_TARGET}, delete it, and run `leitwerk upgrade` to create the symlink."
        )
        return
    else:
        link.symlink_to(CLAUDE_LINK_TARGET)
        report.created.append(CLAUDE_LINK)
    # The manifest tracks the link by the hash of its target path.
    hashes[CLAUDE_LINK] = _sha256_bytes(CLAUDE_LINK_TARGET.encode("utf-8"))


def _is_project_template(path: Path) -> bool:
    return path.is_file() and path.name not in RENDERED_TEMPLATES


def _render_template(src: Path, tokens: dict[str, str]) -> bytes:
    raw = src.read_bytes()
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw
    for key, val in tokens.items():
        text = text.replace(f"{{{{{key}}}}}", val)
    return text.encode("utf-8")


def _ensure_operator_journal(root: Path, report: ScaffoldReport) -> None:
    has_attributes = (root / ".gitattributes").is_file()
    for path in ensure_journal_files(root):
        if path == ".gitattributes" and has_attributes:
            report.updated.append(path)
        else:
            report.created.append(path)


def _ensure_local_ignored(root: Path, report: ScaffoldReport) -> None:
    """Workstation state must never be committed: the model profile and the local build caches."""
    path = root / ".gitignore"
    text = path.read_text(encoding="utf-8") if path.is_file() else ""
    for line in (GITIGNORE_LINE, CACHE_GITIGNORE_LINE):
        have = text.splitlines()
        if line in have or (line == CACHE_GITIGNORE_LINE and f"/{line}" in have):
            continue
        text += ("" if not text or text.endswith("\n") else "\n") + f"{line}\n"
        path.write_text(text, encoding="utf-8")
        report.notes.append(f"Added {line} to .gitignore.")


def _collect_managed_templates() -> list[tuple[Path, str]]:
    pairs: list[tuple[Path, str]] = [
        (TEMPLATES_DIR / "root/AGENTS.md", "AGENTS.md"),
        (TEMPLATES_DIR / "config/diagram-palette.yaml", ".leitwerk/config/diagram-palette.yaml"),
    ]
    for src_sub, dst_prefix in (
        ("agents", ".agents"),
        ("containers", ".leitwerk/containers"),
        ("github/ISSUE_TEMPLATE", ".github/ISSUE_TEMPLATE"),
        ("github/workflows", ".github/workflows"),
    ):
        base = TEMPLATES_DIR / src_sub
        if not base.is_dir():
            continue
        for item in sorted(p for p in base.rglob("*") if p.is_file()):
            rel = item.relative_to(base).as_posix()
            if src_sub == "containers" and rel == "Containerfile.toolchain":
                continue
            pairs.append((item, f"{dst_prefix}/{rel}"))
    pairs.append(
        (TEMPLATES_DIR / "github/PULL_REQUEST_TEMPLATE.md", ".github/PULL_REQUEST_TEMPLATE.md")
    )
    return pairs


def _collect_project_owned_templates() -> list[tuple[Path, str]]:
    pairs: list[tuple[Path, str]] = [
        (TEMPLATES_DIR / "root/README.md", "README.md"),
        (TEMPLATES_DIR / "root/implementation-readme.md", "implementation/README.md"),
        (TEMPLATES_DIR / "root/component-readme.md", "tests/component/README.md"),
        (TEMPLATES_DIR / "root/error-classes.yaml", ".leitwerk/registry/error-classes.yaml"),
        (TEMPLATES_DIR / "root/experiments.yaml", ".leitwerk/registry/experiments.yaml"),
        (TEMPLATES_DIR / "github/CODEOWNERS", ".github/CODEOWNERS"),
        (
            TEMPLATES_DIR / "containers/Containerfile.toolchain",
            ".leitwerk/containers/Containerfile.toolchain",
        ),
    ]
    for cfg in (
        "roles.toml",
        "budgets.toml",
        "implementation.toml",
        "fitness.toml",
        "model-profiles.toml",
        "ratchet.json",
    ):
        pairs.append((TEMPLATES_DIR / "config" / cfg, f".leitwerk/config/{cfg}"))
    specs_base = TEMPLATES_DIR / "specs"
    if specs_base.is_dir():
        for item in sorted(p for p in specs_base.rglob("*") if p.is_file()):
            rel = item.relative_to(specs_base).as_posix()
            pairs.append((item, f"specs/{rel}"))
    discovery_base = TEMPLATES_DIR / "discovery"
    for item in sorted(p for p in discovery_base.rglob("*") if _is_project_template(p)):
        pairs.append((item, f"discovery/{item.relative_to(discovery_base).as_posix()}"))
    return pairs


def _write_version_toml(
    target_dir: Path,
    *,
    project_name: str,
    codeowner: str,
    leitwerk_repo: str,
    leitwerk_ref: str,
    git_hash: str,
    runtime: str = "podman",
    forge: str = "github",
) -> None:
    content = (
        "# Managed by leitwerk init / upgrade.\n"
        f'leitwerk_version = "{__version__}"\n'
        f'leitwerk_repo = "{leitwerk_repo}"\n'
        f'leitwerk_ref = "{leitwerk_ref}"\n'
        f'git_hash = "{git_hash}"\n'
        f'project_name = "{project_name}"\n'
        f'codeowner = "{codeowner}"\n'
        f'runtime = "{runtime}"\n'
        f'forge = "{forge}"\n'
    )
    path = target_dir / ".leitwerk/version.toml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def _write_managed_manifest(target_dir: Path, hashes: dict[str, str]) -> None:
    path = target_dir / ".leitwerk/managed-files.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"leitwerk_version": __version__, "files": dict(sorted(hashes.items()))}
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def ensure_holdout_branch(target_dir: Path) -> str:
    """Create isolated orphan branch holdout/main if absent in a Git repo."""
    if not _is_git_repo(target_dir):
        return "Skipped holdout/main (not a Git repository yet)."
    check = subprocess.run(
        ["git", "-C", str(target_dir), "show-ref", "--verify", "refs/heads/holdout/main"],
        capture_output=True,
        text=True,
        check=False,
    )
    if check.returncode == 0:
        return "Orphan branch holdout/main already exists."

    wt_dir = Path(tempfile.mkdtemp(prefix="leitwerk-holdout-init-"))
    try:
        add_proc = subprocess.run(
            [
                "git",
                "-C",
                str(target_dir),
                "worktree",
                "add",
                "--orphan",
                "-b",
                "holdout/main",
                str(wt_dir),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        if add_proc.returncode != 0:
            return f"Could not create holdout/main automatically: {add_proc.stderr.strip()}"
        (wt_dir / "manifest.yaml").write_bytes(
            (TEMPLATES_DIR / "root/holdout-manifest.yaml").read_bytes()
        )
        (wt_dir / "tests").mkdir(parents=True, exist_ok=True)
        (wt_dir / "tests/README.md").write_text(
            "# Holdout Tests\n\nLocked end-to-end acceptance tests isolated from main.\n",
            encoding="utf-8",
        )
        subprocess.run(["git", "-C", str(wt_dir), "add", "-A"], check=True)
        git_commit(
            wt_dir,
            ["-s", "-m", "holdout: initialize orphan branch"],
            off_hours=off_hours_enabled(target_dir),
        )
        return "Created isolated orphan branch holdout/main with empty manifest.yaml."
    finally:
        subprocess.run(
            ["git", "-C", str(target_dir), "worktree", "remove", "--force", str(wt_dir)],
            capture_output=True,
            text=True,
            check=False,
        )
        shutil.rmtree(wt_dir, ignore_errors=True)


def build_project_containers(target_dir: Path) -> list[str]:
    return build_layered_images(target_dir, runtime="podman", target="all")


def _normalize_owner(owner: str, forge: str) -> str:
    cleaned = owner.strip()
    if not cleaned:
        return "@owner"
    if forge == "github" and not cleaned.startswith("@"):
        return f"@{cleaned}"
    return cleaned


def init_project(
    target_dir: Path,
    *,
    project_name: str | None = None,
    owner: str | None = None,
    codeowner: str = "@owner",
    runtime: RuntimeBackend = "podman",
    forge: ForgeBackend = "github",
    leitwerk_repo: str = DEFAULT_LEITWERK_REPO,
    leitwerk_ref: str = DEFAULT_LEITWERK_REF,
    git_hash: str | None = None,
    setup_forge: bool = False,
    protect_branch: bool = False,
    with_github: bool = False,
    build_containers: bool = False,
) -> ScaffoldReport:
    """Bootstrap a complete Leitwerk factory shell inside target_dir (pure Python)."""
    if forge in PLANNED_FORGES:
        msg = (
            f"Forge '{forge}' is not yet implemented "
            f"(supported today: {', '.join(SUPPORTED_FORGES)})."
        )
        raise ValueError(msg)
    if forge not in SUPPORTED_FORGES:
        msg = f"Unknown forge '{forge}'. Supported: {', '.join(SUPPORTED_FORGES)}."
        raise ValueError(msg)

    root = target_dir.resolve()
    root.mkdir(parents=True, exist_ok=True)
    resolved_name = project_name or root.name
    resolved_owner = _normalize_owner(owner if owner is not None else codeowner, forge)
    resolved_hash = git_hash or _detect_git_hash(root)
    tokens = {
        "project_name": resolved_name,
        "project_slug": _slugify_image_name(resolved_name),
        "codeowner": resolved_owner,
        "forge_owner_login": resolved_owner.lstrip("@"),
        "runtime": runtime,
        "forge": forge,
        "leitwerk_repo": leitwerk_repo,
        "leitwerk_ref": leitwerk_ref,
        "leitwerk_version": __version__,
        "git_hash": resolved_hash,
    }

    report = ScaffoldReport()
    managed_hashes: dict[str, str] = {}

    for src, rel_dst in _collect_managed_templates():
        data = _render_template(src, tokens)
        dst = root / rel_dst
        dst.parent.mkdir(parents=True, exist_ok=True)
        existed = dst.is_file()
        dst.write_bytes(data)
        if rel_dst.endswith(".sh"):
            dst.chmod(0o755)
        managed_hashes[rel_dst] = _managed_hash(rel_dst, data)
        if existed:
            report.updated.append(rel_dst)
        else:
            report.created.append(rel_dst)

    for src, rel_dst in _collect_project_owned_templates():
        dst = root / rel_dst
        if dst.is_file():
            report.skipped_existing.append(rel_dst)
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(_render_template(src, tokens))
        report.created.append(rel_dst)

    _ensure_claude_symlink(root, report, managed_hashes)
    _ensure_local_ignored(root, report)
    _ensure_operator_journal(root, report)

    # Ensure budgets.toml reflects the requested runtime even when re-running init.
    if ".leitwerk/config/budgets.toml" in report.skipped_existing:
        update_runtime_config(root, runtime=runtime)

    # Seed newly introduced project-owned templates for repos upgraded from earlier versions.
    for src_rel, dst_rel in (
        ("containers/Containerfile.toolchain", ".leitwerk/containers/Containerfile.toolchain"),
        ("config/fitness.toml", ".leitwerk/config/fitness.toml"),
        ("config/model-profiles.toml", ".leitwerk/config/model-profiles.toml"),
    ):
        seed_dst = root / dst_rel
        seed_src = TEMPLATES_DIR / src_rel
        if not seed_dst.is_file() and seed_src.is_file():
            seed_dst.parent.mkdir(parents=True, exist_ok=True)
            seed_dst.write_bytes(_render_template(seed_src, tokens))
            report.created.append(dst_rel)

    if ".leitwerk/config/budgets.toml" not in report.skipped_existing:
        # A new project starts by designing it. A re-run keeps the phase the checkout has.
        set_phase(root, "concept")
        report.notes.append(
            "Set the phase of this checkout to concept (a new project starts by designing). "
            "Switch with `leitwerk phase develop` when the concept is ready."
        )

    _write_version_toml(
        root,
        project_name=resolved_name,
        codeowner=resolved_owner,
        leitwerk_repo=leitwerk_repo,
        leitwerk_ref=leitwerk_ref,
        git_hash=resolved_hash,
        runtime=runtime,
        forge=forge,
    )
    _write_managed_manifest(root, managed_hashes)
    report.notes.append(f"Execution runtime: {runtime} | Control plane forge: {forge}.")
    report.notes.append(ensure_holdout_branch(root))

    if (setup_forge or with_github) and forge == "github":
        gh_errors = init_github_labels(root)
        if gh_errors:
            report.notes.append("GitHub labels had errors: " + "; ".join(gh_errors))
        else:
            report.notes.append(f"Configured all {len(FACTORY_LABELS)} Leitwerk GitHub labels.")

    if protect_branch and forge == "github":
        try:
            apply_protection(root, default_branch(root))
            report.notes.append("Protected the default branch (PR and review gate required).")
        except RuntimeError as exc:
            report.notes.append(f"Branch protection failed (run `leitwerk protect` later): {exc}")

    if build_containers:
        report.notes.extend(build_project_containers(root))

    return report


def _upgrade_markdown(
    rel_dst: str,
    template_data: bytes,
    dst: Path,
    expected_old: str | None,
    force: bool,
    adopt_extra_lines: bool,
    report: ScaffoldReport,
    retired_skills: frozenset[str] = frozenset(),
) -> bytes | None:
    """The bytes to write for a managed Markdown file, or None when it must stay as it is.

    Project blocks and project keys are carried over from the file on disk. Only changes
    outside of them count as local modifications.
    """
    new_text = template_data.decode("utf-8")
    cur_text = dst.read_text(encoding="utf-8")
    seed = ""

    def is_clean(text: str) -> bool:
        cur_canon = canonical(text)
        return (
            force
            or expected_old is None
            or _sha256_bytes(cur_canon.encode("utf-8")) == expected_old
            or cur_canon == canonical(new_text)
        )

    if rel_dst.startswith(".agents/roles/") and (force or not is_clean(cur_text)):
        # Under --force the body is replaced anyway, so extra list entries must move first.
        migrated = migrate_role_card(
            cur_text, new_text, strict=not force, retired_skills=retired_skills
        )
        if migrated is not None:
            cur_text = migrated[0]
            if migrated[1]:
                moved = "; ".join(f"{k}: {', '.join(v)}" for k, v in sorted(migrated[1].items()))
                report.notes.append(f"{rel_dst}: moved extra entries into project keys ({moved}).")
            if migrated[2]:
                gone = ", ".join(migrated[2])
                report.notes.append(f"{rel_dst}: dropped retired skills ({gone}).")
        elif migrate_role_card(cur_text, new_text, strict=False, retired_skills=retired_skills):
            report.notes.append(
                f"{rel_dst}: has extra list entries and other changes. `--force` replaces the "
                "card and keeps the extra entries in the project keys."
            )
    if rel_dst == "AGENTS.md" and not is_clean(cur_text):
        extras = extra_layout_lines(cur_text, new_text)
        adopted = adopt_layout_lines(cur_text, new_text) if adopt_extra_lines else None
        if adopted is not None and is_clean(adopted[0]):
            cur_text, seed = adopted
            report.notes.append(f"AGENTS.md: moved {len(extras)} layout line(s) into the block.")
        elif extras:
            listed = " | ".join(extras)
            report.notes.append(
                f"AGENTS.md has layout lines the template does not: {listed}. Move them "
                f"between the {BEGIN} and {END} markers, or run "
                "`leitwerk upgrade --adopt-extra-lines`."
            )
    if not is_clean(cur_text):
        report.skipped_modified.append(rel_dst)
        return None

    merged = merge_project_parts(new_text, cur_text, seed)
    if merged is None:
        if not force:
            report.skipped_modified.append(rel_dst)
            report.notes.append(
                f"{rel_dst}: the number of project blocks differs from the template."
            )
            return None
        merged = new_text
    return merged.encode("utf-8")


def upgrade_project(
    target_dir: Path,
    *,
    leitwerk_ref: str | None = None,
    force: bool = False,
    adopt_extra_lines: bool = False,
) -> ScaffoldReport:
    """Upgrade Leitwerk-managed files, leaving specs, implementation code and skills alone."""
    root = target_dir.resolve()
    version_path = root / ".leitwerk/version.toml"
    manifest_path = root / ".leitwerk/managed-files.json"
    if not version_path.is_file():
        msg = f"Not a Leitwerk project ({version_path} missing). Run 'leitwerk init' first."
        raise FileNotFoundError(msg)

    meta = tomllib.loads(version_path.read_text(encoding="utf-8"))
    project_name = str(meta.get("project_name", root.name))
    codeowner = str(meta.get("codeowner", "@owner"))
    leitwerk_repo = str(meta.get("leitwerk_repo", DEFAULT_LEITWERK_REPO))
    resolved_ref = leitwerk_ref or DEFAULT_LEITWERK_REF
    git_hash = str(meta.get("git_hash", _detect_git_hash(root)))
    saved_runtime = str(meta.get("runtime", "podman"))
    saved_forge = str(meta.get("forge", "github"))

    prev_hashes: dict[str, str] = {}
    if manifest_path.is_file():
        raw_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if isinstance(raw_manifest, dict) and isinstance(raw_manifest.get("files"), dict):
            prev_hashes = {str(k): str(v) for k, v in raw_manifest["files"].items()}

    tokens = {
        "project_name": project_name,
        "project_slug": _slugify_image_name(project_name),
        "codeowner": codeowner,
        "forge_owner_login": codeowner.lstrip("@"),
        "runtime": saved_runtime,
        "forge": saved_forge,
        "leitwerk_repo": leitwerk_repo,
        "leitwerk_ref": resolved_ref,
        "leitwerk_version": __version__,
        "git_hash": git_hash,
    }

    report = ScaffoldReport()
    new_hashes: dict[str, str] = dict(prev_hashes)

    templates = list(_collect_managed_templates())
    shipped = {rel for _, rel in templates}
    retired_skills = _retired_skill_names(prev_hashes, shipped)
    for src, rel_dst in templates:
        data = _render_template(src, tokens)
        new_sha = _managed_hash(rel_dst, data)
        dst = root / rel_dst

        if not dst.is_file():
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(data)
            if rel_dst.endswith(".sh"):
                dst.chmod(0o755)
            new_hashes[rel_dst] = new_sha
            report.created.append(rel_dst)
            continue

        if rel_dst.endswith(".md"):
            merged = _upgrade_markdown(
                rel_dst,
                data,
                dst,
                prev_hashes.get(rel_dst),
                force,
                adopt_extra_lines,
                report,
                retired_skills,
            )
            if merged is None:
                continue
            data = merged
        else:
            cur_sha = _sha256_bytes(dst.read_bytes())
            if cur_sha == new_sha:
                new_hashes[rel_dst] = new_sha
                continue
            expected_old = prev_hashes.get(rel_dst)
            if not force and expected_old is not None and cur_sha != expected_old:
                report.skipped_modified.append(rel_dst)
                continue

        new_hashes[rel_dst] = new_sha
        if data == dst.read_bytes():
            continue
        dst.write_bytes(data)
        if rel_dst.endswith(".sh"):
            dst.chmod(0o755)
        report.updated.append(rel_dst)

    _ensure_claude_symlink(root, report, new_hashes)
    _ensure_local_ignored(root, report)
    _ensure_operator_journal(root, report)

    # Seed newly introduced project-owned templates for repos upgraded from earlier versions.
    for src_rel, dst_rel in (
        ("containers/Containerfile.toolchain", ".leitwerk/containers/Containerfile.toolchain"),
        ("config/fitness.toml", ".leitwerk/config/fitness.toml"),
        ("config/model-profiles.toml", ".leitwerk/config/model-profiles.toml"),
    ):
        seed_dst = root / dst_rel
        seed_src = TEMPLATES_DIR / src_rel
        if not seed_dst.is_file() and seed_src.is_file():
            seed_dst.parent.mkdir(parents=True, exist_ok=True)
            seed_dst.write_bytes(_render_template(seed_src, tokens))
            report.created.append(dst_rel)

    discovery_base = TEMPLATES_DIR / "discovery"
    for item in sorted(p for p in discovery_base.rglob("*") if _is_project_template(p)):
        rel_dst = f"discovery/{item.relative_to(discovery_base).as_posix()}"
        if not (root / rel_dst).is_file():
            (root / rel_dst).parent.mkdir(parents=True, exist_ok=True)
            (root / rel_dst).write_bytes(_render_template(item, tokens))
            report.created.append(rel_dst)

    if (factory_state_dir(root) / "config/roles.toml").is_file() and remove_family_keys(root):
        report.notes.append("Removed `family` keys from roles.toml (independence is per model).")

    if (factory_state_dir(root) / "config/roles.toml").is_file() and ensure_discovery_roles(root):
        report.notes.append("Added the discoverer and discovery-auditor roles to roles.toml.")

    if (factory_state_dir(root) / "config/roles.toml").is_file() and ensure_researcher_role(root):
        report.notes.append("Added the researcher role to roles.toml.")

    legacy = legacy_files(factory_state_dir(root))
    if legacy:
        names = ", ".join(p.name for p in legacy)
        report.notes.append(
            f"{names} still name models as adapter, model and effort. They keep working. "
            "Run `leitwerk model-profile --migrate` to rewrite them to model specs "
            "(maker:model@effort/harness); both files are project-owned and left as they are."
        )

    _retire_managed_files(root, prev_hashes, new_hashes, force, report, shipped)

    old_phase = legacy_phase(root)
    if (factory_state_dir(root) / "config/budgets.toml").is_file():
        report.notes.extend(migrate_phase_settings(root))
        if ensure_usage_table(root):
            report.notes.append("Added [usage] table to budgets.toml (default: 30 days).")
        if ensure_agents_md_project_key(root):
            report.notes.append(
                "Added agents_md_project = 40 to [line_limits] in budgets.toml "
                "(cap for the AGENTS.md project blocks)."
            )

    _seed_phase_checks(root, old_phase, report)
    report.notes.extend(migrate_build_cache(root))

    _write_version_toml(
        root,
        project_name=project_name,
        codeowner=codeowner,
        leitwerk_repo=leitwerk_repo,
        leitwerk_ref=resolved_ref,
        git_hash=git_hash,
        runtime=saved_runtime,
        forge=saved_forge,
    )
    _write_managed_manifest(root, new_hashes)
    return report
