"""The perf/cost budget doc must stay in sync with the actual flags."""

from pathlib import Path

from wukala.smoke import FAST_FLAGS

GUIDE = Path(__file__).resolve().parent.parent / "DELIVERY_GUIDE.md"


def test_budget_doc_lists_every_fast_flag():
    text = GUIDE.read_text(encoding="utf-8")
    for key in FAST_FLAGS:
        assert key in text, f"fast-profile flag {key} missing from DELIVERY_GUIDE.md"


def test_budget_doc_has_fast_profile_block():
    text = GUIDE.read_text(encoding="utf-8")
    assert '"pipeline"' in text
    assert "design_debate" in text
