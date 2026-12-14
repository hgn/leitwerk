from __future__ import annotations

import dataclasses
import json
import re
from datetime import UTC
from pathlib import Path

import pytest
from testleitwerk import _sample_snapshot, demo_project  # noqa: F401
from typer.testing import CliRunner

from leitwerk import modelspec
from leitwerk.cli import app as cli_app
from leitwerk.config import load_roles_config
from leitwerk.dashboard import render_dashboard_html
from leitwerk.dashlanes import ticket_svg
from leitwerk.dashparts import role_color
from leitwerk.flowdata import timed_runs
from leitwerk.metrics import TicketRunMetric
from leitwerk.modelprofile import load_profiles, profile_entries

SPECS = [
    "anthropic:claude-opus-5-5@high/claude",
    "openai:gpt-6.2-astra@high/codex",
    "google:gemini-4-hydrogen@medium/agy",
    "google:gemini-4-neon@none/agy",
]


@pytest.mark.parametrize("text", SPECS)
def test_parse_format_round_trip(text: str) -> None:
    spec = modelspec.parse(text)
    assert str(spec) == text == modelspec.format_spec(spec)


@pytest.mark.parametrize("alias", ["opus", "sonnet", "haiku"])
def test_aliases_are_rejected_with_the_allowed_form(alias: str) -> None:
    with pytest.raises(modelspec.ModelSpecError, match=r"alias.*claude-"):
        modelspec.parse(f"anthropic:{alias}@high/claude")


@pytest.mark.parametrize(
    "text",
    [
        "anthropic:claude-opus-5-5@none/claude",  # none is agy only
        "openai:gpt-6.2-sol@max/codex",  # codex stops at xhigh
        "anthropic:claude-opus-5-5@huge/claude",
        "google:gemini-4-hydrogen-medium@medium/agy",  # suffix belongs after @
        "openai:claude-opus-5-5@high/codex",  # model of another maker
        "anthropic:claude-opus-5-5@high/gemini",  # unknown harness
        "claude-opus-5-5",
    ],
)
def test_bad_specs_are_rejected(text: str) -> None:
    with pytest.raises(modelspec.ModelSpecError):
        modelspec.parse(text)


def test_legacy_triples_map_to_the_canonical_form() -> None:
    assert str(modelspec.from_legacy("claude", "sonnet", "high")) == SPECS[0].replace(
        "opus", "sonnet"
    )
    assert str(modelspec.from_legacy("agy", "gemini-4-hydrogen-medium", "medium")) == SPECS[2]
    assert modelspec.legacy_label("agy", "gemini-4-hydrogen-high") == (
        "google:gemini-4-hydrogen@high/agy"
    )
    assert modelspec.legacy_label("codex", "gpt-6.2-sol") == "openai:gpt-6.2-sol@?/codex"
    assert modelspec.legacy_label("unknown", "unknown") == "unknown/unknown"


def test_template_profiles_are_all_specs_and_valid(demo_project: Path) -> None:  # noqa: F811
    data = load_profiles(demo_project / ".leitwerk")
    assert len(data["profiles"]) == 7
    for name in data["profiles"]:
        for entry in profile_entries(data, name).values():
            assert isinstance(entry, str)
            modelspec.parse(entry)


def test_old_inline_tables_still_load_and_migrate(demo_project: Path) -> None:  # noqa: F811
    path = demo_project / ".leitwerk/config/model-profiles.toml"
    text = path.read_text(encoding="utf-8")
    row = 'implementer = "anthropic:claude-sonnet-5-5@high/claude"'
    assert row in text
    path.write_text(
        text.replace(
            row, 'implementer = { adapter = "claude", model = "sonnet", effort = "high" }'
        ),
        encoding="utf-8",
    )
    local = demo_project / ".leitwerk/local.toml"
    local.write_text('model_profile = "claude-heavy"\n', encoding="utf-8")
    assert load_roles_config(demo_project).roles["implementer"].model == "claude-sonnet-5-5"
    res = CliRunner().invoke(
        cli_app, ["model-profile", "--migrate", "--repo-root", str(demo_project)]
    )
    assert res.exit_code == 0, res.output
    assert row in path.read_text(encoding="utf-8")
    assert "adapter" not in path.read_text(encoding="utf-8")


def test_old_roles_toml_is_converted_on_load(demo_project: Path) -> None:  # noqa: F811
    roles = demo_project / ".leitwerk/config/roles.toml"
    legacy = (
        '[roles.implementer]\nadapter = "agy"\nmodel = "gemini-4-hydrogen-high"\n'
        'effort = "high"\ntimeout_seconds = 900\n'
    )
    migrated = modelspec.migrate_roles_text(legacy)
    assert migrated.splitlines()[1] == 'spec = "google:gemini-4-hydrogen@high/agy"'
    assert modelspec.uses_legacy_form(legacy) and not modelspec.uses_legacy_form(migrated)
    assert roles.is_file()


