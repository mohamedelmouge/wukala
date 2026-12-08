"""Vendored front-end skills (M164): the ten GitHub tools the user sent.

Two halves: the files are copied verbatim and stay verifiable against their
recorded sha256, and the rules map loads only the ones a given idea and stage
need, inside a visible character budget.
"""
from __future__ import annotations

import json

import pytest

from wk_teams import rules
from wk_teams.rules import vendored

ALLOWED_LICENSES = {"Apache-2.0", "MIT", "custom (see LICENSE)"}


@pytest.fixture(autouse=True)
def _clear_cache():
    rules.block_for.cache_clear()
    yield
    rules.block_for.cache_clear()


# -- provenance ------------------------------------------------------------

def test_every_vendored_file_matches_its_recorded_checksum():
    assert vendored.verify() == []


def test_every_entry_records_repo_commit_license_and_source_row():
    sources = vendored._sources()
    for item in vendored.REGISTRY:
        assert item.repo.startswith("https://github.com/"), item.id
        assert len(item.commit) == 40, item.id
        assert item.license in ALLOWED_LICENSES, item.id
        row = sources[f"{item.tool}/{item.entry}"]
        assert row["commit"] == item.commit, item.id
        assert row["license"] == item.license, item.id
        assert int(row["bytes"]) > 0, item.id


def test_a_license_file_sits_next_to_every_tool():
    for tool in {item.tool for item in vendored.REGISTRY}:
        assert (vendored.VENDOR_DIR / tool / "LICENSE").is_file(), tool


def test_the_upstream_text_is_not_rewritten():
    """The entry file starts with upstream front matter, not our prose."""
    skill = vendored.REGISTRY[0]
    head = skill.path.read_text(encoding="utf-8")[:80]
    assert head.startswith("---") or head.lstrip().startswith("#")


# -- what the map loads ----------------------------------------------------

def test_landing_page_design_loads_the_frontend_skills():
    block = rules.block_for("django", "صفحة هبوط لشركة تأمين", "design")
    assert "VENDORED SKILLS" in block
    assert "frontend.impeccable" in block
    assert "frontend.hallmark" in block
    assert "github.com/pbakaus/impeccable" in block


def test_no_ui_idea_still_loads_no_rules():
    assert rules.block_for("django", "تطبيق لتتبع المصاريف اليومية", "build") == ""


def test_motion_idea_loads_the_transitions_skills():
    block = rules.block_for("django", "dashboard with animation on hover", "build")
    assert "motion.transitions" in block
    assert "transitions.dev" in block


def test_copy_idea_loads_the_marketing_skills():
    block = rules.block_for("django", "landing page copy and a strong CTA", "design")
    assert "copy.marketing.copywriting" in block
    assert "marketingskills" in block


def test_extraction_idea_loads_designlang():
    block = rules.block_for("django", "redesign an existing site, keep its brand", "design")
    assert "designextract.extract" in block


def test_licensing_rules_do_not_ride_along_unless_something_is_copied():
    plain = rules.block_for("django", "واجهة داشبورد بسيطة", "build")
    assert "VENDORED SKILLS" in plain
    assert "license.check_before_copy" not in plain
    copied = rules.block_for("django", "واجهة داشبورد فيها أيقونات من مكتبة جاهزة", "build")
    assert "license.check_before_copy" in copied


def test_qa_stage_does_not_carry_skill_text():
    block = rules.block_for("django", "صفحة هبوط لشركة تأمين", "qa")
    assert "VENDORED SKILLS" not in block


# -- the budget ------------------------------------------------------------

def test_budget_cuts_visibly_and_names_the_source():
    block = rules.block_for("django", "صفحة هبوط لشركة تأمين", "design", vendor_budget=400)
    assert "VENDORED SKILLS" in block
    assert "not loaded" in block and "first 400 of" in block
    assert "source: https://github.com/" in block
    vendored_part = block.split("VENDORED SKILLS", 1)[1]
    # headers and markers add some text; the bodies stay near the budget
    assert len(vendored_part) < 4000


def test_zero_budget_keeps_the_links_only():
    block = rules.block_for("django", "صفحة هبوط لشركة تأمين", "design", vendor_budget=0)
    assert "VENDORED SKILLS" in block
    assert "not loaded" in block
    assert "---\nname:" not in block


def test_a_missing_file_is_reported_not_dropped(monkeypatch):
    monkeypatch.setattr(vendored, "_read", lambda item: None)
    block = vendored.block_for("design", ["Frontend"], budget=1000)
    assert "missing on disk" in block


def test_a_broken_sources_file_is_reported_in_the_block(monkeypatch, tmp_path):
    bad = tmp_path / "SOURCES.json"
    bad.write_text("{not json", encoding="utf-8")
    monkeypatch.setattr(vendored, "SOURCES_FILE", bad)
    block = rules.block_for("django", "صفحة هبوط لشركة تأمين", "design")
    assert "مش قادر أتحقق من المصادر" in block


def test_broken_sources_raises_a_clear_error(monkeypatch, tmp_path):
    bad = tmp_path / "SOURCES.json"
    bad.write_text(json.dumps({"entries": "not a list"}), encoding="utf-8")
    monkeypatch.setattr(vendored, "SOURCES_FILE", bad)
    with pytest.raises(ValueError) as err:
        vendored.verify()
    assert "entries" in str(err.value)


# -- the listing -----------------------------------------------------------

def test_index_lists_skills_and_the_tools_that_are_not_rules():
    text = vendored.index_text()
    for item in vendored.REGISTRY:
        assert item.id in text
    for tool in vendored.TOOLS:
        assert tool.id in text
    assert "free-for.dev" in text
    assert "no license file" in text
    assert "agent-browser" in text


def test_map_text_shows_the_vendored_areas():
    text = rules.map_text()
    assert "vendored skills" in text
    assert "Frontend: frontend.impeccable" in text
    assert "Motion: motion.transitions" in text


def test_trigger_words_match_arabic_and_english():
    import re

    assert re.search(vendored.UI_TRIGGERS, "واجهة التطبيق")
    assert re.search(vendored.UI_TRIGGERS, "a dashboard screen")
    assert not re.search(vendored.UI_TRIGGERS, "a cron job that sends email")
