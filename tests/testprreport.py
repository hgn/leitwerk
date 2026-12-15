from __future__ import annotations

import json
import subprocess
import tomllib
from pathlib import Path

import pytest
from pydantic import ValidationError
from typer.testing import CliRunner

from leitwerk import prreport, reportgh
from leitwerk.cli import app
from leitwerk.github import GhResult
from leitwerk.models import ImplementationProfile, ReportConfig

NB = prreport.NBSP
MINUS = prreport.MINUS

LCOV = """\
TN:
SF:{root}/impl/core/src/lib.rs
DA:1,3
DA:2,0
DA:3,1
DA:4,1
LF:4
LH:3
end_of_record
SF:impl/cli/src/main.rs
DA:1,0
DA:2,1
end_of_record
"""

JUNIT = """\
<testsuites><testsuite name="s">
<testcase classname="core::tests" name="a" file="impl/core/tests/t.rs"/>
<testcase classname="core::tests" name="b"><failure message="x"/></testcase>
<testcase classname="cli" name="c"/>
<testcase classname="cli" name="d"><skipped/></testcase>
</testsuite></testsuites>
"""

TOKEI = {
    "Rust": {
        "code": 8,
        "reports": [
            {"name": "impl/core/src/lib.rs", "stats": {"code": 4}},
            {"name": "./impl/cli/src/main.rs", "stats": {"code": 1}},
            {"name": "impl/core/tests/t.rs", "stats": {"code": 3}},
        ],
        "children": {},
    },
    "Total": {"code": 8},
}

PROFILE = """\
[implementation]
name = "demo"

[implementation.report]
lcov = "out/lcov.info"
junit = ["out/junit.xml"]
metrics = "out/metrics.json"
group_by = [{name = "core", path = "impl/core/"}, {name = "cli", path = "impl/cli/"}]
loc_paths = ["impl"]
test_globs = ["**/tests/**"]

[implementation.security]
advisories = ["audit-tool"]
sbom = ["sbom-tool"]
sbom_file = "out/sbom.json"
"""


def git(root: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
        cwd=root,
        check=True,
        capture_output=True,
    )


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "repo"
    (root / ".leitwerk/config").mkdir(parents=True)
    (root / "impl/core/src").mkdir(parents=True)
    (root / "impl/core/tests").mkdir(parents=True)
    (root / "impl/cli/src").mkdir(parents=True)
    (root / "out").mkdir()
    (root / ".leitwerk/config/implementation.toml").write_text(PROFILE, encoding="utf-8")
    (root / ".gitignore").write_text("out/\n", encoding="utf-8")
    (root / "impl/core/src/lib.rs").write_text("a\nb\n", encoding="utf-8")
    (root / "impl/core/tests/t.rs").write_text("t\n", encoding="utf-8")
    git(root, "init", "-q", "-b", "main")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "base")
    git(root, "checkout", "-q", "-b", "feat")
    with (root / "impl/core/src/lib.rs").open("a", encoding="utf-8") as fh:
        fh.write("c\nd\n")
    with (root / "impl/core/tests/t.rs").open("a", encoding="utf-8") as fh:
        fh.write("t2\nt3\n")
    git(root, "commit", "-qam", "change")
    (root / "out/lcov.info").write_text(LCOV.format(root=root.resolve()), encoding="utf-8")
    (root / "out/junit.xml").write_text(JUNIT, encoding="utf-8")
    metrics = [
        {"name": "Release binary", "value": 48.4, "unit": "MB"},
        {"name": "startup", "value": 120, "unit": "ms", "group": "cli"},
    ]
    (root / "out/metrics.json").write_text(json.dumps(metrics), encoding="utf-8")
    monkeypatch.setattr(prreport, "_tokei_output", lambda *_a: json.dumps(TOKEI))
    return root


def test_lcov_counts_da_lines_per_file() -> None:
    parsed = prreport.parse_lcov(LCOV.format(root="/x"))
    assert parsed == {"/x/impl/core/src/lib.rs": (4, 3), "impl/cli/src/main.rs": (2, 1)}