def test_old_metric_record_is_mapped_at_read_time() -> None:
    old = {
        "timestamp": "2026-12-01T10:00:00Z",
        "issue_number": "1",
        "steps": [
            {"role": "reviewer", "adapter": "claude", "model": "sonnet", "elapsed_seconds": 5},
            {
                "role": "implementer",
                "adapter": "agy",
                "model": "gemini-4-hydrogen-medium",
                "elapsed_seconds": 5,
            },
        ],
    }
    record = TicketRunMetric.from_dict(old)
    assert [s.spec for s in record.steps] == [
        "anthropic:claude-sonnet-5-5@?/claude",
        "google:gemini-4-hydrogen@medium/agy",
    ]
    new = TicketRunMetric.from_dict(json.loads(json.dumps(record.to_dict())))
    assert [s.spec for s in new.steps] == [s.spec for s in record.steps]
    step = record.to_dict()["steps"][0]
    assert step["spec"] == "anthropic:claude-sonnet-5-5@?/claude"
    assert (step["maker"], step["harness"], step["model"]) == (
        "anthropic",
        "claude",
        "claude-sonnet-5-5",
    )
    unknown = TicketRunMetric.from_dict({"steps": [{"adapter": "unknown", "model": "unknown"}]})
    assert unknown.steps[0].spec == "unknown/unknown"


def test_dashboard_shows_canonical_specs_and_milestone_links() -> None:
    doc = render_dashboard_html(_sample_snapshot())
    assert "anthropic:claude-haiku-5-5@?/claude" in doc
    assert "openai:gpt-6.2-sol@?/codex" in doc
    assert "claude-haiku-5-5@" in doc and ">haiku<" not in doc
    assert re.search(r'class="msrow[^"]*" role="link" tabindex="0" data-go="milestones/', doc)
    assert re.search(r'<details class="ms" id="ms-[a-z0-9-]+"', doc)


def test_lane_bars_are_coloured_per_role_and_labelled_with_the_spec() -> None:
    import testflow

    runs = timed_runs(testflow._loop())
    svg = ticket_svg(runs, UTC)
    for role in ("implementer", "reviewer"):
        assert f'fill="{role_color(role)}"' in svg
    assert "openai:gpt-6.2-sol@?/codex" in svg and "anthropic:claude-sonnet-5-5@?/claude" in svg
    assert 'class="lane-spec"' in svg


def test_milestones_tab_is_collapsed_by_default() -> None:
    doc = render_dashboard_html(_sample_snapshot())
    heads = re.findall(r'<details class="ms" id="ms-[a-z0-9-]+"([^>]*)>', doc)
    assert heads and all("open" not in h for h in heads)


def test_cards_start_collapsed() -> None:
    doc = render_dashboard_html(_sample_snapshot())
    cards = re.findall(r'<details class="card s-[a-z]+" data-kind="[a-z]+"([^>]*)>', doc)
    assert cards and all("open" not in c for c in cards)
    assert 'data-act="cards-compact" class="on"' in doc


def test_logo_is_sanitized_inlined_and_used_as_favicon(tmp_path: Path) -> None:
    from leitwerk.dashlogo import load_logo, sanitize_svg

    evil = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="40" height="20" onload="x()">'
        '<script>alert(1)</script><a href="https://evil.example"><rect width="4" height="4"/></a>'
        '<foreignObject><div/></foreignObject><circle r="2" style="fill:url(http://e/x)"/></svg>'
    )
    clean = sanitize_svg(evil)
    for bad in ("script", "onload", "evil.example", "foreignObject", "url("):
        assert bad not in clean
    assert 'viewBox="0 0 40 20"' in clean and "<rect" in clean
    assert sanitize_svg("<html/>") == "" and sanitize_svg("not xml") == ""
    (tmp_path / "logo.svg").write_text(evil, encoding="utf-8")
    assert load_logo(tmp_path, "logo.svg") == clean
    assert load_logo(tmp_path, "../outside.svg") == ""
    doc = render_dashboard_html(dataclasses.replace(_sample_snapshot(), logo_svg=clean))
    assert '<div class="brand"><svg' in doc and 'rel="icon" type="image/svg+xml"' in doc
    assert 'class="logo"' not in doc.split("<main>")[0].split('<div class="brand">')[1][:30]
