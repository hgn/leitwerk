"""Language-neutral PR quality report built from files the project's own test step leaves behind.

Leitwerk never runs tests for the report. It reads an lcov file, JUnit XML files, a metrics JSON
file, `tokei --output json` and `git diff --numstat`, all named in `[implementation.report]`.
Output is deterministic: groups, files and metrics are sorted before they are emitted.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import xml.etree.ElementTree as ET
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from leitwerk.models import ReportConfig

SCHEMA_VERSION = 1
OTHER_GROUP = "other"
DEFAULT_GROUP = "all"
# Used when `test_globs` is not set. Deliberately broad and not tied to one language.
DEFAULT_TEST_GLOBS = (
    "**/tests/**",
    "**/test/**",
    "**/*_test.*",
    "**/test_*",
    "**/*.test.*",
    "**/*.spec.*",
)
MAX_FILE_ROWS = 300
NBSP = chr(0xA0)  # keeps "78.4 %" and "12 410" from wrapping in a table cell
MINUS = chr(0x2212)

Report = dict[str, Any]


@dataclass
class _Group:
    name: str
    prefix: str  # normalized, no leading "./", no trailing slash; "" matches everything
    found: int = 0
    hit: int = 0
    code_lines: int = 0
    test_lines: int = 0
    tests: int = 0
    failures: int = 0
    skipped: int = 0
    files: list[dict[str, Any]] = field(default_factory=list)


def glob_to_regex(pattern: str) -> re.Pattern[str]:
    """`**` crosses directories, `*` and `?` stay inside one path segment."""
    out: list[str] = []
    i = 0
    while i < len(pattern):
        ch = pattern[i]
        if pattern.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
            continue
        if pattern.startswith("**", i):
            out.append(".*")
            i += 2
            continue
        if ch == "*":
            out.append("[^/]*")
        elif ch == "?":
            out.append("[^/]")
        else:
            out.append(re.escape(ch))
        i += 1
    return re.compile("".join(out) + r"\Z")


def matches_any(path: str, globs: tuple[str, ...] | list[str]) -> bool:
    return any(glob_to_regex(g).match(path) for g in globs)


def normalize_path(raw: str, repo_root: Path) -> str:
    """Repo-relative POSIX path.

    An absolute path under the repo root is stripped. Any other absolute path (tests that ran in a
    container with the repo mounted elsewhere, say /workspace) loses leading segments until the
    remainder exists in the repo. Anything else is kept as it is.
    """
    text = raw.strip().replace("\\", "/")
    root_path = repo_root.resolve()
    root = root_path.as_posix().rstrip("/") + "/"
    if text.startswith(root):
        text = text[len(root) :]
    elif text.startswith("/"):
        parts = [p for p in text.split("/") if p]
        for start in range(1, len(parts)):
            rest = "/".join(parts[start:])
            if (root_path / rest).exists():
                text = rest
                break
    while text.startswith("./"):
        text = text[2:]
    return text


def _prefix(path: str) -> str:
    return path.strip().replace("\\", "/").removeprefix("./").strip("/")


def _in_prefix(path: str, prefix: str) -> bool:
    return prefix == "" or path == prefix or path.startswith(prefix + "/")


def parse_lcov(text: str) -> dict[str, tuple[int, int]]:
    """Map source path to (lines found, lines hit), counted from DA records."""
    result: dict[str, tuple[int, int]] = {}
    current: str | None = None
    lines: dict[int, int] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("SF:"):
            current = line[3:]
            lines = {}
        elif line.startswith("DA:") and current is not None:
            parts = line[3:].split(",")
            try:
                lines[int(parts[0])] = lines.get(int(parts[0]), 0) + int(float(parts[1]))
            except (ValueError, IndexError):
                continue
        elif line == "end_of_record" and current is not None:
            found, hit = result.get(current, (0, 0))
            result[current] = (
                found + len(lines),
                hit + sum(1 for hits in lines.values() if hits > 0),
            )
            current = None
    return result


@dataclass(frozen=True)
class JunitCase:
    path: str  # `file` attribute, else classname turned into a path; may be empty
    outcome: str  # "passed", "failed" or "skipped"


def parse_junit(text: str) -> list[JunitCase]:
    root = ET.fromstring(text)
    cases: list[JunitCase] = []
    for case in root.iter("testcase"):
        file_attr = case.get("file") or ""
        classname = case.get("classname") or ""
        path = file_attr or classname.replace("::", "/").replace(".", "/")
        if case.find("failure") is not None or case.find("error") is not None:
            outcome = "failed"
        elif case.find("skipped") is not None:
            outcome = "skipped"
        else:
            outcome = "passed"
        cases.append(JunitCase(path.replace("\\", "/").removeprefix("./"), outcome))
    return cases


def parse_tokei(text: str) -> list[tuple[str, int]]:
    """Per-file code lines from `tokei --output json`; embedded child languages are ignored."""
    data = json.loads(text)
    files: list[tuple[str, int]] = []
    for lang, entry in data.items():
        if lang == "Total" or not isinstance(entry, dict):
            continue
        for rep in entry.get("reports", []):
            files.append((str(rep["name"]), int(rep["stats"]["code"])))
    return sorted(files)


def parse_diff_numstat(text: str) -> list[tuple[str, int, int]]:
    """(path, added, removed) per file; binary files count as zero lines."""
    rows: list[tuple[str, int, int]] = []
    for line in text.splitlines():
        parts = line.split("\t", 2)
        if len(parts) != 3:
            continue
        add, rem, path = parts
        rows.append((path, int(add) if add.isdigit() else 0, int(rem) if rem.isdigit() else 0))
    return sorted(rows)


def _git(repo_root: Path, args: list[str]) -> str | None:
    proc = subprocess.run(
        ["git", "-C", str(repo_root), *args],
        capture_output=True,
        text=True,
        check=False,
        env={**os.environ, "LC_ALL": "C"},
    )
    return proc.stdout if proc.returncode == 0 else None


def _find_base_ref(repo_root: Path, base_ref: str | None) -> str | None:
    candidates = [base_ref] if base_ref else []
    candidates += ["origin/HEAD", "origin/main", "origin/master", "main", "master"]
    for ref in candidates:
        if ref and _git(repo_root, ["rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"]):
            return ref
    return None


def _tokei_output(repo_root: Path, paths: list[str]) -> str | None:
    if shutil.which("tokei") is None:
        return None
    proc = subprocess.run(
        ["tokei", "--output", "json", *paths],
        cwd=str(repo_root),
        capture_output=True,
        text=True,
        check=False,
    )
    return proc.stdout if proc.returncode == 0 else None


def _read(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def build_report(
    repo_root: Path,
    config: ReportConfig,
    *,
    project: str,
    base_ref: str | None = None,
) -> Report:
    """Collect everything the profile names into one JSON-serialisable dict."""
    notes: list[str] = []
    specs = [(g.name, _prefix(g.path)) for g in config.group_by] or [(DEFAULT_GROUP, "")]
    groups = {name: _Group(name, prefix) for name, prefix in specs}
    explicit = bool(config.group_by)
    test_globs = tuple(config.test_globs) or DEFAULT_TEST_GLOBS

    def group_for(path: str) -> _Group:
        for group in groups.values():
            if _in_prefix(path, group.prefix):
                return group
        return groups.setdefault(OTHER_GROUP, _Group(OTHER_GROUP, ""))

    has_coverage = bool(config.lcov)
    if has_coverage:
        text = _read(repo_root / config.lcov)
        if text is None:
            notes.append(f"lcov file not found: {config.lcov}")
            has_coverage = False
        else:
            for raw, (found, hit) in sorted(parse_lcov(text).items()):
                path = normalize_path(raw, repo_root)
                group = group_for(path)
                group.found += found
                group.hit += hit
                group.files.append({"path": path, "found": found, "hit": hit})

    has_tests = False
    per_group_tests = True
    tests_total = _Group("total", "")
    if config.junit:
        cases: list[JunitCase] = []
        for rel in config.junit:
            text = _read(repo_root / rel)
            if text is None:
                notes.append(f"junit file not found: {rel}")
                continue
            try:
                cases.extend(
                    replace(case, path=normalize_path(case.path, repo_root))
                    for case in parse_junit(text)
                )
            except ET.ParseError as exc:
                notes.append(f"junit file unreadable: {rel} ({exc})")
        if cases:
            has_tests = True
            per_group_tests = _count_tests(cases, groups, group_for, explicit, notes)
            tests_total = _Group("total", "")
            for case in cases:
                _add_case(tests_total, case)

    has_loc = False
    if config.loc_paths:
        out = _tokei_output(repo_root, config.loc_paths)
        if out is None:
            notes.append("code lines skipped: tokei is not installed or failed")
        else:
            has_loc = True
            for raw, code in parse_tokei(out):
                path = normalize_path(raw, repo_root)
                group = group_for(path)
                if matches_any(path, test_globs):
                    group.test_lines += code
                else:
                    group.code_lines += code

    metrics: list[dict[str, Any]] = []
    if config.metrics:
        text = _read(repo_root / config.metrics)
        if text is None:
            notes.append(f"metrics file not found: {config.metrics}")
        else:
            try:
                metrics = _load_metrics(text)
            except (ValueError, KeyError, TypeError) as exc:
                notes.append(f"metrics file unreadable: {config.metrics} ({exc})")

    ordered = sorted(groups.values(), key=lambda g: (g.name == OTHER_GROUP, g.name))
    ordered = [g for g in ordered if g.name != OTHER_GROUP or _has_data(g)]
    report: Report = {
        "schema": SCHEMA_VERSION,
        "project": project,
        "commit": (_git(repo_root, ["rev-parse", "--short=8", "HEAD"]) or "").strip(),
        "columns": {"coverage": has_coverage, "loc": has_loc, "tests": has_tests},
        "groups": [
            _group_json(g, has_coverage, has_loc, has_tests and per_group_tests) for g in ordered
        ],
        "change": _change_stats(repo_root, base_ref, test_globs, notes),
        "metrics": metrics,
        "notes": notes,
    }
    report["total"] = _total_json(report["groups"], has_coverage, has_loc, tests_total, has_tests)
    return report


def _has_data(group: _Group) -> bool:
    return bool(group.files or group.code_lines or group.test_lines or group.tests)


def _count_tests(
    cases: list[JunitCase],
    groups: dict[str, _Group],
    group_for: Callable[[str], _Group],
    explicit: bool,
    notes: list[str],
) -> bool:
    """Attribute cases to groups by path. Returns False when no case maps to a group."""
    if not explicit:
        for case in cases:
            _add_case(group_for(case.path), case)
        return True
    dirnames = {g.name: g.prefix.rsplit("/", 1)[-1] for g in groups.values() if g.prefix}
    mapped = [(case, _case_group(case.path, groups, dirnames)) for case in cases]
    if all(target is None for _, target in mapped):
        notes.append("junit cases carry no path that matches a group; tests shown as total only")
        return False
    for case, target in mapped:
        _add_case(target or group_for(case.path), case)
    return True


def _case_group(path: str, groups: dict[str, _Group], dirnames: dict[str, str]) -> _Group | None:
    if not path:
        return None
    for group in groups.values():
        if group.prefix and _in_prefix(path, group.prefix):
            return group
    first = path.split("/", 1)[0]
    for name, dirname in sorted(dirnames.items()):
        if dirname == first:
            return groups[name]
    return None


def _add_case(group: _Group, case: JunitCase) -> None:
    group.tests += 1
    if case.outcome == "failed":
        group.failures += 1
    elif case.outcome == "skipped":
        group.skipped += 1


def _load_metrics(text: str) -> list[dict[str, Any]]:
    raw = json.loads(text)
    if not isinstance(raw, list):
        msg = "expected a JSON list of metric objects"
        raise TypeError(msg)
    metrics = []
    for item in raw:
        entry: dict[str, Any] = {
            "name": str(item["name"]),
            "value": float(item["value"]),
            "unit": str(item.get("unit", "")),
        }
        if item.get("group"):
            entry["group"] = str(item["group"])
        metrics.append(entry)
    return sorted(metrics, key=lambda m: (m.get("group", ""), m["name"]))


def _percent(hit: int, found: int) -> float | None:
    return round(100.0 * hit / found, 4) if found else None


def _group_json(group: _Group, coverage: bool, loc: bool, tests: bool) -> dict[str, Any]:
    entry: dict[str, Any] = {"name": group.name}
    if coverage:
        entry["coverage"] = {
            "found": group.found,
            "hit": group.hit,
            "percent": _percent(group.hit, group.found),
        }
        entry["files"] = sorted(group.files, key=lambda f: f["path"])
    if loc:
        entry["code_lines"] = group.code_lines
        entry["test_lines"] = group.test_lines
    if tests:
        entry["tests"] = {
            "total": group.tests,
            "failures": group.failures,
            "skipped": group.skipped,
        }
    return entry


def _total_json(
    groups: list[dict[str, Any]], coverage: bool, loc: bool, cases: _Group, tests: bool
) -> dict[str, Any]:
    total: dict[str, Any] = {"name": "Total"}
    if coverage:
        found = sum(g["coverage"]["found"] for g in groups)
        hit = sum(g["coverage"]["hit"] for g in groups)
        total["coverage"] = {"found": found, "hit": hit, "percent": _percent(hit, found)}
    if loc:
        total["code_lines"] = sum(g["code_lines"] for g in groups)
        total["test_lines"] = sum(g["test_lines"] for g in groups)
    if tests:
        total["tests"] = {
            "total": cases.tests,
            "failures": cases.failures,
            "skipped": cases.skipped,
        }
    return total


def _change_stats(
    repo_root: Path,
    base_ref: str | None,
    test_globs: tuple[str, ...] | list[str],
    notes: list[str],
) -> dict[str, Any] | None:
    ref = _find_base_ref(repo_root, base_ref)
    if ref is None:
        notes.append("change stats skipped: no base branch found")
        return None
    base = (_git(repo_root, ["merge-base", "HEAD", ref]) or "").strip()
    if not base:
        notes.append(f"change stats skipped: no merge base with {ref} (shallow clone?)")
        return None
    text = _git(repo_root, ["diff", "--numstat", "--no-renames", base])
    if text is None:
        notes.append("change stats skipped: git diff failed")
        return None
    rows = parse_diff_numstat(text)
    added = sum(r[1] for r in rows)
    removed = sum(r[2] for r in rows)
    test_total = sum(r[1] + r[2] for r in rows if matches_any(r[0], test_globs))
    touched = added + removed
    return {
        "base": ref,
        "files": len(rows),
        "added": added,
        "removed": removed,
        "test_share": round(100.0 * test_total / touched, 1) if touched else 0.0,
    }


def _num(value: float) -> str:
    if float(value).is_integer():
        return f"{int(value):,}".replace(",", NBSP)
    return f"{value:,.2f}".rstrip("0").rstrip(".").replace(",", NBSP)


def _delta(now: float | None, before: float | None, *, decimals: int = 0, unit: str = "") -> str:
    if now is None or before is None:
        return ""
    diff = round(now - before, decimals if decimals else 2)
    if diff == 0:
        return f" (±0{unit})"
    sign = "+" if diff > 0 else MINUS
    mag = abs(diff)
    text = f"{mag:.{decimals}f}" if decimals else _num(mag)
    return f" ({sign}{text}{unit})"


def _coverage_cell(entry: dict[str, Any], before: dict[str, Any] | None) -> str:
    pct = entry["coverage"]["percent"]
    if pct is None:
        return "n/a"
    prev = before["coverage"]["percent"] if before and "coverage" in before else None
    return f"{pct:.1f}{NBSP}%" + _delta(pct, prev, decimals=1)


def _count_cell(now: int, before: dict[str, Any] | None, key: str) -> str:
    prev = before.get(key) if before else None
    return _num(now) + _delta(now, prev)


def _tests_cell(entry: dict[str, Any], before: dict[str, Any] | None) -> str:
    tests = entry.get("tests")
    if tests is None:
        return "-"
    prev = before["tests"]["total"] if before and before.get("tests") else None
    cell = _num(tests["total"]) + _delta(tests["total"], prev)
    if tests["failures"]:
        cell += f" \u00b7 {tests['failures']} failed"
    if tests["skipped"]:
        cell += f" \u00b7 {tests['skipped']} skipped"
    return cell


def _row(entry: dict[str, Any], before: dict[str, Any] | None, columns: dict[str, bool]) -> str:
    cells = [entry["name"]]
    if columns["coverage"]:
        cells.append(_coverage_cell(entry, before))
    if columns["loc"]:
        cells.append(_count_cell(entry["code_lines"], before, "code_lines"))
        cells.append(_count_cell(entry["test_lines"], before, "test_lines"))
    if columns["tests"]:
        cells.append(_tests_cell(entry, before))
    return "| " + " | ".join(cells) + " |"


def _metric_line(metric: dict[str, Any], before: dict[str, Any] | None) -> str:
    unit = f"{NBSP}{metric['unit']}" if metric["unit"] else ""
    label = f"{metric['group']} / {metric['name']}" if metric.get("group") else metric["name"]
    prev = before["value"] if before else None
    delta = _delta(metric["value"], prev, unit=unit) if prev is not None else ""
    return f"{label}: {_num(metric['value'])}{unit}{delta}"


def render_markdown(
    report: Report,
    baseline: Report | None = None,
    *,
    title: str = "PR report",
    baseline_label: str = "main",
) -> str:
    """Compact table, change line, project metrics and a per-file coverage block."""
    head = f"**{report['project']} {title}**"
    if baseline is not None and baseline.get("commit"):
        head += f" · compared with {baseline_label} `{baseline['commit']}`"
    out = [head, ""]

    columns = report["columns"]
    before_groups = {g["name"]: g for g in baseline["groups"]} if baseline else {}
    if any(columns.values()):
        titles = ["Group"]
        if columns["coverage"]:
            titles.append("Coverage")
        if columns["loc"]:
            titles += ["Code lines", "Test lines"]
        if columns["tests"]:
            titles.append("Tests")
        out.append("| " + " | ".join(titles) + " |")
        out.append("|" + "---|" * len(titles))
        for entry in report["groups"]:
            out.append(_row(entry, before_groups.get(entry["name"]), columns))
        if len(report["groups"]) > 1:
            before_total = baseline["total"] if baseline else None
            row = _row({**report["total"], "name": "**Total**"}, before_total, columns)
            out.append(row)
        out.append("")

    change = report.get("change")
    if change and change["files"]:
        out.append(
            f"**This change:** {change['files']} files, +{_num(change['added'])} / "
            f"{MINUS}{_num(change['removed'])} lines, {change['test_share']:.0f}{NBSP}% tests"
        )
        out.append("")

    if report["metrics"]:
        before = (
            {(m.get("group", ""), m["name"]): m for m in baseline["metrics"]} if baseline else {}
        )
        for metric in report["metrics"]:
            prev = before.get((metric.get("group", ""), metric["name"]))
            out.append(f"- {_metric_line(metric, prev)}")
        out.append("")

    if report["notes"]:
        out.extend(f"_Note: {note}_" for note in report["notes"])
        out.append("")

    files = sorted(
        (f for g in report["groups"] for f in g.get("files", [])), key=lambda f: f["path"]
    )
    if files:
        out.append("<details><summary>Coverage per file</summary>")
        out.append("")
        out.append("| File | Lines | Coverage |")
        out.append("|---|---|---|")
        for f in files[:MAX_FILE_ROWS]:
            pct = _percent(f["hit"], f["found"])
            shown = "n/a" if pct is None else f"{pct:.1f}{NBSP}%"
            out.append(f"| {f['path']} | {f['hit']}/{f['found']} | {shown} |")
        if len(files) > MAX_FILE_ROWS:
            out.append(f"| _{len(files) - MAX_FILE_ROWS} more files not shown_ | | |")
        out.append("")
        out.append("</details>")
        out.append("")
    return "\n".join(out).rstrip("\n") + "\n"
