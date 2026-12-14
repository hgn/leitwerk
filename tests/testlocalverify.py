from __future__ import annotations

from pathlib import Path

import pytest

from leitwerk.implementation import (
    CommandStepResult,
    ContainerRuntimeUnavailableError,
    ImplementationCheckReport,
)
from leitwerk.localverify import LocalVerifyResult, run_local_verify
from leitwerk.logexcerpt import MAX_EXCERPT_CHARS, build_excerpt, failing_stage

RUST_LOG = """\
==> [lint] cargo clippy
==> [build] cargo build
   Compiling gui v0.1.0
error[E0432]: unresolved import `foo`
 --> src/main.rs:1:5
  |
1 | use foo;
  |     ^^^ no `foo` in the root
error: could not compile `gui`
"""


def test_excerpt_keeps_error_lines_with_context_and_tail() -> None:
    out = build_excerpt(RUST_LOG)
    assert "error[E0432]: unresolved import `foo`" in out
    assert "no `foo` in the root" in out
    assert "Last lines:" in out


def test_excerpt_deduplicates_repeated_errors() -> None:
    log = "\n".join(["error: boom", "detail"] + ["noise"] * 30 + ["error: boom", "detail"] * 5)
    out = build_excerpt(log)
    assert out.split("Last lines:")[0].count("error: boom") == 1


def test_excerpt_context_is_six_lines() -> None:
    log = "\n".join(["error: x"] + [f"ctx{i}" for i in range(20)])
    head = build_excerpt(log).split("Last lines:")[0]
    assert "ctx5" in head
    assert "ctx6" not in head


def test_excerpt_tail_is_at_most_40_lines() -> None:
    log = "\n".join(f"line{i}" for i in range(500))
    out = build_excerpt(log)
    assert "Error lines" not in out
    assert out.count("\n") == 40
    assert "line499" in out
    assert "line459" not in out


@pytest.mark.parametrize("deny", [False, True])
def test_unused_warning_counts_only_when_warnings_are_denied(deny: bool) -> None:
    log = "warning: unused variable `x`\n" + "\n".join(f"l{i}" for i in range(80))
    head = build_excerpt(log, deny_warnings=deny)
    assert ("Error lines with context" in head) is deny


def test_excerpt_is_capped_and_strips_ansi() -> None:
    log = "\x1b[31merror: red\x1b[0m\n" + "\n".join("x" * 500 for _ in range(200))
    out = build_excerpt(log)
    assert len(out) <= MAX_EXCERPT_CHARS
    assert "\x1b" not in out
    assert build_excerpt("") == ""


def test_failing_stage_is_the_last_marker() -> None:
    assert failing_stage(RUST_LOG) == "build"
    assert failing_stage("no markers") == ""


def _report(ok: bool, output: str = RUST_LOG, skipped: bool = False) -> ImplementationCheckReport:
    steps = [CommandStepResult("build", ["podman"], 0 if ok else 1, 1.0)]
    return ImplementationCheckReport(
        ok=ok, skipped=skipped, mode="container:podman", steps=steps, output=output
    )


def _gate(
    tmp_path: Path, reports: list[ImplementationCheckReport], rounds: int = 2
) -> tuple[LocalVerifyResult, list[tuple[str, str, int]], list[dict[str, object]]]:
    fixes: list[tuple[str, str, int]] = []
    calls: list[dict[str, object]] = []

    def check(_root: Path, **kw: object) -> ImplementationCheckReport:
        calls.append(kw)
        return reports[min(len(calls), len(reports)) - 1]

    result = run_local_verify(
        tmp_path,
        max_fix_rounds=rounds,
        request_fix=lambda ex, st, n: fixes.append((ex, st, n)),
        check=check,
    )
    return result, fixes, calls


def test_gate_green_runs_check_once_in_container(tmp_path: Path) -> None:
    result, fixes, calls = _gate(tmp_path, [_report(True)])
    assert result.status == "passed"
    assert fixes == []
    assert calls[0]["in_container"] is True
    assert calls[0]["timeout_seconds"] == 30 * 60


