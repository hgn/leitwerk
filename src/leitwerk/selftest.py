from __future__ import annotations

import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from leitwerk.config import factory_state_dir, load_budgets_config, load_role_cards
from leitwerk.gates import run_entry_gate, run_exit_gate, run_ticket_gate
from leitwerk.loop import StrikeTracker, TicketNode, select_next_ticket
from leitwerk.podman import (
    FORBIDDEN_ENV_KEYS,
    apply_verified_changes,
    build_podman_command,
    podman_available,
    stage_workspace,
)
from leitwerk.ratchet import evaluate_ratchet, update_ratchet
from leitwerk.runtime import (
    build_bwrap_command,
    build_unboxed_plan,
    bwrap_available,
    make_writable_tree,
)
from leitwerk.scaffold import TEMPLATES_DIR
from leitwerk.validate import validate_changed_paths, validate_repo


@dataclass(frozen=True)
class SelfTestCheck:
    name: str
    status: str
    detail: str


def _clone_minimal_repo(src_root: Path, dst_root: Path) -> None:
    state_rel = factory_state_dir(src_root).relative_to(src_root).as_posix()
    for rel in (
        "AGENTS.md",
        "README.md",
        ".agents",
        "specs",
        f"{state_rel}/config",
        f"{state_rel}/registry",
    ):
        src = src_root / rel
        dst = dst_root / rel
        if src.is_file():
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
        elif src.is_dir():
            shutil.copytree(src, dst, dirs_exist_ok=True)
    (dst_root / "CLAUDE.md").symlink_to("AGENTS.md")
    legacy_readme = src_root / "factory/README.md"
    if legacy_readme.is_file():
        (dst_root / "factory").mkdir(parents=True, exist_ok=True)
        shutil.copy2(legacy_readme, dst_root / "factory/README.md")
    (dst_root / "implementation").mkdir(parents=True, exist_ok=True)
    (dst_root / "tests/component").mkdir(parents=True, exist_ok=True)
    # Remove any real baseline lock so synthetic selftest mutations validate cleanly.
    lock_file = dst_root / "specs/baseline.lock.json"
    if lock_file.is_file():
        lock_file.unlink()
    # The synthetic repo has no component tests or coverage, so the project's real ratchet floors
    # would read as regressions. Start from the packaged template floors instead.
    shutil.copy2(
        TEMPLATES_DIR / "config/ratchet.json",
        dst_root / state_rel / "config/ratchet.json",
    )


