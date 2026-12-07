"""M79: test-depth check (mutation-testing adequacy - Petrović et al.,
arXiv:2102.11378).

A test function with no real assertion (or only a constant one like
`assert True`) kills zero mutants: the suite passes while verifying
nothing. The check is a fully local AST scan of the qa output's test
files; shallow tests go back to the QA engineer for one bounded repair.
A run is never blocked; remaining shallow tests are recorded in
07c-test-depth.md. pipeline.test_depth: false opts out.
"""
import json
import re

from wk_core.config import load_config
from wk_core.llm import MockLLM
from wk_runs.engine import Pipeline
from wk_runs.gates.staticgate import shallow_test_functions

BACKLOG = (
    "Sprint goal: expense tracker MVP.\n\n"
    "#1: تسجيل مصروف جديد (S)\n"
    "2. Risk note: scope creep.\n"
)
DESIGN_TRACED = (
    "TECHNICAL DESIGN\n\n1. Stack: python stdlib.\n"
    "2. File plan: app.py (entry storage #1).\n"
    "3. Data & interfaces: functions.\n"
    "4. Simplifications: none.\n"
    "TRACEABILITY\n#1 -> app.py storage\n"
)
BUILD_TRACED = (
    "```path:app.py\n"
    "def add(entry):\n"
    "    return entry\n"
    "```\n\n"
    "BUILD TRACEABILITY\n"
    "app.py: #1\n"
)
QA_SHALLOW = (
    "```path:tests/test_app.py\n"
    "def test_add():\n"
    "    assert True\n"
    "```\n\n"
    "Criterion #1: met.\n\n"
    "TEST TRACEABILITY\n"
    "#1: test_add\n\n"
    "Verdict: PASS\n"
)
QA_DEEP = (
    "```path:tests/test_app.py\n"
    "def test_add():\n"
    "    assert add('x') == 'x'\n"
    "```\n\n"
    "Criterion #1: met.\n\n"
    "TEST TRACEABILITY\n"
    "#1: test_add\n\n"
    "Verdict: PASS\n"
)
QA_FIXED = (
    "```path:tests/test_app.py\n"
    "def test_add():\n"
    "    assert add('x') == 'x'\n"
    "```\n"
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
            if "TEST DEPTH CHECK" in user_text:
                return QA_FIXED
            return qa_output
        return MockLLM._default_response(system, messages)

    return responder


def _repair_calls(llm):
    return [
        c
        for c in llm.calls
        if any("TEST DEPTH CHECK" in m["content"] for m in c["messages"])
    ]


# ---------------------------------------------------------------------------
# unit: the AST scan


def test_unit_flags_constant_and_missing_assertions():
    files = [
        ("tests/test_a.py", "def test_x():\n    assert True\n"),
        ("tests/test_b.py", "def test_y():\n    pass\n"),
        ("tests/test_c.py", "def test_z():\n    assert add(1) == 1\n"),
        ("tests/test_d.py", "def test_w(self):\n    self.assertTrue(x)\n"),
        ("tests/test_e.py", "import pytest\ndef test_v():\n    with pytest.raises(ValueError):\n        f()\n"),
        ("app.py", "def test_not_a_test_module():\n    pass\n"),
        ("tests/conftest.py", "def test_fixture_like():\n    pass\n"),
        ("tests/test_broken.py", "def test_f(:\n"),
    ]
    assert shallow_test_functions(files) == [
        ("tests/test_a.py", "test_x"),
        ("tests/test_b.py", "test_y"),
    ]


# ---------------------------------------------------------------------------
# integration


def test_shallow_tests_get_one_repair(tmp_path, monkeypatch):
    llm = MockLLM(_responder(QA_SHALLOW))
    pipe = make_pipeline(tmp_path, monkeypatch, llm)
    state = pipe.start("تطبيق مصاريف")
    assert state.status == "done"
    assert len(_repair_calls(llm)) == 1
    test_file = (state.dir / "deliverable" / "tests" / "test_app.py").read_text(
        encoding="utf-8"
    )
    assert "assert add('x') == 'x'" in test_file
    doc = (state.dir / "07c-test-depth.md").read_text(encoding="utf-8")
    assert "test_add" in doc and "Repaired files: tests/test_app.py" in doc
    assert "Still shallow after the repair: none" in doc
    log = (state.dir / "00-activity.log").read_text(encoding="utf-8")
    assert "عمق الاختبارات" in log


def test_deep_tests_never_fire(tmp_path, monkeypatch):
    llm = MockLLM(_responder(QA_DEEP))
    pipe = make_pipeline(tmp_path, monkeypatch, llm)
    state = pipe.start("تطبيق مصاريف")
    assert state.status == "done"
    assert not _repair_calls(llm)
    assert not (state.dir / "07c-test-depth.md").exists()


def test_depth_check_disabled(tmp_path, monkeypatch):
    llm = MockLLM(_responder(QA_SHALLOW))
    pipe = make_pipeline(
        tmp_path, monkeypatch, llm, {"pipeline": {"test_depth": False}}
    )
    state = pipe.start("تطبيق مصاريف")
    assert state.status == "done"
    assert not _repair_calls(llm)
    assert not (state.dir / "07c-test-depth.md").exists()
