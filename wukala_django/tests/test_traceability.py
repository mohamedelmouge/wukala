"""Design traceability gate (04c), ported (ReqToCode, arXiv:2603.13999 - M66).

Backlog items are already numbered; the architect ends the design with a
traceability section mapping every #n to a file or interface, and a local
(zero-call) gate checks coverage. Missing coverage triggers one targeted
design revision instead of letting the drift surface after the build. A run is
never blocked: remaining gaps are recorded in 04c-traceability.md.
"""
import json
import re

from wk_core.config import load_config
from wk_core.llm import MockLLM
from wk_runs.engine import Pipeline
from wk_runs.gates.qa_traceability import backlog_ids

BACKLOG = (
    "Sprint goal: expense tracker MVP.\n\n"
    "#1: تسجيل مصروف جديد (S)\n"
    "#2: عرض تقرير شهري (M) - depends on #1\n"
    "3. Risk note: scope creep.\n"
)
DESIGN_PARTIAL = (
    "TECHNICAL DESIGN\n\n1. Stack: python stdlib.\n"
    "2. File plan: app.py handles entry storage for #1.\n"
    "3. Data & interfaces: functions.\n"
    "4. Simplifications: none.\n"
    "TRACEABILITY\n#1 -> app.py storage\n"
)
DESIGN_FULL = (
    "TECHNICAL DESIGN\n\n1. Stack: python stdlib.\n"
    "2. File plan: app.py (entry storage #1, monthly report #2).\n"
    "3. Data & interfaces: functions.\n"
    "4. Simplifications: none.\n"
    "TRACEABILITY\n#1 -> app.py storage\n#2 -> app.py report\n"
)


def make_pipeline(tmp_path, llm, cfg_data=None):
    cfg_file = tmp_path / "c.json"
    cfg_file.write_text(json.dumps(cfg_data or {}))
    return Pipeline(load_config(cfg_file), llm, runs_root=tmp_path / "runs")


def _responder(system, messages):
    user_text = "\n".join(m["content"] for m in messages if m["role"] == "user")
    if re.search(r"Role key:\s*scrum_master\b", system):
        return BACKLOG
    if re.search(r"Role key:\s*architect\b", system):
        if "TRACEABILITY CHECK FAILED" in user_text:
            return DESIGN_FULL
        return DESIGN_PARTIAL
    return MockLLM._default_response(system, messages)


def _revision_calls(llm):
    return [
        c
        for c in llm.calls
        if any("TRACEABILITY CHECK FAILED" in m["content"] for m in c["messages"])
    ]


def test_unit_backlog_ids():
    ids = backlog_ids("#1: first\n#2: second depends on #1\n3. no tag\n2026 plans")
    assert ids == ["#1", "#2"]
    assert backlog_ids("no numbers here") == []


def test_missing_coverage_triggers_one_targeted_revision(tmp_path, db):
    llm = MockLLM(_responder)
    run = make_pipeline(tmp_path, llm).start("تطبيق مصاريف")
    assert run.status == "done"
    assert len(_revision_calls(llm)) == 1
    docs = list((tmp_path / "runs").rglob("04c-traceability.md"))
    assert docs
    text = docs[0].read_text(encoding="utf-8")
    assert "#1: covered" in text and "#2: covered" in text
    assert "revised by the gate: yes" in text
    design = list((tmp_path / "runs").rglob("04-design.md"))[0].read_text(encoding="utf-8")
    assert "#2 -> app.py report" in design


def test_full_coverage_costs_zero_calls(tmp_path, db):
    def responder(system, messages):
        if re.search(r"Role key:\s*scrum_master\b", system):
            return BACKLOG
        if re.search(r"Role key:\s*architect\b", system):
            return DESIGN_FULL
        return MockLLM._default_response(system, messages)

    llm = MockLLM(responder)
    run = make_pipeline(tmp_path, llm).start("تطبيق مصاريف")
    assert run.status == "done"
    assert _revision_calls(llm) == []
    docs = list((tmp_path / "runs").rglob("04c-traceability.md"))
    assert "revised by the gate: no" in docs[0].read_text(encoding="utf-8")


def test_flag_off_skips_the_gate(tmp_path, db):
    llm = MockLLM(_responder)
    run = make_pipeline(tmp_path, llm, cfg_data={"pipeline": {"traceability": False}}).start(
        "تطبيق مصاريف"
    )
    assert run.status == "done"
    assert _revision_calls(llm) == []
    assert not list((tmp_path / "runs").rglob("04c-traceability.md"))


def test_unnumbered_backlog_is_a_noop(tmp_path, db):
    llm = MockLLM()  # default backlog has no numbered items
    run = make_pipeline(tmp_path, llm).start("تطبيق عادات بسيط")
    assert run.status == "done"
    assert not list((tmp_path / "runs").rglob("04c-traceability.md"))
