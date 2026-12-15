"""`leitwerk report` and `leitwerk security`: PR quality report, advisory scan and SBOM."""

from __future__ import annotations

import json
import sys
import tomllib
from pathlib import Path
from typing import Annotated, Literal

import typer
from pydantic import ValidationError

from leitwerk.config import find_repo_root, load_implementation_profile
from leitwerk.implementation import run_steps
from leitwerk.models import ImplementationProfile
from leitwerk.prreport import build_report, render_markdown
from leitwerk.reportgh import fetch_baseline, upsert_advisory_issue, upsert_pr_comment

report_app = typer.Typer(help="Language-neutral PR quality report.")
security_app = typer.Typer(help="Nightly advisory scan and release SBOM.")

CONFIG_BROKEN = 2


def _root(repo_root: Path | None) -> Path:
    return repo_root.resolve() if repo_root is not None else find_repo_root()


def _profile(root: Path) -> ImplementationProfile:
    """Load the profile or exit with code 2 and a message that names the broken file."""
    try:
        return load_implementation_profile(root)
    except (OSError, tomllib.TOMLDecodeError, ValidationError) as exc:
        typer.echo(f"ERROR: broken implementation.toml: {exc}", err=True)
        raise typer.Exit(code=CONFIG_BROKEN) from None


@report_app.command("enabled")
def report_enabled(repo_root: Annotated[Path | None, typer.Option("--repo-root")] = None) -> None:
    """Exit 0 when [implementation.report] is set, 1 when it is not, 2 when the config is broken."""
    if _profile(_root(repo_root)).implementation.report is None:
        raise typer.Exit(code=1)


@report_app.command("build")
def report_build(
    out_json: Annotated[Path, typer.Option("--out-json")],
    out_md: Annotated[Path, typer.Option("--out-md")],
    baseline: Annotated[
        Path | None, typer.Option("--baseline", help="report.json of an earlier run")
    ] = None,
    base_ref: Annotated[
        str | None, typer.Option("--base-ref", help="Branch for the merge base (default: auto)")
    ] = None,
    title: Annotated[str, typer.Option("--title")] = "PR report",
    baseline_label: Annotated[str, typer.Option("--baseline-label")] = "main",
    repo_root: Annotated[Path | None, typer.Option("--repo-root")] = None,
) -> None:
    """Build report.json and report.md from the files named in [implementation.report]."""
    root = _root(repo_root)
    profile = _profile(root)
    config = profile.implementation.report
    if config is None:
        typer.echo("ERROR: no [implementation.report] in implementation.toml", err=True)
        raise typer.Exit(code=1)

    previous = None
    if baseline is not None:
        try:
            previous = json.loads(baseline.read_text(encoding="utf-8"))
            if not isinstance(previous, dict) or "groups" not in previous:
                raise ValueError("not a leitwerk report")
        except (OSError, ValueError) as exc:
            typer.echo(f"WARNING: ignoring baseline {baseline}: {exc}", err=True)
            previous = None

    report = build_report(root, config, project=profile.implementation.name, base_ref=base_ref)
    markdown = render_markdown(report, previous, title=title, baseline_label=baseline_label)
    for path, text in (
        (out_json, json.dumps(report, indent=2, sort_keys=True) + "\n"),
        (out_md, markdown),
    ):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    for note in report["notes"]:
        typer.echo(f"WARNING: {note}", err=True)
    typer.echo(f"wrote {out_json} and {out_md}", err=True)


@report_app.command("comment")
def report_comment(
    pr: Annotated[str, typer.Option("--pr", help="Pull request number")],
    body_file: Annotated[Path, typer.Option("--body-file")],
    repo_root: Annotated[Path | None, typer.Option("--repo-root")] = None,
) -> None:
    """Create or update the one sticky report comment on a pull request."""
    try:
        action = upsert_pr_comment(_root(repo_root), pr, body_file.read_text(encoding="utf-8"))
    except (OSError, RuntimeError) as exc:
        typer.echo(f"WARNING: {exc}", err=True)
        raise typer.Exit(code=1) from None
    typer.echo(f"{action} report comment on PR #{pr}", err=True)


