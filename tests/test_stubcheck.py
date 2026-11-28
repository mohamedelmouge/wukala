"""M80: stub-function check (SonarQube S1186 / pylint W0107).

A stub body (`pass`, `...`, bare `return`, `raise NotImplementedError`)
passes syntax, imports, traceability and interface grounding - the name
IS defined - yet does nothing, and with execution off by default nothing
downstream catches it. The check is a fully local AST scan of the build
output; stubs go back to the dev for one bounded repair. Never blocks a
run; remaining stubs are recorded in 05n-stub-check.md.
pipeline.stub_check: false opts out.
"""
import json
import re

from wukala.config import load_config
from wukala.llm import MockLLM
from wukala.pipeline import Pipeline
from wukala.staticgate import stub_functions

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


def make_pipeline(tmp_path, monkeypatch, llm, cfg_data=None):
    monkeypatch.delenv("WUKALA_MODEL", raising=False)
    monkeypatch.delenv("WUKALA_BASE_URL", raising=False)
    monkeypatch.chdir(tmp_path)
    cfg_file = tmp_path / "c.json"
    cfg_file.write_text(json.dumps(cfg_data or {}))
    return Pipeline(load_config(cfg_file), llm, runs_root=tmp_path / "runs")


def _responder(build_output):
    def responder(system, messages):
        user_text = "\n".join(
            m["content"] for m in messages if m["role"] == "user"
        )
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


# ---------------------------------------------------------------------------
# unit: the AST scan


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
        ("app.py", "def __init__(self):\n    pass\n"),  # dunder: legit empty
        ("app.py", "from abc import abstractmethod\n"
                   "class A:\n    @abstractmethod\n    def f(self):\n        pass\n"),
        ("tests/test_x.py", "def test_owned_by_m79():\n    pass\n"),
        ("broken.py", "def f(:\n"),
        ("app.js", "function f() {}\n"),
    ]
    assert stub_functions(files) == []


# ---------------------------------------------------------------------------
# integration


def test_stubs_get_one_repair(tmp_path, monkeypatch):
    llm = MockLLM(_responder(STUBBED))
    pipe = make_pipeline(tmp_path, monkeypatch, llm)
    state = pipe.start("تطبيق عادات")
    assert state.status == "done"
    assert len(_repair_calls(llm)) == 1
    app = (state.dir / "deliverable" / "app.py").read_text(encoding="utf-8")
    assert "return [month]" in app
    doc = (state.dir / "05n-stub-check.md").read_text(encoding="utf-8")
    assert "report" in doc and "Repaired files: app.py" in doc
    assert "Still stubs after the repair: none" in doc
    log = (state.dir / "00-activity.log").read_text(encoding="utf-8")
    assert "الدوال الفاضية" in log


def test_implemented_code_never_fires(tmp_path, monkeypatch):
    llm = MockLLM(_responder(IMPLEMENTED))
    pipe = make_pipeline(tmp_path, monkeypatch, llm)
    state = pipe.start("تطبيق عادات")
    assert state.status == "done"
    assert not _repair_calls(llm)
    assert not (state.dir / "05n-stub-check.md").exists()


def test_stub_check_disabled(tmp_path, monkeypatch):
    llm = MockLLM(_responder(STUBBED))
    pipe = make_pipeline(
        tmp_path, monkeypatch, llm, {"pipeline": {"stub_check": False}}
    )
    state = pipe.start("تطبيق عادات")
    assert state.status == "done"
    assert not _repair_calls(llm)
    assert not (state.dir / "05n-stub-check.md").exists()
