"""M69: interface grounding gate on the build (De-Hallucinator,
Eghbali & Pradel, arXiv:2401.01701).

The design's interface list is the project-specific API reference; the
gate grounds the build in it locally: every interface the design
declares (bullet lines `- name(...)`) must be defined in the code.
Drift - a renamed or dropped designed function - is what breaks the QA
tests written against the design, so it costs one targeted repair here
instead. A run is never blocked: remaining gaps are recorded in
05j-interface-grounding.md.
"""
import json
import re

from wk_core.config import load_config
from wk_core.llm import MockLLM
from wk_runs.engine import Pipeline
from wk_runs.gates import interface_grounding

DESIGN_IFACES = (
    "TECHNICAL DESIGN\n\n1. Stack: python stdlib.\n"
    "2. File plan: app.py.\n"
    "3. Data & interfaces:\n"
    "- add(entry) -> dict\n"
    "- report(month) -> list\n"
    "- GET /report\n"
    "4. Simplifications: none.\n"
)
BUILD_MISSING = (
    "```path:app.py\n"
    "def add(entry):\n"
    "    return entry\n"
    "```\n"
)
BUILD_FULL = (
    "```path:app.py\n"
    "def add(entry):\n"
    "    return entry\n"
    "\n"
    "def report(month):\n"
    "    return [month]\n"
    "```\n"
)
BUILD_JS_ARROW = (
    "```path:app.js\n"
    "const add = (entry) => entry;\n"
    "const report = (month) => [month];\n"
    "```\n"
)


def make_pipeline(tmp_path, monkeypatch, llm, cfg_data=None):
    monkeypatch.delenv("WUKALA_MODEL", raising=False)
    monkeypatch.delenv("WUKALA_BASE_URL", raising=False)
    monkeypatch.chdir(tmp_path)
    cfg_file = tmp_path / "c.json"
    cfg_file.write_text(json.dumps(cfg_data or {}))
    return Pipeline(load_config(cfg_file), llm, runs_root=tmp_path / "runs")


def _responder(build):
    def responder(system, messages):
        user_text = "\n".join(
            m["content"] for m in messages if m["role"] == "user"
        )
        if re.search(r"Role key:\s*architect\b", system):
            return DESIGN_IFACES
        if re.search(r"Role key:\s*dev\b", system):
            if "INTERFACE GROUNDING FAILED" in user_text:
                return BUILD_FULL
            return build
        return MockLLM._default_response(system, messages)

    return responder


def _repair_calls(llm):
    return [
        c
        for c in llm.calls
        if any(
            "INTERFACE GROUNDING FAILED" in m["content"]
            for m in c["messages"]
        )
    ]


def test_unit_interfaces_come_from_bullet_lines_only():
    names = interface_grounding.design_interfaces(
        "3. Data & interfaces:\n"
        "- add(entry) -> dict\n"
        "- GET /report\n"
        "prose mentioning call_now(x) is ignored\n"
        "- add(entry) -> dict\n"
    )
    assert names == ["add"]


def test_missing_interface_triggers_one_repair(tmp_path, monkeypatch, db):
    llm = MockLLM(_responder(BUILD_MISSING))
    pipe = make_pipeline(tmp_path, monkeypatch, llm)
    run = pipe.start("تطبيق مصاريف")
    assert run.status == "done"
    assert len(_repair_calls(llm)) == 1
    docs = list((tmp_path / "runs").rglob("05j-interface-grounding.md"))
    assert docs
    text = docs[0].read_text(encoding="utf-8")
    assert "- add: defined" in text and "- report: defined" in text
    assert "repaired by the gate: yes" in text
    build = list((tmp_path / "runs").rglob("05-build-log.md"))[0].read_text(
        encoding="utf-8"
    )
    assert "def report(month):" in build


def test_conforming_build_costs_zero_calls(tmp_path, monkeypatch, db):
    llm = MockLLM(_responder(BUILD_FULL))
    pipe = make_pipeline(tmp_path, monkeypatch, llm)
    run = pipe.start("تطبيق مصاريف")
    assert run.status == "done"
    assert _repair_calls(llm) == []
    docs = list((tmp_path / "runs").rglob("05j-interface-grounding.md"))
    assert "repaired by the gate: no" in docs[0].read_text(encoding="utf-8")


def test_assignment_form_counts_as_a_definition(tmp_path, monkeypatch, db):
    llm = MockLLM(_responder(BUILD_JS_ARROW))
    pipe = make_pipeline(tmp_path, monkeypatch, llm)
    run = pipe.start("تطبيق مصاريف")
    assert run.status == "done"
    # const add = (...) is a definition, not drift
    assert _repair_calls(llm) == []


def test_flag_off_skips_the_gate(tmp_path, monkeypatch, db):
    llm = MockLLM(_responder(BUILD_MISSING))
    pipe = make_pipeline(
        tmp_path, monkeypatch, llm,
        cfg_data={"pipeline": {"interface_grounding": False}},
    )
    run = pipe.start("تطبيق مصاريف")
    assert run.status == "done"
    assert _repair_calls(llm) == []
    assert not list((tmp_path / "runs").rglob("05j-interface-grounding.md"))
