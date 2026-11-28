"""M70: QA traceability gate (requirements-based test generation -
Yang et al. survey, arXiv:2505.02015).

The sprint->design->build chain (M66/M67) now ends at the tests: the QA
ends its report with a TEST TRACEABILITY section mapping every backlog
id to the test that covers it, and a local (zero-call) gate checks
coverage. Missing coverage triggers one targeted QA revision instead of
shipping a PASS with an unverified story. A run is never blocked:
remaining gaps are recorded in 07a-qa-traceability.md.
"""
import json
import re

from wukala.config import load_config
from wukala.llm import MockLLM
from wukala.pipeline import Pipeline

BACKLOG = (
    "Sprint goal: expense tracker MVP.\n\n"
    "#1: تسجيل مصروف جديد (S)\n"
    "#2: عرض تقرير شهري (M) - depends on #1\n"
    "3. Risk note: scope creep.\n"
)
DESIGN_TRACED = (
    "TECHNICAL DESIGN\n\n1. Stack: python stdlib.\n"
    "2. File plan: app.py (entry storage #1, monthly report #2).\n"
    "3. Data & interfaces: functions.\n"
    "4. Simplifications: none.\n"
    "TRACEABILITY\n#1 -> app.py storage\n#2 -> app.py report\n"
)
BUILD_TRACED = (
    "```path:app.py\n"
    "def add(entry):\n"
    "    return entry\n"
    "\n"
    "def report(month):\n"
    "    return [month]\n"
    "```\n\n"
    "BUILD TRACEABILITY\n"
    "app.py: #1, #2\n"
)
QA_PARTIAL = (
    "```path:tests/test_app.py\n"
    "def test_add():\n"
    "    assert add('x') == 'x'\n"
    "```\n\n"
    "Criterion #1: met.\n\n"
    "TEST TRACEABILITY\n"
    "#1: test_add\n\n"
    "Verdict: PASS\n"
)
QA_FULL = (
    "```path:tests/test_app.py\n"
    "def test_add():\n"
    "    assert add('x') == 'x'\n"
    "\n"
    "def test_report():\n"
    "    assert report('m') == ['m']\n"
    "```\n\n"
    "Criterion #1: met.\nCriterion #2: met.\n\n"
    "TEST TRACEABILITY\n"
    "#1: test_add\n#2: test_report\n\n"
    "Verdict: PASS\n"
)


def make_pipeline(tmp_path, monkeypatch, llm, cfg_data=None):
    monkeypatch.delenv("WUKALA_MODEL", raising=False)
    monkeypatch.delenv("WUKALA_BASE_URL", raising=False)
    monkeypatch.chdir(tmp_path)
    cfg_file = tmp_path / "c.json"
    cfg_file.write_text(json.dumps(cfg_data or {}))
    return Pipeline(load_config(cfg_file), llm, runs_root=tmp_path / "runs")


def _responder(qa_output):
    def responder(system, messages):
        user_text = "\n".join(
            m["content"] for m in messages if m["role"] == "user"
        )
        if re.search(r"Role key:\s*scrum_master\b", system):
            return BACKLOG
        if re.search(r"Role key:\s*architect\b", system):
            return DESIGN_TRACED
        if re.search(r"Role key:\s*dev\b", system):
            return BUILD_TRACED
        if re.search(r"Role key:\s*qa\b", system):
            if "QA TRACEABILITY GATE FAILED" in user_text:
                return QA_FULL
            return qa_output
        return MockLLM._default_response(system, messages)

    return responder


def _revision_calls(llm):
    return [
        c
        for c in llm.calls
        if any(
            "QA TRACEABILITY GATE FAILED" in m["content"]
            for m in c["messages"]
        )
    ]


def test_unit_qa_trace_ids_stop_at_the_verdict():
    text = (
        "TEST TRACEABILITY\n#1: test_add\n\n"
        "Verdict: PASS\n"
        "#2 is mentioned after the verdict and must not count\n"
    )
    assert Pipeline._qa_trace_ids(text) == ["#1"]
    assert Pipeline._qa_trace_ids("no section, just #3") == []


def test_missing_test_coverage_triggers_one_revision(tmp_path, monkeypatch):
    llm = MockLLM(_responder(QA_PARTIAL))
    pipe = make_pipeline(tmp_path, monkeypatch, llm)
    state = pipe.start("تطبيق مصاريف")
    assert state.status == "done"
    assert len(_revision_calls(llm)) == 1
    docs = list((tmp_path / "runs").rglob("07a-qa-traceability.md"))
    assert docs
    text = docs[0].read_text(encoding="utf-8")
    assert "#1: covered" in text and "#2: covered" in text
    assert "revised by the gate: yes" in text
    qa = list((tmp_path / "runs").rglob("07-qa.md"))[0].read_text(
        encoding="utf-8"
    )
    assert "#2: test_report" in qa and "Verdict: PASS" in qa


def test_full_test_coverage_costs_zero_calls(tmp_path, monkeypatch):
    llm = MockLLM(_responder(QA_FULL))
    pipe = make_pipeline(tmp_path, monkeypatch, llm)
    state = pipe.start("تطبيق مصاريف")
    assert state.status == "done"
    assert _revision_calls(llm) == []
    docs = list((tmp_path / "runs").rglob("07a-qa-traceability.md"))
    assert "revised by the gate: no" in docs[0].read_text(encoding="utf-8")


def test_flag_off_skips_the_gate(tmp_path, monkeypatch):
    llm = MockLLM(_responder(QA_PARTIAL))
    pipe = make_pipeline(
        tmp_path, monkeypatch, llm, cfg_data={"pipeline": {"traceability": False}}
    )
    state = pipe.start("تطبيق مصاريف")
    assert state.status == "done"
    assert _revision_calls(llm) == []
    assert not list((tmp_path / "runs").rglob("07a-qa-traceability.md"))