def test_gate_fixes_then_passes(tmp_path: Path) -> None:
    result, fixes, calls = _gate(tmp_path, [_report(False), _report(True)])
    assert result.status == "passed"
    assert result.fix_rounds == 1
    assert len(calls) == 2
    assert fixes[0][1] == "build"
    assert "error[E0432]" in fixes[0][0]


def test_gate_fails_after_two_fix_rounds(tmp_path: Path) -> None:
    result, fixes, calls = _gate(tmp_path, [_report(False)])
    assert result.status == "failed"
    assert result.stage == "build"
    assert [f[2] for f in fixes] == [1, 2]
    assert len(calls) == 3


def test_gate_skips_when_runtime_is_missing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    def check(_root: Path, **_kw: object) -> ImplementationCheckReport:
        msg = "Container runtime 'auto' is not available"
        raise ContainerRuntimeUnavailableError(msg)

    result = run_local_verify(tmp_path, max_fix_rounds=2, request_fix=lambda *_a: None, check=check)
    assert result.status == "skipped"
    assert "NOTICE" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("code", "output"),
    [
        (125, "Error: image not known"),
        (1, "some podman noise without any stage marker"),
    ],
)
def test_gate_treats_launch_failures_as_infrastructure_errors(
    tmp_path: Path, code: int, output: str
) -> None:
    report = ImplementationCheckReport(
        ok=False,
        skipped=False,
        mode="container:podman",
        steps=[CommandStepResult("build", ["podman"], code, 1.0)],
        output=output,
    )
    result, fixes, _ = _gate(tmp_path, [report])
    assert result.status == "error"
    assert "infrastructure error" in result.detail
    assert fixes == []


def test_gate_builds_missing_image_once_then_passes(tmp_path: Path) -> None:
    missing = ImplementationCheckReport(
        ok=False,
        skipped=False,
        mode="container:podman",
        steps=[CommandStepResult("build", ["podman"], 125, 1.0)],
        output="Error: localhost/x-verify:latest: image not known",
    )
    result, fixes, calls = _gate(tmp_path, [missing, _report(True)])
    assert result.status == "passed"
    assert fixes == []
    assert [c["build_image"] for c in calls] == [False, True]


def test_gate_gives_up_when_image_build_does_not_help(tmp_path: Path) -> None:
    missing = ImplementationCheckReport(
        ok=False,
        skipped=False,
        mode="container:podman",
        steps=[CommandStepResult("build", ["podman"], 125, 1.0)],
        output="Error: image not known",
    )
    result, _, calls = _gate(tmp_path, [missing])
    assert result.status == "error"
    assert len(calls) == 2


def test_gate_skips_without_commands(tmp_path: Path) -> None:
    result, _, _ = _gate(tmp_path, [_report(True, skipped=True)])
    assert result.status == "skipped"


def test_stage_exiting_127_is_a_real_failure(tmp_path: Path) -> None:
    report = ImplementationCheckReport(
        ok=False,
        skipped=False,
        mode="container:podman",
        steps=[CommandStepResult("build", ["podman"], 127, 1.0)],
        output="==> [build] cargo build\nexec: cargo: not found",
    )
    result, fixes, _ = _gate(tmp_path, [report])
    assert result.status == "failed"
    assert len(fixes) == 2


def test_image_is_rebuilt_only_once_across_fix_rounds(tmp_path: Path) -> None:
    missing = ImplementationCheckReport(
        ok=False,
        skipped=False,
        mode="container:podman",
        steps=[CommandStepResult("build", ["podman"], 125, 1.0)],
        output="Error: image not known",
    )
    _, _, calls = _gate(tmp_path, [missing, _report(False), _report(False), _report(True)])
    assert [c["build_image"] for c in calls] == [False, True, False, False]


def test_missing_containerfile_is_an_infrastructure_error(tmp_path: Path) -> None:
    def check(_root: Path, **_kw: object) -> ImplementationCheckReport:
        raise FileNotFoundError("Containerfile.verify")

    result = run_local_verify(tmp_path, max_fix_rounds=2, request_fix=lambda *_a: None, check=check)
    assert result.status == "error"
    assert "Containerfile.verify" in result.detail
