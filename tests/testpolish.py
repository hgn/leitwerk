from __future__ import annotations

import dataclasses
import re

from testleitwerk import _sample_snapshot, _work

from leitwerk.dashboard import render_dashboard_html
from leitwerk.status import _followup_parent


def test_followup_parent_is_found_from_marker_title_and_body() -> None:
    marker = "<!-- leitwerk:followups issue=4 -->"
    assert _followup_parent("x", f"{marker}\ntext") == "4"
    assert _followup_parent("[DEFECT] Slice #3 follow-ups: a, b", "") == "3"
    assert _followup_parent("Other", "Deferred from #12 by operator") == "12"
    assert _followup_parent("Plain defect", "nothing") == ""


def _doc(**changes: object) -> str:
    snap = dataclasses.replace(_sample_snapshot(), **changes)  # type: ignore[arg-type]
    return render_dashboard_html(snap)


def test_followup_is_indented_below_slice_and_internal_issue_is_not_drawn() -> None:
    snap = _sample_snapshot()
    parent = snap.tickets[0].number
    followup = _work("40", "[DEFECT] Slice follow-ups", kind="defect", parent=parent)
    meta = _work("41", "[DASHBOARD] Project Status", kind="internal", req_ids=("REQ-0001",))
    doc = _doc(work_items=(followup,), internal_items=(meta,))
    assert f'data-a="WI-{parent}" data-b="WI-40"' in doc
    assert 'data-a="REQ-0001" data-b="WI-40"' not in doc
    assert 'data-id="WI-41"' not in doc and 'data-b="WI-41"' not in doc
    assert 'data-id="WI-40"' in doc
    assert re.search(r"1 dashboard or audit issues are not drawn", doc)


def test_columns_carry_their_own_tint_classes_and_state_bar() -> None:
    doc = _doc(work_items=(_work("40", "[DEFECT] x", kind="defect", req_ids=("REQ-0001",)),))
    assert "nd s-" in doc and " c-hlr" in doc and " c-req" in doc and " wk-defect" in doc
    assert 'class="sbar"' in doc


def test_pr_icon_never_touches_the_text() -> None:
    snap = _sample_snapshot()
    doc = render_dashboard_html(snap)
    for text, icon_x in re.findall(
        r'<text x="([\d.]+)" y="[\d.]+" class="nt2">PR #\d+ \w+</text>'
        r'<a class="ico"[^>]*><title>[^<]*</title><use [^>]*x="([\d.]+)"',
        doc,
    ):
        assert float(icon_x) - float(text) >= 6.0 * 8
