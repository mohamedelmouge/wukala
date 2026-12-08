"""Requirements-to-code traceability gate (05h), ported (R2Code's
self-reflective consistency verification, arXiv:2604.22432 - extends the M66
design-time gate).

The dev ends every build with a BUILD TRACEABILITY section mapping each file
to the backlog ids it implements; a local (zero-call) gate checks that every
tagged backlog item is traced to a file. Missing coverage triggers one
targeted build revision instead of surfacing in review as a dropped story. A
run is never blocked: remaining gaps are recorded in 05h-build-traceability.md.
"""
import json
import re

from wk_core.config import load_config
from wk_core.llm import MockLLM
from wk_runs.engine import Pipeline
from wk_runs.gates.build_traceability import build_trace_ids

BACKLOG = (
    "Sprint goal: expense tracker MVP.\n\n"
    "#1: تسجيل مصروف جديد (S)\n"
    "#2: عرض تقرير شهري (M) - depends on #1\n"
    "3. Risk note: scope creep.\n"
)
DESIGN_FULL = (
    "TECHNICAL DESIGN\n\n1. Stack: python stdlib.\n"
    "2. File plan: app.py (entry storage #1, monthly report #2).\n"
    "3. Data & interfaces: functions.\n"
    "4. Simplifications: none.\n"
    "TRACEABILITY\n#1 -> app.py storage\n#2 -> app.py report\n"
)
BUILD_PARTIAL = (
    "```path:app.py\ndef add(item):\n    return item\n```\n\n"
    "BUILD TRACEABILITY\napp.py: #1\n"
)
BUILD_NO_SECTION = (
    "```path:app.py\n# implements #1 and #2\ndef add(item):\n    return item\n```\n"
)
BUILD_FULL = (
    "```path:app.py\ndef add(item):\n    return item\n\ndef report():\n    return []\n```\n\n"
    "BUILD TRACEABILITY\napp.py: #1, #2\n"
)


def make_pipeline(tmp_path, llm, cfg_data=None):
    cfg_file = tmp_path / "c.json"
    cfg_file.write_text(json.dumps(cfg_data or {}))
    return Pipeline(load_config(cfg_file), llm, runs_root=tmp_path / "runs")


def _responder(build_output):
    def responder(system, messages):
        user_text = "\n".join(m["content"] for m in messages if m["role"] == "user")
        if re.search(r"Role key:\s*scrum_master\b", system):
            return BACKLOG
        if re.search(r"Role key:\s*architect\b", system):
            return DESIGN_FULL
        if re.search(r"Role key:\s*dev\b", system):
            if "BUILD TRACEABILITY GATE FAILED" in user_text:
                return BUILD_FULL
            return build_output
        return MockLLM._default_response(system, messages)

    return responder


def _revision_calls(llm):
    return [
        c
        for c in llm.calls
        if any("BUILD TRACEABILITY GATE FAILED" in m["content"] for m in c["messages"])
    ]


def test_unit_trace_ids_only_count_the_section():
    text = "```path:a.py\n# does #1\npass\n```\nBUILD TRACEABILITY\na.py: #2\n"
    assert build_trace_ids(text) == ["#2"]
    assert build_trace_ids("no section here #9") == []


def test_missing_coverage_triggers_one_targeted_revision(tmp_path, db):
    llm = MockLLM(_responder(BUILD_PARTIAL))
    run = make_pipeline(tmp_path, llm).start("تطبيق مصاريف")
    assert run.status == "done"
    assert len(_revision_calls(llm)) == 1
    docs = list((tmp_path / "runs").rglob("05h-build-traceability.md"))
    assert docs
    text = docs[0].read_text(encoding="utf-8")
    assert "#1: covered" in text and "#2: covered" in text
    assert "revised by the gate: yes" in text
    build = list((tmp_path / "runs").rglob("05-build-log.md"))[0].read_text(encoding="utf-8")
    assert "app.py: #1, #2" in build


def test_comment_ids_do_not_fake_coverage(tmp_path, db):
    llm = MockLLM(_responder(BUILD_NO_SECTION))
    run = make_pipeline(tmp_path, llm).start("تطبيق مصاريف")
    assert run.status == "done"
    assert len(_revision_calls(llm)) == 1


def test_full_coverage_costs_zero_calls(tmp_path, db):
    llm = MockLLM(_responder(BUILD_FULL))
    run = make_pipeline(tmp_path, llm).start("تطبيق مصاريف")
    assert run.status == "done"
    assert _revision_calls(llm) == []
    docs = list((tmp_path / "runs").rglob("05h-build-traceability.md"))
    assert "revised by the gate: no" in docs[0].read_text(encoding="utf-8")


def test_flag_off_skips_the_gate(tmp_path, db):
    llm = MockLLM(_responder(BUILD_PARTIAL))
    run = make_pipeline(tmp_path, llm, cfg_data={"pipeline": {"traceability": False}}).start(
        "تطبيق مصاريف"
    )
    assert run.status == "done"
    assert _revision_calls(llm) == []
    assert not list((tmp_path / "runs").rglob("05h-build-traceability.md"))


def test_unnumbered_backlog_is_a_noop(tmp_path, db):
    llm = MockLLM()  # default backlog has no tagged items
    run = make_pipeline(tmp_path, llm).start("تطبيق عادات بسيط")
    assert run.status == "done"
    assert not list((tmp_path / "runs").rglob("05h-build-traceability.md"))