def test_junit_outcomes_and_paths() -> None:
    cases = prreport.parse_junit(JUNIT)
    assert [c.outcome for c in cases] == ["passed", "failed", "passed", "skipped"]
    assert cases[0].path == "impl/core/tests/t.rs"
    assert cases[1].path == "core/tests"


def test_tokei_and_numstat_parsers() -> None:
    assert prreport.parse_tokei(json.dumps(TOKEI))[0] == ("./impl/cli/src/main.rs", 1)
    rows = prreport.parse_diff_numstat("3\t1\ta.rs\n-\t-\timg.png\n")
    assert rows == [("a.rs", 3, 1), ("img.png", 0, 0)]


@pytest.mark.parametrize(
    ("glob", "path", "expected"),
    [
        ("**/tests/**", "impl/core/tests/t.rs", True),
        ("**/tests/**", "tests/t.rs", True),
        ("**/tests/**", "impl/core/src/lib.rs", False),
        ("**/*_test.*", "a/b/x_test.go", True),
        ("*.rs", "a/x.rs", False),
    ],
)
def test_glob_matching(glob: str, path: str, expected: bool) -> None:
    assert prreport.matches_any(path, [glob]) is expected


@pytest.mark.parametrize(
    ("now", "before", "decimals", "expected"),
    [
        (78.4, 77.8, 1, " (+0.6)"),
        (70.0, 77.8, 1, f" ({MINUS}7.8)"),
        (5.0, 5.0, 1, " (±0)"),
        (12495, 12410, 0, " (+85)"),
        (3, None, 0, ""),
    ],
)
def test_delta_formatting(now: float, before: float | None, decimals: int, expected: str) -> None:
    assert prreport._delta(now, before, decimals=decimals) == expected


def test_build_report_groups_everything(repo: Path) -> None:
    cfg = ReportConfig.model_validate(
        {
            "lcov": "out/lcov.info",
            "junit": ["out/junit.xml"],
            "metrics": "out/metrics.json",
            "group_by": [
                {"name": "core", "path": "impl/core/"},
                {"name": "cli", "path": "impl/cli/"},
            ],
            "loc_paths": ["impl"],
            "test_globs": ["**/tests/**"],
        }
    )
    report = prreport.build_report(repo, cfg, project="demo", base_ref="main")
    by_name = {g["name"]: g for g in report["groups"]}
    assert [g["name"] for g in report["groups"]] == ["cli", "core"]
    assert by_name["core"]["coverage"]["percent"] == 75.0
    assert by_name["core"]["code_lines"] == 4
    assert by_name["core"]["test_lines"] == 3
    assert by_name["cli"]["code_lines"] == 1
    assert by_name["core"]["tests"] == {"total": 2, "failures": 1, "skipped": 0}
    assert by_name["cli"]["tests"] == {"total": 2, "failures": 0, "skipped": 1}
    assert report["total"]["tests"]["total"] == 4
    assert report["change"] == {
        "base": "main",
        "files": 2,
        "added": 4,
        "removed": 0,
        "test_share": 50.0,
    }
    assert report["metrics"][0]["name"] == "Release binary"
    assert report["notes"] == []


def test_default_group_and_missing_files_become_notes(repo: Path) -> None:
    (repo / "out/lcov.info").unlink()
    cfg = ReportConfig.model_validate({"lcov": "out/lcov.info", "junit": ["out/junit.xml"]})
    report = prreport.build_report(repo, cfg, project="demo", base_ref="main")
    assert [g["name"] for g in report["groups"]] == ["all"]
    assert report["groups"][0]["tests"]["total"] == 4
    assert not report["columns"]["coverage"]
    assert any("lcov file not found" in n for n in report["notes"])


def test_tests_without_matching_paths_fall_back_to_total(repo: Path) -> None:
    (repo / "out/junit.xml").write_text(
        '<testsuite><testcase classname="zzz" name="a"/></testsuite>', encoding="utf-8"
    )
    cfg = ReportConfig.model_validate(
        {"junit": ["out/junit.xml"], "group_by": [{"name": "core", "path": "impl/core/"}]}
    )
    report = prreport.build_report(repo, cfg, project="demo", base_ref="main")
    assert "tests" not in report["groups"][0]
    assert report["total"]["tests"]["total"] == 1
    assert any("total only" in n for n in report["notes"])