def run_selftest(repo_root: Path, *, allow_no_podman: bool = False) -> list[SelfTestCheck]:
    results: list[SelfTestCheck] = []
    cards = load_role_cards(repo_root)

    # 1. Staging and container hardening: no .git, no holdout, no GH_TOKEN.
    staged = stage_workspace(repo_root, cards["implementer"])
    try:
        has_git = any(p.name == ".git" for p in staged.root.rglob("*"))
        has_holdout = any("holdout" in p.as_posix() for p in staged.root.rglob("*"))
        token_blocked = False
        try:
            build_podman_command(
                repo_root,
                cards["implementer"],
                staged,
                ["true"],
                extra_env={FORBIDDEN_ENV_KEYS[0]: "secret"},
            )
        except PermissionError:
            token_blocked = True

        cmd = build_podman_command(repo_root, cards["implementer"], staged, ["true"])
        hardened = (
            "--read-only" in cmd
            and "--cap-drop=ALL" in cmd
            and "--security-opt=no-new-privileges" in cmd
            and any(m.endswith(":/workspace/specs:ro") for m in cmd)
            and any(m.endswith(":/workspace/tests/component:ro") for m in cmd)
            and any(m.endswith(":/workspace/implementation:rw") for m in cmd)
            and not any("holdout" in m for m in cmd)
        )
        ok_1 = (not has_git) and (not has_holdout) and token_blocked and hardened
        results.append(
            SelfTestCheck(
                name="1. Staging and container hardening (no .git, no holdout, no GH_TOKEN)",
                status="PASS" if ok_1 else "FAIL",
                detail="All isolation invariants hold." if ok_1 else "Isolation check failed.",
            )
        )
    finally:
        shutil.rmtree(staged.root, ignore_errors=True)

    # 2. Blindness of independent test authors.
    comp_card = cards["component-test-author"]
    hold_card = cards["holdout-test-author"]
    blind_ok = (
        "implementation" in comp_card.hidden
        and "implementation" not in comp_card.mount_ro
        and "implementation" not in comp_card.mount_rw
        and "implementation" in hold_card.hidden
        and "tests/component" in hold_card.hidden
        and "implementation" not in hold_card.mount_ro
        and "tests/component" not in hold_card.mount_ro
    )
    results.append(
        SelfTestCheck(
            name="2. Blind test authors (component and holdout cannot see implementation/)",
            status="PASS" if blind_ok else "FAIL",
            detail="Mount matrix isolates authors." if blind_ok else "Mount matrix violated.",
        )
    )

    # 3. Live runtime lock probe (adapts to configured backend: podman | bwrap | unboxed).
    active_runtime = load_budgets_config(repo_root).container.runtime
    if active_runtime == "podman":
        if podman_available():
            probe_stage = stage_workspace(repo_root, cards["implementer"])
            try:
                probe_cmd = build_podman_command(
                    repo_root,
                    cards["implementer"],
                    probe_stage,
                    [
                        "sh",
                        "-c",
                        "(! touch /workspace/specs/hack 2>/dev/null) && "
                        "(! touch /workspace/tests/component/hack 2>/dev/null) && "
                        "[ ! -e /workspace/holdout ] && [ ! -e /workspace/.git ]",
                    ],
                    image="alpine:latest",
                )
                proc = subprocess.run(probe_cmd, capture_output=True, text=True, check=False)
                results.append(
                    SelfTestCheck(
                        name="3. Live Rootless Podman lock probe (EROFS, no holdout or .git)",
                        status="PASS" if proc.returncode == 0 else "FAIL",
                        detail="Kernel locks verified live."
                        if proc.returncode == 0
                        else proc.stderr.strip()[:160],
                    )
                )
            finally:
                shutil.rmtree(probe_stage.root, ignore_errors=True)
        else:
            results.append(
                SelfTestCheck(
                    name="3. Live Rootless Podman lock probe",
                    status="SKIP" if allow_no_podman else "FAIL",
                    detail=(
                        "podman not installed (skipped with --allow-no-podman; "
                        "run `sudo apt install podman uidmap slirp4netns` for full sign-off)."
                    ),
                )
            )
    elif active_runtime == "bwrap":
        if bwrap_available():
            probe_stage = stage_workspace(repo_root, cards["implementer"])
            try:
                probe_cmd = build_bwrap_command(
                    cards["implementer"],
                    probe_stage,
                    [
                        "sh",
                        "-c",
                        "(! touch /workspace/specs/hack 2>/dev/null) && "
                        "(! touch /workspace/tests/component/hack 2>/dev/null) && "
                        "[ ! -e /workspace/holdout ] && [ ! -e /workspace/.git ]",
                    ],
                )
                proc = subprocess.run(probe_cmd, capture_output=True, text=True, check=False)
                results.append(
                    SelfTestCheck(
                        name="3. Live Bubblewrap lock probe (EROFS, no holdout or .git)",
                        status="PASS" if proc.returncode == 0 else "FAIL",
                        detail="Kernel locks verified live via bwrap."
                        if proc.returncode == 0
                        else proc.stderr.strip()[:160],
                    )
                )
            finally:
                shutil.rmtree(probe_stage.root, ignore_errors=True)
        else:
            results.append(
                SelfTestCheck(
                    name="3. Live Bubblewrap lock probe",
                    status="SKIP" if allow_no_podman else "FAIL",
                    detail="bwrap not installed (install bubblewrap for kernel sandbox).",
                )
            )
    else:
        probe_stage = stage_workspace(repo_root, cards["implementer"])
        try:
            plan = build_unboxed_plan(
                probe_stage,
                [
                    "sh",
                    "-c",
                    "(! touch specs/hack 2>/dev/null) && "
                    "(! touch tests/component/hack 2>/dev/null) && "
                    '[ ! -e holdout ] && [ ! -e .git ] && [ -z "${GH_TOKEN:-}" ]',
                ],
            )
            proc = subprocess.run(
                plan.argv,
                cwd=str(plan.cwd),
                env=plan.env,
                capture_output=True,
                text=True,
                check=False,
            )
            results.append(
                SelfTestCheck(
                    name="3. Live unboxed soft-guard probe (chmod RO, no holdout/.git/GH_TOKEN)",
                    status="PASS" if proc.returncode == 0 else "FAIL",
                    detail="Soft-guards verified (unboxed mode: no kernel sandbox)."
                    if proc.returncode == 0
                    else proc.stderr.strip()[:160],
                )
            )
        finally:
            make_writable_tree(probe_stage.root)
            shutil.rmtree(probe_stage.root, ignore_errors=True)

    # 4. Host path guard.
    bad_paths = validate_changed_paths(
        repo_root,
        "implementer",
        ["implementation/ok.py", "specs/hlr.yaml", "tests/component/testx.py", "factory/cli.py"],
    )
    good_paths = validate_changed_paths(repo_root, "implementer", ["implementation/src/app.py"])
    path_ok = len(bad_paths) == 3 and len(good_paths) == 0
    results.append(
        SelfTestCheck(
            name="4. Host path guard (blocks specs/, tests/component/, factory/)",
            status="PASS" if path_ok else "FAIL",
            detail="3/3 protected paths blocked; implementation/ allowed."
            if path_ok
            else str(bad_paths),
        )
    )

    # 5. Ratchet blocks regression and raises floor on improvement.
    with tempfile.TemporaryDirectory(prefix="factory-ratchet-") as tmp:
        tmp_repo = Path(tmp)
        _clone_minimal_repo(repo_root, tmp_repo)
        reg = evaluate_ratchet(tmp_repo, {"req_traceability_pct": 80.0})
        imp = update_ratchet(tmp_repo, {"line_coverage_pct": 42.5})
        after = evaluate_ratchet(tmp_repo, {"line_coverage_pct": 40.0})
        ratchet_ok = (not reg.ok) and imp.ok and (not after.ok)
        results.append(
            SelfTestCheck(
                name="5. Metric ratchet baseline",
                status="PASS" if ratchet_ok else "FAIL",
                detail="Regression blocked, floor raised, new floor enforced."
                if ratchet_ok
                else "Ratchet check failed.",
            )
        )

    # 6. Dependency ordering and 3-strikes halt.
    tracker = StrikeTracker(max_strikes=3)
    s1 = tracker.record("GH-1", "AssertionError in parser")
    s2 = tracker.record("GH-1", "AssertionError   in   parser")
    s3 = tracker.record("GH-1", "assertionerror in parser")
    nxt = select_next_ticket(
        [
            TicketNode(id="GH-2", status="open", depends_on=("GH-1",)),
            TicketNode(id="GH-1", status="open", depends_on=()),
        ]
    )
    loop_ok = (
        (not s1[1]) and (not s2[1]) and s3 == (3, True) and nxt is not None and nxt.id == "GH-1"
    )
    results.append(
        SelfTestCheck(
            name="6. Loop control (DAG selection and 3-strikes halt)",
            status="PASS" if loop_ok else "FAIL",
            detail="3 identical findings trigger HALT; DAG order holds."
            if loop_ok
            else "Loop control failed.",
        )
    )

    # 7. Anti-rot validators (line cap, filename underscore, em-dash, req ID, glossary alias).
    with tempfile.TemporaryDirectory(prefix="factory-antirot-") as tmp:
        tmp_repo = Path(tmp)
        _clone_minimal_repo(repo_root, tmp_repo)
        (tmp_repo / "AGENTS.md").write_text("\n".join(["x"] * 150) + "\n", encoding="utf-8")
        (tmp_repo / "specs/bad_name.txt").write_text("bad\n", encoding="utf-8")
        (tmp_repo / "implementation/parser_test.go").write_text("package main\n", encoding="utf-8")
        (tmp_repo / "specs/glossary.yaml").write_text(
            "terms:\n  - term: Requirement\n    definition: Binding rule\n"
            "    forbidden_aliases: [Wishitem]\n",
            encoding="utf-8",
        )
        (tmp_repo / "specs/spec.md").write_text(
            "# Spec\nUses Wishitem \u2014 bad dash.\n\n## Open Questions\nNone.\n",
            encoding="utf-8",
        )
        (tmp_repo / "specs/requirements.yaml").write_text(
            "requirements:\n  - id: REQ-0001\n    parent_id: HLR-9999\n"
            "    title: Orphan\n    statement: Must fail validation\n"
            "    verification: unit\n    criterion: 100%\n",
            encoding="utf-8",
        )
        bad_report = validate_repo(tmp_repo)
        anti_rot_ok = (
            (not bad_report.ok)
            and any("Line limit" in e for e in bad_report.errors)
            and any("specs/bad_name.txt" in e for e in bad_report.errors)
            and not any("parser_test.go" in e for e in bad_report.errors)
            and any("em-dash" in e for e in bad_report.errors)
            and any("HLR-9999" in e for e in bad_report.errors)
            and any("Wishitem" in e for e in bad_report.errors)
        )
        results.append(
            SelfTestCheck(
                name="7. Anti-rot validators (lines, filenames, dashes, trace, glossary)",
                status="PASS" if anti_rot_ok else "FAIL",
                detail="All 5 injected violations caught."
                if anti_rot_ok
                else f"Missed violations: {bad_report.errors}",
            )
        )

    # 8. End-to-end gate dry run in a temporary repo.
    with tempfile.TemporaryDirectory(prefix="factory-dryrun-") as tmp:
        tmp_repo = Path(tmp) / "main"
        tmp_holdout = Path(tmp) / "holdout"
        tmp_out = Path(tmp) / "evidence"
        _clone_minimal_repo(repo_root, tmp_repo)

        (tmp_repo / "specs/glossary.yaml").write_text("terms: []\n", encoding="utf-8")
        (tmp_repo / "specs/hlr.yaml").write_text(
            "hlr:\n  - id: HLR-0001\n    title: Dummy\n    statement: Dummy check.\n",
            encoding="utf-8",
        )
        (tmp_repo / "specs/requirements.yaml").write_text(
            "requirements:\n  - id: REQ-0001\n    parent_id: HLR-0001\n"
            "    title: Dummy Req\n    statement: Return exit code 0.\n"
            "    verification: acceptance\n    criterion: Exit code 0.\n",
            encoding="utf-8",
        )
        (tmp_repo / "specs/spec.md").write_text(
            "# Dummy Spec\nFlow for REQ-0001.\n\n## Open Questions\nNone.\n",
            encoding="utf-8",
        )
        tmp_holdout.mkdir(parents=True, exist_ok=True)
        (tmp_holdout / "manifest.yaml").write_text(
            "tests:\n  - test_id: E2E-001\n    req_ids: [REQ-0001]\n"
            "    hlr_only: true\n    description: Verify dummy flow.\n",
            encoding="utf-8",
        )

        entry = run_entry_gate(tmp_repo, "baseline-dummy")
        ticket = run_ticket_gate(tmp_repo)

        dry_stage = stage_workspace(tmp_repo, cards["implementer"])
        try:
            (dry_stage.root / "rw/implementation/dummy.txt").write_text("ok\n", encoding="utf-8")
            applied = apply_verified_changes(tmp_repo, cards["implementer"], dry_stage)
        finally:
            shutil.rmtree(dry_stage.root, ignore_errors=True)

        exit_fail = run_exit_gate(
            tmp_repo,
            holdout_root=tmp_holdout,
            milestone="baseline-dummy",
            out_dir=tmp_out,
            raw_holdout_outcomes={"E2E-001": (False, "Exit code was 2 instead of 0\nSECRET_LINE")},
        )
        no_leak = (
            (not exit_fail.ok)
            and len(exit_fail.holdout_feedback) == 1
            and "SECRET_LINE" not in exit_fail.holdout_feedback[0].observed_behavior
        )

        exit_pass = run_exit_gate(
            tmp_repo,
            holdout_root=tmp_holdout,
            milestone="baseline-dummy",
            out_dir=tmp_out,
            raw_holdout_outcomes={"E2E-001": (True, "ok")},
        )
        dry_ok = (
            entry.ok
            and ticket.ok
            and applied == ["implementation/dummy.txt"]
            and no_leak
            and exit_pass.ok
            and (tmp_out / "evidence.json").is_file()
        )
        results.append(
            SelfTestCheck(
                name="8. End-to-end gate dry run (Entry -> Ticket -> Apply -> Exit)",
                status="PASS" if dry_ok else "FAIL",
                detail="Gate chain, holdout leak filter, and evidence export passed."
                if dry_ok
                else "Dry run failed.",
            )
        )

    return results
