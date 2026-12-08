"""Stub-function check (05n), ported (SonarQube S1186 / pylint W0107 - M80).

A stub body (`pass`, `...`, bare `return`, `raise NotImplementedError`) passes
syntax, imports, traceability and interface grounding - the name IS defined -
yet does nothing, and with execution off by default nothing downstream
catches it. The check is a fully local AST scan of the build output; stubs go
back to the dev for one bounded repair. Never blocks a run; remaining stubs
are recorded in 05n-stub-check.md. pipeline.stub_check: false opts out.
"""
import json
import re

from wk_core.config import load_config
from wk_core.llm import MockLLM
from wk_runs.engine import Pipeline
from wk_runs.gates.staticgate import stub_functions

STUBBED = (
    "Implementation.\n\n"
    "```path:app.py\n"
    "def add(entry):\n"
    "    return entry\n"
    "\n"
    "def report(month):\n"
    "    pass\n"
    "```\n"
)
IMPLEMENTED = (
    "Implementation fixed.\n\n"
    "```path:app.py\n"
    "def add(entry):\n"
    "    return entry\n"
    "\n"
    "def report(month):\n"
    "    return [month]\n"
    "```\n"
)


def make_pipeline(tmp_path, llm, cfg_data=None):
    cfg_file = tmp_path / "c.json"
    cfg_file.write_text(json.dumps(cfg_data or {}))
    return Pipeline(load_config(cfg_file), llm, runs_root=tmp_path / "runs")


def _responder(build_output):
    def responder(system, messages):
        user_text = "\n".join(m["content"] for m in messages if m["role"] == "user")
        if re.search(r"Role key:\s*dev\b", system):
            if "STUB CHECK" in user_text:
                return IMPLEMENTED
            if "SELF-CRITIQUE (Self-Refine)" in user_text:
                return "No problems found."
            if "Rewrite the COMPLETE implementation" in user_text:
                return build_output
            return build_output
        return MockLLM._default_response(system, messages)

    return responder


def _repair_calls(llm):
    return [
        c
        for c in llm.calls
        if any("STUB CHECK" in m["content"] for m in c["messages"])
    ]


def test_unit_stub_variants_flagged():
    files = [
        ("app.py", "def a():\n    pass\n"),
        ("app.py", "def b():\n    ...\n"),
        ("app.py", "def c():\n    return None\n"),
        ("app.py", "def d():\n    raise NotImplementedError\n"),
        ("app.py", "def e():\n    'docs'\n    pass\n"),
    ]
    assert [fn for _, fn in stub_functions(files)] == ["a", "b", "c", "d", "e"]


def test_unit_real_code_never_flagged():
    files = [
        ("app.py", "def real():\n    return compute()\n"),
        ("app.py", "def __init__(self):\n    pass\n"),
        (
            "app.py",
            "from abc import abstractmethod\n"
            "class A:\n    @abstractmethod\n    def f(self):\n        pass\n",
        ),
        ("tests/test_x.py", "def test_owned_by_m79():\n    pass\n"),
        ("broken.py", "def f(:\n"),
        ("app.js", "function f() {}\n"),
    ]
    assert stub_functions(files) == []


def test_stubs_get_one_repair(tmp_path, db):
    llm = MockLLM(_responder(STUBBED))
    run = make_pipeline(tmp_path, llm).start("تطبيق عادات")
    assert run.status == "done"
    assert len(_repair_calls(llm)) == 1
    app = (run.dir / "deliverable" / "app.py").read_text(encoding="utf-8")
    assert "return [month]" in app
    doc = (run.dir / "05n-stub-check.md").read_text(encoding="utf-8")
    assert "report" in doc and "Repaired files: app.py" in doc
    assert "Still stubs after the repair: none" in doc
    log = (run.dir / "00-activity.log").read_text(encoding="utf-8")
    assert "الدوال الفاضية" in log


def test_implemented_code_never_fires(tmp_path, db):
    llm = MockLLM(_responder(IMPLEMENTED))
    run = make_pipeline(tmp_path, llm).start("تطبيق عادات")
    assert run.status == "done"
    assert not _repair_calls(llm)
    assert not (run.dir / "05n-stub-check.md").exists()


def test_stub_check_disabled(tmp_path, db):
    llm = MockLLM(_responder(STUBBED))
    run = make_pipeline(tmp_path, llm, {"pipeline": {"stub_check": False}}).start(
        "تطبيق عادات"
    )
    assert run.status == "done"
    assert not _repair_calls(llm)
    assert not (run.dir / "05n-stub-check.md").exists()
