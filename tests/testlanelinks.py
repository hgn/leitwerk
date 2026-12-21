from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from datetime import UTC

import testflow
from testflow import T0

from leitwerk.dashlanes import run_target, ticket_svg
from leitwerk.flowdata import Run, timed_runs
from leitwerk.github import JournalStep
from leitwerk.metrics import StepMetric, TicketRunMetric

REPO = "https://github.com/o/r"


def _run(**kw: str) -> Run:
    base = dict(sha="", url="", pr_url="")
    base.update(kw)
    return Run(
        "7", "reviewer", "claude", "claude-sonnet-5-6", "ok", T0, T0, 0, 0, 1, False, "high", **base
    )


def test_target_prefers_review_then_commit_then_pr_then_issue() -> None:
    review = f"{REPO}/pull/179#pullrequestreview-5"
    pr = f"{REPO}/pull/179"
    assert run_target(_run(url=review, sha="abcdef123", pr_url=pr), REPO) == (
        review,
        "PR #179 review",
    )
    assert run_target(_run(sha="abcdef123", pr_url=pr), REPO) == (
        f"{REPO}/commit/abcdef123",
        "commit abcdef1",
    )
    assert run_target(_run(pr_url=pr), REPO) == (pr, "PR #179")
    assert run_target(_run(), REPO) == (f"{REPO}/issues/7", "issue #7")
    assert run_target(_run(), "") == ("", "")


def test_bars_are_anchors_with_the_target_in_the_tooltip() -> None:
    runs = timed_runs(testflow._loop())
    svg = ticket_svg(runs, UTC, REPO)
    root = ET.fromstring(svg)
    anchors = [e for e in root.iter() if e.tag.endswith("}a") or e.tag == "a"]
    assert len(anchors) == 5
    for a in anchors:
        assert a.get("target") == "_blank" and "noopener" in (a.get("rel") or "")
        assert a.get("href", "").startswith(REPO)
    assert re.search(r"opens issue #7", svg)
    assert "<a " not in ticket_svg(runs, UTC)  # no GitHub remote, no links


def test_new_step_fields_are_recorded_and_old_lines_still_load() -> None:
    step = StepMetric("reviewer", "claude", "claude-sonnet-5-6", "ok", 5.0, sha="a" * 40, url="u")
    record = TicketRunMetric.from_dict(
        TicketRunMetric(
            "2026-12-01T10:00:00Z", "7", "t", "approved", 1, True, 5.0, 1, 1, 0.0, steps=(step,)
        ).to_dict()
    )
    assert (record.steps[0].sha, record.steps[0].url) == ("a" * 40, "u")
    old = TicketRunMetric.from_dict({"steps": [{"role": "reviewer", "adapter": "codex"}]})
    assert (old.steps[0].sha, old.steps[0].url) == ("", "")
    assert JournalStep("r", "claude", "m", "ok", 1.0, "d", sha="x", url="y").url == "y"


def test_commit_sha_is_stamped_on_the_newest_implementer_step() -> None:
    from leitwerk.cli import _stamp_step_sha

    steps = [
        JournalStep("implementer", "claude", "m", "ok", 1.0, "first"),
        JournalStep("reviewer", "claude", "m", "ok", 1.0, "r"),
        JournalStep("implementer", "claude", "m", "ok", 1.0, "second"),
    ]
    _stamp_step_sha(steps, "implementer", "deadbeef")
    assert [s.sha for s in steps] == ["", "", "deadbeef"]