def test_missing_tokei_is_a_note(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(prreport, "_tokei_output", lambda *_a: None)
    cfg = ReportConfig.model_validate({"loc_paths": ["impl"]})
    report = prreport.build_report(repo, cfg, project="demo", base_ref="main")
    assert not report["columns"]["loc"]
    assert any("tokei" in n for n in report["notes"])


def test_markdown_with_baseline(repo: Path) -> None:
    profile = ImplementationProfile.model_validate(
        tomllib.loads((repo / ".leitwerk/config/implementation.toml").read_text())
    )
    cfg = profile.implementation.report
    assert cfg is not None
    report = prreport.build_report(repo, cfg, project="demo", base_ref="main")
    baseline = json.loads(json.dumps(report))
    baseline["commit"] = "1a2b3c4d"
    baseline["groups"][1]["coverage"]["percent"] = 70.0
    baseline["groups"][1]["code_lines"] = 2
    baseline["metrics"][0]["value"] = 48.1
    md = prreport.render_markdown(report, baseline)
    assert md.startswith("**demo PR report** · compared with main `1a2b3c4d`\n")
    assert f"| core | 75.0{NB}% (+5.0) | 4 (+2) | 3 (±0) | 2 (±0) · 1 failed |" in md
    assert "| cli | 50.0" in md
    assert f"**This change:** 2 files, +4 / {MINUS}0 lines, 50{NB}% tests" in md
    assert f"- Release binary: 48.4{NB}MB (+0.3{NB}MB)" in md
    assert f"- cli / startup: 120{NB}ms" in md
    assert "<details><summary>Coverage per file</summary>" in md
    assert "| impl/core/src/lib.rs | 3/4 |" in md


def test_report_is_deterministic(repo: Path) -> None:
    cfg = ReportConfig.model_validate({"lcov": "out/lcov.info", "junit": ["out/junit.xml"]})
    one = prreport.build_report(repo, cfg, project="demo", base_ref="main")
    two = prreport.build_report(repo, cfg, project="demo", base_ref="main")
    assert prreport.render_markdown(one) == prreport.render_markdown(two)
    assert json.dumps(one, sort_keys=True) == json.dumps(two, sort_keys=True)


def test_config_loading_and_validation() -> None:
    profile = ImplementationProfile.model_validate(
        {"implementation": {"name": "x"}, "commands": {}}
    )
    assert profile.implementation.report is None
    assert profile.implementation.security is None
    with pytest.raises(ValidationError, match="sbom_file"):
        ImplementationProfile.model_validate(
            {"implementation": {"name": "x", "security": {"sbom": ["t"]}}}
        )
    with pytest.raises(ValidationError):
        ImplementationProfile.model_validate(
            {"implementation": {"name": "x", "report": {"lcof": "typo"}}}
        )


def test_cli_enabled_and_build(repo: Path) -> None:
    runner = CliRunner()
    assert runner.invoke(app, ["report", "enabled", "--repo-root", str(repo)]).exit_code == 0
    out_json, out_md = repo / "out/report.json", repo / "out/report.md"
    result = runner.invoke(
        app,
        [
            "report", "build", "--repo-root", str(repo), "--out-json", str(out_json),
            "--out-md", str(out_md), "--base-ref", "main",
        ],
    )  # fmt: skip
    assert result.exit_code == 0, result.output
    assert json.loads(out_json.read_text())["project"] == "demo"
    assert "| core |" in out_md.read_text()
    again = runner.invoke(
        app,
        [
            "report", "build", "--repo-root", str(repo), "--out-json", str(out_json),
            "--out-md", str(out_md), "--baseline", str(out_json), "--base-ref", "main",
        ],
    )  # fmt: skip
    assert again.exit_code == 0
    assert "compared with main" in out_md.read_text()


def test_cli_enabled_exit_codes(tmp_path: Path) -> None:
    runner = CliRunner()
    (tmp_path / ".leitwerk/config").mkdir(parents=True)
    profile = tmp_path / ".leitwerk/config/implementation.toml"
    profile.write_text('[implementation]\nname = "x"\n', encoding="utf-8")
    assert runner.invoke(app, ["report", "enabled", "--repo-root", str(tmp_path)]).exit_code == 1
    profile.write_text('[implementation]\nname = "x"\n[implementation.report]\nbad = 1\n')
    broken = runner.invoke(app, ["report", "enabled", "--repo-root", str(tmp_path)])
    assert broken.exit_code == 2
    assert "broken implementation.toml" in broken.output


class FakeGh:
    """Records gh calls and answers the listing queries from canned data."""

    def __init__(self, responses: dict[str, GhResult]) -> None:
        self.responses = responses
        self.calls: list[tuple[list[str], str | None]] = []

    def __call__(self, args: list[str], cwd: Path, *, input_text: str | None = None) -> GhResult:
        self.calls.append((args, input_text))
        for key, result in self.responses.items():
            if key in " ".join(args):
                return result
        return GhResult(True, "", "")


def comment_calls(fake: FakeGh) -> list[tuple[list[str], str | None]]:
    return [c for c in fake.calls if "--input" in c[0]]


def test_sticky_comment_creates_when_marker_is_absent(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    fake = FakeGh({"--paginate": GhResult(True, "", "")})
    monkeypatch.setattr(reportgh, "_run_gh", fake)
    assert reportgh.upsert_pr_comment(tmp_path, "7", "table") == "created"
    args, payload = comment_calls(fake)[0]
    assert "POST" in args
    assert "issues/7/comments" in " ".join(args)
    assert json.loads(payload or "")["body"].startswith(reportgh.PR_MARKER + "\n")


def test_sticky_comment_updates_in_place_and_never_stacks(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    fake = FakeGh({"--paginate": GhResult(True, "555\n777\n", "")})
    monkeypatch.setattr(reportgh, "_run_gh", fake)
    assert reportgh.upsert_pr_comment(tmp_path, "7", "table") == "updated"
    calls = comment_calls(fake)
    assert len(calls) == 1
    assert "PATCH" in calls[0][0]
    assert calls[0][0][-3].endswith("issues/comments/555")


def test_sticky_comment_error_is_reported(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(reportgh, "_run_gh", FakeGh({"--paginate": GhResult(False, "", "403")}))
    with pytest.raises(RuntimeError, match="403"):
        reportgh.upsert_pr_comment(tmp_path, "7", "table")


def test_marker_body_is_truncated() -> None:
    body = reportgh.with_marker(reportgh.PR_MARKER, "x" * 100000)
    assert len(body) < 65536
    assert body.startswith(reportgh.PR_MARKER)


def test_fetch_baseline_tolerates_absence(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(reportgh, "_run_gh", FakeGh({"actions/artifacts": GhResult(True, "", "")}))
    assert reportgh.fetch_baseline(tmp_path, tmp_path / "b.json") is False
    monkeypatch.setattr(
        reportgh, "_run_gh", FakeGh({"actions/artifacts": GhResult(False, "", "x")})
    )
    assert reportgh.fetch_baseline(tmp_path, tmp_path / "b.json") is False


def test_fetch_baseline_downloads_newest(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    def fake(args: list[str], cwd: Path, *, input_text: str | None = None) -> GhResult:
        if args[0] == "api":
            return GhResult(True, "4242\n", "")
        assert args[:3] == ["run", "download", "4242"]
        (Path(args[args.index("-D") + 1]) / "report.json").write_text('{"groups": []}')
        return GhResult(True, "", "")

    monkeypatch.setattr(reportgh, "_run_gh", fake)
    out = tmp_path / "sub/baseline.json"
    assert reportgh.fetch_baseline(tmp_path, out) is True
    assert out.read_text() == '{"groups": []}'


def test_advisory_issue_is_created_once_then_updated(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(reportgh, "ensure_label", lambda *_a: None)
    other = {"number": 3, "body": "unrelated"}
    mine = {"number": 9, "body": f"{reportgh.ADVISORY_MARKER}\nold"}
    fake = FakeGh({"issue list": GhResult(True, json.dumps([other]), "")})
    monkeypatch.setattr(reportgh, "_run_gh", fake)
    fake.responses["issue create"] = GhResult(True, "https://github.com/o/r/issues/12\n", "")
    assert reportgh.upsert_advisory_issue(tmp_path, "boom") == ("created", "12")

    fake = FakeGh({"issue list": GhResult(True, json.dumps([other, mine]), "")})
    monkeypatch.setattr(reportgh, "_run_gh", fake)
    assert reportgh.upsert_advisory_issue(tmp_path, "boom") == ("updated", "9")
    edit = [c for c in fake.calls if c[0][:2] == ["issue", "edit"]]
    assert len(edit) == 1
    assert not [c for c in fake.calls if c[0][:2] == ["issue", "create"]]
    assert "boom" in (edit[0][1] or "")


def test_advisory_tail_is_bounded() -> None:
    body = reportgh.advisory_issue_body("\n".join(f"line{i}" for i in range(500)))
    assert "line499" in body
    assert "line100" not in body


def test_cli_security_advisories_files_issue_on_failure(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[str] = []

    def fake_issue(_root: Path, output: str) -> tuple[str, str]:
        seen.append(output)
        return "created", "5"

    monkeypatch.setattr("leitwerk.reportcli.upsert_advisory_issue", fake_issue)
    script = repo / "audit.sh"
    script.write_text("#!/bin/sh\necho RUSTSEC-1\nexit 3\n", encoding="utf-8")
    script.chmod(0o755)
    profile = repo / ".leitwerk/config/implementation.toml"
    profile.write_text(
        profile.read_text().replace('advisories = ["audit-tool"]', f'advisories = ["{script}"]')
    )
    result = CliRunner().invoke(app, ["security", "advisories", "--repo-root", str(repo)])
    assert result.exit_code == 0, result.output
    assert "RUSTSEC-1" in seen[0]
    assert "created security issue #5" in result.output


def test_cli_security_enabled(repo: Path) -> None:
    runner = CliRunner()
    for kind in ("advisories", "sbom"):
        assert (
            runner.invoke(app, ["security", "enabled", kind, "--repo-root", str(repo)]).exit_code
            == 0
        )
    done = runner.invoke(app, ["security", "sbom-file", "--repo-root", str(repo)])
    assert done.output.strip() == "out/sbom.json"


def test_ci_template_grants_report_permissions() -> None:
    template = Path(prreport.__file__).parent / "templates/github/workflows/ci.yml"
    text = template.read_text(encoding="utf-8")
    assert "pull-requests: write" in text
    assert "actions: read" in text


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("{root}/implementation/src/lib.rs", "implementation/src/lib.rs"),
        ("/workspace/implementation/src/lib.rs", "implementation/src/lib.rs"),
        ("/a/b/implementation/src/lib.rs", "implementation/src/lib.rs"),
        ("./implementation/src/lib.rs", "implementation/src/lib.rs"),
        ("implementation/src/lib.rs", "implementation/src/lib.rs"),
        ("/workspace/elsewhere/other.rs", "/workspace/elsewhere/other.rs"),
    ],
)
def test_normalize_path_makes_repo_relative(tmp_path: Path, raw: str, expected: str) -> None:
    (tmp_path / "implementation" / "src").mkdir(parents=True)
    (tmp_path / "implementation" / "src" / "lib.rs").write_text("")
    result = prreport.normalize_path(raw.format(root=tmp_path.resolve()), tmp_path)
    assert result == expected


def test_junit_file_attribute_is_normalised(tmp_path: Path) -> None:
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "a.py").write_text("")
    (tmp_path / "junit.xml").write_text(
        '<testsuite><testcase classname="x" file="/workspace/tests/a.py"/></testsuite>'
    )
    report = prreport.build_report(
        tmp_path,
        ReportConfig.model_validate(
            {"junit": ["junit.xml"], "group_by": [{"name": "t", "path": "tests"}]}
        ),
        project="p",
    )
    assert [g["name"] for g in report["groups"]] == ["t"]
    assert report["groups"][0]["tests"]["total"] == 1
