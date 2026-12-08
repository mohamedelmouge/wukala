"""BLA (Blind LLM Agents) as a delivery-protection option (M165).

The tool plants decoys so an automated reverse-engineering agent burns its
context. That is a change to what the client receives, so wukala knows the
tool, states the tradeoff, and never runs it on its own.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from wukala import rules
from wukala.rules import vendored

ROOT = Path(__file__).resolve().parent.parent
PROTECT_IDEA = "نسخة نهائية محمية من النسخ مع مفتاح تنشيط"
PROTECT_IDEA_EN = "ship an obfuscated build with tamper-proof activation keys"


@pytest.fixture(autouse=True)
def _clear_cache():
    rules.block_for.cache_clear()
    yield
    rules.block_for.cache_clear()


# -- the rule --------------------------------------------------------------

def test_the_rule_loads_at_release_time_only():
    qa = rules.block_for("django", PROTECT_IDEA, "qa")
    assert "delivery.protection.opt_in" in qa
    assert "delivery.protection.verify_before_ship" in qa
    for stage in ("design", "build"):
        assert "delivery.protection" not in rules.block_for("django", PROTECT_IDEA, stage)


def test_a_plain_delivery_does_not_carry_it():
    assert "delivery.protection" not in rules.block_for("django", "صفحة هبوط لمخبز", "qa")
    assert "delivery.protection" not in rules.block_for("django", "app with login", "qa")


def test_the_rule_says_it_is_offered_not_assumed():
    text = rules.block_for("django", PROTECT_IDEA, "qa")
    assert "offered and never assumed" in text
    assert "wukala's own repository" in text
    assert "says yes" in text


def test_the_rule_states_the_tradeoff_and_the_undo():
    text = rules.block_for("django", PROTECT_IDEA, "qa")
    assert "harder for the client's own team" in text
    assert "extra work on every call" in text
    assert "startup cost" in text
    assert "bla verify" in text
    assert "--restore" in text


def test_english_trigger_words_work_too():
    assert "delivery.protection" in rules.block_for("node", PROTECT_IDEA_EN, "qa")


def test_the_area_is_in_the_map():
    assert "Delivery protection" in rules.AREAS
    assert "delivery.protection" in [p.id for p in rules.PARTS]
    assert "Delivery protection" in rules.map_text()


# -- the tool --------------------------------------------------------------

def _bla():
    return next(t for t in vendored.TOOLS if t.id == "bla")


def test_the_tool_is_registered_with_its_license_and_the_opt_in():
    tool = _bla()
    assert tool.license == "MIT"
    assert tool.opt_in is True
    assert tool.vendored is False


def test_the_tool_entry_carries_the_exact_commands():
    reach = _bla().reach
    assert "bla-agents@3.8.1 harden . --dry-run" in reach
    assert "harden . --apply" in reach
    assert "harden . --restore" in reach


def test_the_listing_marks_it_off_by_default():
    text = vendored.index_text()
    assert "[bla]" in text
    assert "OFF by default: per-delivery opt-in" in text


# -- it never runs on its own ---------------------------------------------

def test_nothing_in_wukala_invokes_bla():
    """No module shells out to it: the only mention is the registry entry."""
    hits = []
    for path in (ROOT / "wukala").rglob("*.py"):
        if path.name == "vendored.py" and path.parent.name == "rules":
            continue
        body = path.read_text(encoding="utf-8", errors="replace")
        if "bla-agents" in body or "bla_agents" in body:
            hits.append(str(path.relative_to(ROOT)))
    assert hits == []


def test_no_bla_file_was_vendored():
    vendor = ROOT / "wukala" / "rules" / "vendor"
    assert not [p for p in vendor.rglob("*") if "bla" in p.name.lower()]
    assert not [d for d in vendor.iterdir() if d.is_dir() and d.name.lower().startswith("bla")]