@report_app.command("baseline")
def report_baseline(
    out: Annotated[Path, typer.Option("--out", help="Where to write the baseline report.json")],
    branch: Annotated[str, typer.Option("--branch")] = "main",
    repo_root: Annotated[Path | None, typer.Option("--repo-root")] = None,
) -> None:
    """Download report.json of the newest report artifact built on a branch (absence is fine)."""
    if fetch_baseline(_root(repo_root), out, branch):
        typer.echo(f"baseline written to {out}", err=True)
    else:
        typer.echo(f"no baseline report found for {branch}", err=True)
        raise typer.Exit(code=1)


Kind = Literal["advisories", "sbom"]


def _command(root: Path, kind: Kind) -> list[str]:
    security = _profile(root).implementation.security
    argv = list(getattr(security, kind)) if security is not None else []
    if not argv:
        typer.echo(f"ERROR: no implementation.security.{kind} command configured", err=True)
        raise typer.Exit(code=1)
    return argv


@security_app.command("enabled")
def security_enabled(
    kind: Annotated[str, typer.Argument(help="advisories or sbom")],
    repo_root: Annotated[Path | None, typer.Option("--repo-root")] = None,
) -> None:
    """Exit 0 when the command is configured, 1 when not, 2 when the config is broken."""
    if kind not in ("advisories", "sbom"):
        typer.echo("ERROR: kind must be advisories or sbom", err=True)
        raise typer.Exit(code=CONFIG_BROKEN)
    security = _profile(_root(repo_root)).implementation.security
    if security is None or not getattr(security, kind):
        raise typer.Exit(code=1)


@security_app.command("sbom-file")
def security_sbom_file(
    repo_root: Annotated[Path | None, typer.Option("--repo-root")] = None,
) -> None:
    """Print the configured SBOM file path."""
    security = _profile(_root(repo_root)).implementation.security
    if security is None or not security.sbom_file:
        raise typer.Exit(code=1)
    typer.echo(security.sbom_file)


def _run_configured(
    root: Path, kind: Kind, in_container: bool, build: bool, runtime: str, capture: bool
) -> tuple[bool, str]:
    argv = _command(root, kind)
    try:
        result = run_steps(
            root,
            [(kind, argv)],
            in_container=in_container,
            build_image=build,
            runtime=runtime,
            capture_output=capture,
            allow_network=True,  # advisory databases and dependency metadata come from the net
        )
    except (OSError, RuntimeError) as exc:
        return False, f"{exc}\n"
    return result.ok, result.output


@security_app.command("advisories")
def security_advisories(
    in_container: Annotated[bool, typer.Option("--in-container")] = False,
    build: Annotated[bool, typer.Option("--build")] = False,
    runtime: Annotated[str, typer.Option("--runtime")] = "auto",
    no_issue: Annotated[bool, typer.Option("--no-issue", help="Print findings only")] = False,
    repo_root: Annotated[Path | None, typer.Option("--repo-root")] = None,
) -> None:
    """Run the advisory command. A non-zero exit is a finding: open or update the issue."""
    root = _root(repo_root)
    ok, output = _run_configured(root, "advisories", in_container, build, runtime, capture=True)
    sys.stderr.write(output)
    if ok:
        typer.echo("advisories: no findings", err=True)
        return
    typer.echo("advisories: FINDINGS", err=True)
    if no_issue:
        return
    try:
        action, number = upsert_advisory_issue(root, output)
    except (RuntimeError, ValueError) as exc:
        typer.echo(f"ERROR: {exc}", err=True)
        raise typer.Exit(code=1) from None
    typer.echo(f"{action} security issue #{number}", err=True)


@security_app.command("sbom")
def security_sbom(
    in_container: Annotated[bool, typer.Option("--in-container")] = False,
    build: Annotated[bool, typer.Option("--build")] = False,
    runtime: Annotated[str, typer.Option("--runtime")] = "auto",
    repo_root: Annotated[Path | None, typer.Option("--repo-root")] = None,
) -> None:
    """Run the SBOM command and check that it wrote sbom_file."""
    root = _root(repo_root)
    ok, output = _run_configured(root, "sbom", in_container, build, runtime, capture=True)
    sys.stderr.write(output)
    security = _profile(root).implementation.security
    target = root / (security.sbom_file if security else "")
    if not ok or not target.is_file():
        typer.echo(f"ERROR: SBOM command failed or did not write {target}", err=True)
        raise typer.Exit(code=1)
    typer.echo(f"sbom written to {target}", err=True)
