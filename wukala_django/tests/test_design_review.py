"""Fresh-context design review (04d).

The design is already debated by two architects (04a), but both hold the
brief, so a gap they filled from memory stays a gap in the document. This gate
adds the reader that never saw the brief: the design text and nothing else.

The load-bearing property is that isolation - if the brief or the debate
leaks into the reviewer's messages, the review silently becomes self-review.
"""
import json
import re

from wk_core.config import load_config
from wk_core.llm import MockLLM
from wk_runs.engine import Pipeline
from wk_runs.gates import design_review

BACKLOG = (
    "Sprint goal: expense tracker MVP.\n\n"
    "#1: تسجيل مصروف جديد (S)\n"
    "#2: عرض تقرير شهري (M) - depends on #1\n"
)
DESIGN = (
    "TECHNICAL DESIGN\n\n"
    "1. Stack: python stdlib.\n"
    "2. File plan: app.py (entry storage #1, monthly report #2).\n"
    "3. Data & interfaces: functions.\n"
    "4. Simplifications: none.\n"
    "TRACEABILITY\n#1 -> app.py storage\n#2 -> app.py report\n"
)
REVIEW = (
    "1. major - section 2: which file owns the monthly report when app.py "
    "grows? The document must name the module boundary.\n"
    "2. minor - section 1: 'stdlib' does not say how data is persisted.\n"
)


def make_pipeline(tmp_path, llm, cfg_data=None):
    cfg_file = tmp_path / "c.json"
    cfg_file.write_text(json.dumps(cfg_data or {}))
    return Pipeline(load_config(cfg_file), llm, runs_root=tmp_path / "runs")


def _responder(system, messages):
    if "FRESH-EYES REVIEWER" in system:
        return REVIEW
    user_text = "\n".join(m["content"] for m in messages if m["role"] == "user")
    if re.search(r"Role key:\s*scrum_master\b", system):
        return BACKLOG
    if re.search(r"Role key:\s*architect\b", system):
        return DESIGN
    return MockLLM._default_response(system, messages)


def _review_calls(llm):
    return [c for c in llm.calls if "FRESH-EYES REVIEWER" in c["messages"][0]["content"]]


def _artifact(tmp_path):
    found = list((tmp_path / "runs").rglob(design_review.REVIEW_FILE))
    assert len(found) == 1
    return found[0].read_text(encoding="utf-8")


def test_the_review_is_recorded_after_the_design(tmp_path, db):
    llm = MockLLM(_responder)
    run = make_pipeline(tmp_path, llm).start("تطبيق مصاريف")
    assert run.status == "done"
    text = _artifact(tmp_path)
    assert "Findings: 2." in text
    assert "module boundary" in text
    assert "no brief, no sprint" in text


def test_the_reviewer_sees_the_design_and_nothing_else(tmp_path, db):
    """The whole point: no brief, no backlog, no debate, no earlier turns."""
    llm = MockLLM(_responder)
    run = make_pipeline(tmp_path, llm).start("تطبيق مصاريف")
    assert run.status == "done"
    calls = _review_calls(llm)
    assert len(calls) == 1
    messages = calls[0]["messages"]
    assert len(messages) == 2, "a fresh reviewer gets a system prompt and the document"
    body = "\n".join(m["content"] for m in messages)
    assert "TECHNICAL DESIGN" in body
    assert "تسجيل مصروف" not in body, "the sprint backlog must not reach the reviewer"
    assert "نقاش التصميم" not in body, "the design debate must not reach the reviewer"
    assert "#1: تسجيل" not in body


def test_no_findings_is_reported_as_a_clean_review(tmp_path, db):
    def responder(system, messages):
        if "FRESH-EYES REVIEWER" in system:
            return "NO FINDINGS"
        return _responder(system, messages)

    llm = MockLLM(responder)
    run = make_pipeline(tmp_path, llm).start("تطبيق مصاريف")
    assert run.status == "done"
    text = _artifact(tmp_path)
    assert "Findings: 0." in text


def test_flag_off_skips_the_extra_call(tmp_path, db):
    llm = MockLLM(_responder)
    run = make_pipeline(
        tmp_path, llm, cfg_data={"pipeline": {"design_review": False}}
    ).start("تطبيق مصاريف")
    assert run.status == "done"
    assert _review_calls(llm) == []
    assert not list((tmp_path / "runs").rglob(design_review.REVIEW_FILE))


def test_a_long_design_is_reviewed_truncated_and_says_so():
    saved = {}

    class FakeEngine:
        config = type("C", (), {"raw": {}})()

        def _chat_with_fallback(self, run, role, model, msgs, temp):
            saved["len"] = len(msgs[1]["content"])
            return "NO FINDINGS", model

        def _save_artifact(self, run, stage, name, text):
            saved["doc"] = text

        def _activity(self, run, text):
            pass

    run = type("R", (), {"dir": "/tmp"})()
    out = "x" * (design_review.MAX_DESIGN_CHARS + 5000)
    design_review.gate(FakeEngine(), run, "design", out, [], "m", 0.2)
    assert saved["len"] < design_review.MAX_DESIGN_CHARS + 200
    assert "(reviewed truncated)" in saved["doc"]


def test_a_short_design_costs_nothing():
    class FakeEngine:
        config = type("C", (), {"raw": {}})()

        def _chat_with_fallback(self, *a, **k):
            raise AssertionError("no call for an empty design")

    out, model = design_review.gate(
        FakeEngine(), type("R", (), {"dir": "/tmp"})(), "design", "short", [], "m", 0.2
    )
    assert out == "short" and model == "m"


def test_other_stages_are_untouched():
    class FakeEngine:
        config = type("C", (), {"raw": {}})()

        def _chat_with_fallback(self, *a, **k):
            raise AssertionError("design review must not run on other stages")

    out, model = design_review.gate(
        FakeEngine(),
        type("R", (), {"dir": "/tmp"})(),
        "build",
        "x" * 500,
        [],
        "m",
        0.2,
    )
    assert out.startswith("x") and model == "m"


def test_a_rambling_answer_is_not_reported_as_clean(tmp_path, db):
    """A small model that answers in prose must not read as "no gaps"."""

    def responder(system, messages):
        if "FRESH-EYES REVIEWER" in system:
            return "The design looks mostly fine, though persistence is vague."
        return _responder(system, messages)

    llm = MockLLM(responder)
    run = make_pipeline(tmp_path, llm).start("تطبيق مصاريف")
    assert run.status == "done"
    text = _artifact(tmp_path)
    assert "Findings: unnumbered answer" in text
    assert "persistence is vague" in text


def test_count_findings_units():
    assert design_review.count_findings("NO FINDINGS") == 0
    assert design_review.count_findings("1. a\n2. b\n") == 2
    assert design_review.count_findings("") == 0
    assert design_review.count_findings("just prose") is None
