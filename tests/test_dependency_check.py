"""M68: package-hallucination gate on the build (Spracklen et al.,
"We Have a Package for You!", arXiv:2406.10279, USENIX Security 2025).

Open-source models hallucinate ~21.7% of package names, and a
hallucinated name is a supply-chain hole (an attacker can publish it).
Dev rule 5 already forbids dependencies the design did not name; this
gate enforces it locally: every third-party import (Python via AST,
JS/TS via import/require specifiers) must appear in the design text.
Drift costs one targeted repair; a run is never blocked - remaining
violations are recorded in 05i-dependency-check.md.
"""
import json
import re

from wukala.config import load_config
from wukala.llm import MockLLM
from wukala.pipeline import Pipeline

DESIGN_PLAIN = (
    "TECHNICAL DESIGN\n\n1. Stack: python standard library only.\n"
    "2. File plan: app.py.\n3. Data & interfaces: functions.\n"
    "4. Simplifications: none.\n"
)
DESIGN_FASTAPI = (
    "TECHNICAL DESIGN\n\n1. Stack: python with fastapi.\n"
    "2. File plan: app.py.\n3. Data & interfaces: functions.\n"
    "4. Simplifications: none.\n"
)
DESIGN_YAML = (
    "TECHNICAL DESIGN\n\n1. Stack: python with PyYAML for config.\n"
    "2. File plan: app.py.\n3. Data & interfaces: functions.\n"
    "4. Simplifications: none.\n"
)
BUILD_HALLUC = (
    "```path:app.py\n"
    "import os\n"
    "import reqwests\n\n"
    "def main():\n"
    "    return reqwests.get('x')\n"
    "```\n"
)
BUILD_FIXED = (
    "```path:app.py\n"
    "import os\n"
    "import urllib.request\n\n"
    "def main():\n"
    "    return urllib.request\n"
    "```\n"
)
BUILD_FASTAPI = (
    "```path:app.py\n"
    "from fastapi import FastAPI\n\n"
    "app = FastAPI()\n"
    "```\n"
)
BUILD_YAML = (
    "```path:app.py\n"
    "import yaml\n\n"
    "def load(s):\n"
    "    return yaml.safe_load(s)\n"
    "```\n"
)


def make_pipeline(tmp_path, monkeypatch, llm, cfg_data=None):
    monkeypatch.delenv("WUKALA_MODEL", raising=False)
    monkeypatch.delenv("WUKALA_BASE_URL", raising=False)
    monkeypatch.chdir(tmp_path)
    cfg_file = tmp_path / "c.json"
    cfg_file.write_text(json.dumps(cfg_data or {}))
    return Pipeline(load_config(cfg_file), llm, runs_root=tmp_path / "runs")


def _responder(design, build):
    def responder(system, messages):
        user_text = "\n".join(
            m["content"] for m in messages if m["role"] == "user"
        )
        if re.search(r"Role key:\s*architect\b", system):
            return design
        if re.search(r"Role key:\s*dev\b", system):
            if "DEPENDENCY CHECK FAILED" in user_text:
                return BUILD_FIXED
            return build
        return MockLLM._default_response(system, messages)

    return responder


def _repair_calls(llm):
    return [
        c
        for c in llm.calls
        if any(
            "DEPENDENCY CHECK FAILED" in m["content"] for m in c["messages"]
        )
    ]


def test_unit_python_imports_skip_stdlib_and_siblings():
    code = "import os\nimport json\nimport helper\nimport requests\n"
    deps = Pipeline._third_party_imports("app.py", code, {"helper"})
    assert deps == {"requests"}


def test_unit_js_imports_skip_relative_builtin_and_scope_correctly():
    code = (
        "import x from './local';\n"
        "const fs = require('fs');\n"
        "const p = require('node:path');\n"
        "import y from 'express';\n"
        "import z from '@scope/pkg/sub';\n"
    )
    deps = Pipeline._third_party_imports("app.js", code, set())
    assert deps == {"express", "@scope/pkg"}


def test_unnamed_import_triggers_one_repair(tmp_path, monkeypatch):
    llm = MockLLM(_responder(DESIGN_PLAIN, BUILD_HALLUC))
    pipe = make_pipeline(tmp_path, monkeypatch, llm)
    state = pipe.start("تطبيق مصاريف")
    assert state.status == "done"
    assert len(_repair_calls(llm)) == 1
    docs = list((tmp_path / "runs").rglob("05i-dependency-check.md"))
    assert docs
    text = docs[0].read_text(encoding="utf-8")
    assert "Unnamed in the design: none" in text
    assert "repaired by the gate: yes" in text
    build = list((tmp_path / "runs").rglob("05-build-log.md"))[0].read_text(
        encoding="utf-8"
    )
    assert "urllib.request" in build and "reqwests" not in build


def test_design_named_import_costs_zero_calls(tmp_path, monkeypatch):
    llm = MockLLM(_responder(DESIGN_FASTAPI, BUILD_FASTAPI))
    pipe = make_pipeline(tmp_path, monkeypatch, llm)
    state = pipe.start("تطبيق مصاريف")
    assert state.status == "done"
    assert _repair_calls(llm) == []
    docs = list((tmp_path / "runs").rglob("05i-dependency-check.md"))
    text = docs[0].read_text(encoding="utf-8")
    assert "app.py: fastapi" in text
    assert "repaired by the gate: no" in text


def test_package_alias_clears_the_import(tmp_path, monkeypatch):
    llm = MockLLM(_responder(DESIGN_YAML, BUILD_YAML))
    pipe = make_pipeline(tmp_path, monkeypatch, llm)
    state = pipe.start("تطبيق مصاريف")
    assert state.status == "done"
    # design named PyYAML, code imports yaml: the alias clears it
    assert _repair_calls(llm) == []


def test_flag_off_skips_the_gate(tmp_path, monkeypatch):
    llm = MockLLM(_responder(DESIGN_PLAIN, BUILD_HALLUC))
    pipe = make_pipeline(
        tmp_path, monkeypatch, llm,
        cfg_data={"pipeline": {"dependency_check": False}},
    )
    state = pipe.start("تطبيق مصاريف")
    assert state.status == "done"
    assert _repair_calls(llm) == []
    assert not list((tmp_path / "runs").rglob("05i-dependency-check.md"))


def test_unparseable_build_code_is_skipped_not_a_crash():
    """M160: a null byte in generated code raised ValueError out of
    ast.parse (a file nested past the parser limit raises RecursionError),
    and the dependency scan crashed the build stage instead of skipping
    that one unparseable file."""
    deep = "x = " + "(" * 400 + "1" + ")" * 400 + "\n"
    assert Pipeline._third_party_imports("a.py", "import requests\nx = 1\x00\n", set()) == set()
    assert Pipeline._third_party_imports("a.py", deep, set()) == set()
    # and a good file after the bad one still counts
    assert Pipeline._third_party_imports("a.py", "import requests\n", set()) == {"requests"}
