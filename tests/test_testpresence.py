"""M84: test-presence check - the degenerate case of M79's adequacy
rule (mutation testing, Petrovic et al., arXiv:2102.11378).

A QA verdict with NO test file at all: M40 validation requires files +
a Verdict line, M79 deepens the tests that exist - but a QA output
carrying only source files and a "PASS" slips past both, and with
execution off by default "PASS" is then the model's word alone. One
bounded QA repair; never blocks. pipeline.test_presence: false opts
out.
"""
import json
import re

from wukala.config import load_config
from wukala.llm import MockLLM
from wukala.pipeline import Pipeline, _has_test_file

QA_NO_TESTS = (
    "Reviewed the implementation.\n\n"
    "```path:app.py\n"
    "def add(a, b):\n"
    "    return a + b\n"
    "```\n\n"
    "Verdict: PASS\n"
)
QA_WITH_TESTS = (
    "```path:app.py\n"
    "def add(a, b):\n"
    "    return a + b\n"
    "```\n\n"
    "```path:tests/test_app.py\n"
    "from app import add\n\n"
    "def test_add():\n"
    "    assert add(1, 1) == 2\n"
    "```\n\n"
    "Verdict: PASS\n"
)


def make_pipeline(tmp_path, monkeypatch, llm, cfg_data=None):
    monkeypatch.delenv("WUKALA_MODEL", raising=False)
    monkeypatch.delenv("WUKALA_BASE_URL", raising=False)
    monkeypatch.chdir(tmp_path)
    cfg_file = tmp_path / "c.json"
    cfg_file.write_text(json.dumps(cfg_data or {}))
    return Pipeline(load_config(cfg_file), llm, runs_root=tmp_path / "runs")


def _responder(qa_output, qa_fixed=None):
    def responder(system, messages):
        user_text = "\n".join(
            m["content"] for m in messages if m["role"] == "user"
        )
        if "Role key: qa" in system:
            if "TEST PRESENCE CHECK" in user_text:
                return qa_fixed or qa_output
            if "TEST DEPTH CHECK" in user_text:
                return qa_output
            return qa_output
        if re.search(r"Role key:\s*dev\b", system):
            if "SELF-CRITIQUE (Self-Refine)" in user_text:
                return "No problems found."
        return MockLLM._default_response(system, messages)

    return responder


def _repair_calls(llm):
    return [
        c
        for c in llm.calls
        if any("TEST PRESENCE CHECK" in m["content"] for m in c["messages"])
    ]


# ---------------------------------------------------------------------------
# unit


def test_unit_test_file_detection():
    assert _has_test_file([("tests/test_app.py", "x")])
    assert _has_test_file([("app_test.py", "x")])
    assert _has_test_file([("src/foo.test.js", "x")])
    assert _has_test_file([("src/foo.spec.ts", "x")])
    assert not _has_test_file([("app.py", "x"), ("README.md", "x")])


# ---------------------------------------------------------------------------
# integration


def test_missing_tests_get_one_repair(tmp_path, monkeypatch):
    llm = MockLLM(_responder(QA_NO_TESTS, QA_WITH_TESTS))
    pipe = make_pipeline(tmp_path, monkeypatch, llm)
    state = pipe.start("تطبيق عادات")
    assert state.status == "done"
    assert len(_repair_calls(llm)) == 1
    doc = (state.dir / "07d-test-presence.md").read_text(encoding="utf-8")
    assert "Repair attempted: yes" in doc
    assert "Test file present after the repair: yes" in doc
    assert (state.dir / "deliverable" / "tests" / "test_app.py").exists()
    log = (state.dir / "00-activity.log").read_text(encoding="utf-8")
    assert "فحص وجود اختبارات" in log


def test_existing_tests_cost_zero_calls(tmp_path, monkeypatch):
    llm = MockLLM(_responder(QA_WITH_TESTS))
    pipe = make_pipeline(tmp_path, monkeypatch, llm)
    state = pipe.start("تطبيق عادات")
    assert state.status == "done"
    assert not _repair_calls(llm)
    assert not (state.dir / "07d-test-presence.md").exists()


def test_repair_never_blocks(tmp_path, monkeypatch):
    llm = MockLLM(_responder(QA_NO_TESTS, QA_NO_TESTS))
    pipe = make_pipeline(tmp_path, monkeypatch, llm)
    state = pipe.start("تطبيق عادات")
    assert state.status == "done"
    assert len(_repair_calls(llm)) == 1
    doc = (state.dir / "07d-test-presence.md").read_text(encoding="utf-8")
    assert "Test file present after the repair: no" in doc


def test_test_presence_disabled(tmp_path, monkeypatch):
    llm = MockLLM(_responder(QA_NO_TESTS, QA_WITH_TESTS))
    pipe = make_pipeline(
        tmp_path, monkeypatch, llm, {"pipeline": {"test_presence": False}}
    )
    state = pipe.start("تطبيق عادات")
    assert state.status == "done"
    assert not _repair_calls(llm)
    assert not (state.dir / "07d-test-presence.md").exists()
