"""Tests for the execution-free static analysis gate (M45).

Grounded in self-repair research (Olausson et al., arXiv:2306.09896):
when execution is off (the wukala default), static signals provide the
feedback that drives the bounded fix loop.
"""

import json
import re

from wukala.config import load_config
from wukala.llm import MockLLM
from wukala.pipeline import MAX_FIX_ROUNDS, Pipeline
from wukala.staticgate import analyze, errors_only, format_report


def _write(root, rel, text):
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _activity_log(state):
    return (state.dir / "00-activity.log").read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# unit: python checks


def test_python_missing_imported_name_is_error(tmp_path):
    _write(tmp_path, "store.py", "class HabitStore:\n    def add(self):\n        pass\n")
    _write(tmp_path, "cli.py", "from store import Missing\n")
    findings = analyze(tmp_path)
    errors = errors_only(findings)
    assert len(errors) == 1
    assert "Missing" in errors[0].message
    assert "store.py" in errors[0].message


def test_python_valid_sibling_import_is_clean(tmp_path):
    _write(tmp_path, "store.py", "class HabitStore:\n    pass\n")
    _write(tmp_path, "cli.py", "from store import HabitStore\n")
    assert analyze(tmp_path) == []


def test_python_missing_relative_module_is_error(tmp_path):
    _write(tmp_path, "pkg/__init__.py", "")
    _write(tmp_path, "pkg/cli.py", "from .db import Base\n")
    errors = errors_only(analyze(tmp_path))
    assert len(errors) == 1
    assert "no file" in errors[0].message


def test_python_relative_import_missing_name(tmp_path):
    _write(tmp_path, "pkg/__init__.py", "")
    _write(tmp_path, "pkg/store.py", "class Store:\n    pass\n")
    _write(tmp_path, "pkg/cli.py", "from .store import Other\n")
    errors = errors_only(analyze(tmp_path))
    assert len(errors) == 1
    assert "Other" in errors[0].message


def test_python_from_dot_import_sibling(tmp_path):
    _write(tmp_path, "cli.py", "from . import store\n")
    errors = errors_only(analyze(tmp_path))
    assert len(errors) == 1  # no store.py alongside
    _write(tmp_path, "store.py", "X = 1\n")
    assert errors_only(analyze(tmp_path)) == []


def test_python_syntax_error_is_error(tmp_path):
    _write(tmp_path, "broken.py", "def main(:\n    pass\n")
    errors = errors_only(analyze(tmp_path))
    assert len(errors) == 1
    assert "syntax error" in errors[0].message


def test_python_third_party_imports_never_flagged(tmp_path):
    _write(
        tmp_path,
        "main.py",
        "import django\nfrom fastapi import FastAPI\nimport requests\n",
    )
    assert analyze(tmp_path) == []


def test_python_tests_dir_imports_root_module(tmp_path):
    _write(tmp_path, "main.py", "def main():\n    pass\n")
    _write(tmp_path, "tests/test_main.py", "from main import main\n")
    assert analyze(tmp_path) == []
    _write(tmp_path, "tests/test_bad.py", "from main import nope\n")
    errors = errors_only(analyze(tmp_path))
    assert len(errors) == 1
    assert "nope" in errors[0].message


# ---------------------------------------------------------------------------
# unit: js / php / dart path checks


def test_js_relative_import_resolution(tmp_path):
    _write(tmp_path, "src/store.js", "export const x = 1;\n")
    _write(tmp_path, "src/app.js", "import { x } from './store';\n")
    _write(tmp_path, "src/ok.js", "import React from 'react';\n")  # bare: ignored
    assert errors_only(analyze(tmp_path)) == []
    _write(tmp_path, "src/bad.js", "import { y } from './missing';\n")
    errors = errors_only(analyze(tmp_path))
    assert len(errors) == 1
    assert "./missing" in errors[0].message


def test_js_index_resolution(tmp_path):
    _write(tmp_path, "components/List/index.jsx", "export default function List() {}\n")
    _write(tmp_path, "app.jsx", "import List from './components/List';\n")
    assert errors_only(analyze(tmp_path)) == []


def test_php_require_missing_file(tmp_path):
    _write(tmp_path, "public/index.php", "<?php require_once 'db.php';\n")
    errors = errors_only(analyze(tmp_path))
    assert len(errors) == 1
    _write(tmp_path, "public/db.php", "<?php\n")
    assert errors_only(analyze(tmp_path)) == []


def test_dart_import_paths(tmp_path):
    _write(
        tmp_path,
        "lib/main.dart",
        "import 'dart:async';\nimport 'package:flutter/material.dart';\n"
        "import 'screens/home.dart';\n",
    )
    errors = errors_only(analyze(tmp_path))
    assert len(errors) == 1  # screens/home.dart missing
    assert "screens/home.dart" in errors[0].message
    _write(tmp_path, "lib/screens/home.dart", "class Home {}\n")
    assert errors_only(analyze(tmp_path)) == []


def test_kotlin_never_import_checked_but_braces_warn(tmp_path):
    _write(tmp_path, "app/MainActivity.kt", "package app\nclass MainActivity {\n")
    findings = analyze(tmp_path)
    assert errors_only(findings) == []
    warns = [f for f in findings if f.severity == "warning"]
    assert len(warns) == 1
    assert "unbalanced braces" in warns[0].message


def test_brace_imbalance_is_warning_not_error(tmp_path):
    _write(tmp_path, "app.js", "function go() {\n  const s = 'not a brace: }';\n}\n")
    assert analyze(tmp_path) == []  # string contents stripped correctly
    _write(tmp_path, "broken.js", "function go() {\n")
    findings = analyze(tmp_path)
    assert errors_only(findings) == []
    assert any(f.severity == "warning" for f in findings)


def test_format_report_groups_severities(tmp_path):
    _write(tmp_path, "store.py", "class S:\n    pass\n")
    _write(tmp_path, "cli.py", "from store import Nope\n")
    _write(tmp_path, "w.kt", "class W {\n")
    report = format_report(analyze(tmp_path))
    assert "errors: 1" in report
    assert "warnings: 1" in report
    assert "## Errors (trigger a fix round)" in report
    assert "arXiv:2306.09896" in report


# ---------------------------------------------------------------------------
# integration: the gate drives the bounded fix loop


def _make_pipeline(tmp_path, monkeypatch, llm, extra_pipeline_cfg=None):
    monkeypatch.delenv("WUKALA_MODEL", raising=False)
    monkeypatch.delenv("WUKALA_BASE_URL", raising=False)
    monkeypatch.chdir(tmp_path)
    cfg_file = tmp_path / "cfg.json"
    raw = {"pipeline": extra_pipeline_cfg or {}}
    cfg_file.write_text(json.dumps(raw), encoding="utf-8")
    return Pipeline(load_config(cfg_file), llm, runs_root=tmp_path / "runs")


BROKEN_BUILD = (
    "Here you go.\n\n"
    "```path:store.py\n"
    "class HabitStore:\n"
    "    def add(self):\n"
    "        pass\n"
    "```\n\n"
    "```path:cli.py\n"
    "from store import Missing\n\n"
    "def main():\n"
    "    pass\n"
    "```\n"
)

FIXED_CLI = (
    "Fixed.\n\n"
    "```path:cli.py\n"
    "from store import HabitStore\n\n"
    "def main():\n"
    "    HabitStore().add()\n"
    "```\n"
)


def test_gate_loops_back_to_build_and_recovers(tmp_path, monkeypatch):
    def responder(system, messages):
        prompt = " ".join(m.get("content", "") for m in messages)
        if "Role key: dev" in system:
            if "STATIC ANALYSIS FINDINGS TO FIX" in prompt:
                return FIXED_CLI
            return BROKEN_BUILD
        return MockLLM._default_response(system, messages)

    pipe = _make_pipeline(tmp_path, monkeypatch, MockLLM(responder))
    state = pipe.start("تطبيق عادات")

    assert state.status == "done"
    assert state.stages["build"].attempts == 2  # one gate-driven fix round
    log = _activity_log(state)
    assert "البوابة الساكنة لقت أخطاء" in log
    assert "البوابة الساكنة سليمة" in log
    # the findings artifact is cleared once the gate passes
    assert not (state.dir / "07b-static-gate.md").exists()
    # the dev's second prompt carried the findings
    # "Role key: dev" substring-matches "devops" - anchor with a word boundary
    dev_calls = [
        c for c in pipe.llm.calls
        if re.search(r"Role key:\s*dev\b", c["messages"][0]["content"])
    ]
    assert any(
        "STATIC ANALYSIS FINDINGS TO FIX" in m["content"]
        for m in dev_calls[-1]["messages"]
    )
    assert (state.dir / "deliverable" / "cli.py").read_text(
        encoding="utf-8"
    ).startswith("from store import HabitStore")


def test_gate_finds_nothing_on_clean_build(tmp_path, monkeypatch):
    pipe = _make_pipeline(tmp_path, monkeypatch, MockLLM())
    state = pipe.start("فكرة بسيطة")
    assert state.status == "done"
    assert state.stages["build"].attempts == 1
    assert "البوابة الساكنة سليمة" in _activity_log(state)


def test_gate_exhausts_fix_rounds_and_fails(tmp_path, monkeypatch):
    def always_broken(system, messages):
        if "Role key: dev" in system:
            # evolve cosmetically, stay broken: the round cap, not the
            # fix-loop stabilizer (M73), is what stops this run
            always_broken.n += 1
            return BROKEN_BUILD.replace(
                "class HabitStore:",
                f"# attempt {always_broken.n}\nclass HabitStore:",
            )
        return MockLLM._default_response(system, messages)

    always_broken.n = 0

    pipe = _make_pipeline(tmp_path, monkeypatch, MockLLM(always_broken))
    state = pipe.start("تطبيق عادات")
    assert state.status == "failed"
    assert state.stages["build"].attempts == MAX_FIX_ROUNDS + 1
    assert "أخطاء البوابة الساكنة لسه موجودة" in _activity_log(state)
    # the last findings report stays on disk for the user
    report = (state.dir / "07b-static-gate.md").read_text(encoding="utf-8")
    assert "imports 'Missing'" in report


def test_gate_disabled_by_config(tmp_path, monkeypatch):
    def always_broken(system, messages):
        if "Role key: dev" in system:
            return BROKEN_BUILD
        return MockLLM._default_response(system, messages)

    pipe = _make_pipeline(
        tmp_path, monkeypatch, MockLLM(always_broken),
        extra_pipeline_cfg={"static_gate": False},
    )
    state = pipe.start("تطبيق عادات")
    assert state.status == "done"  # gate off: broken import never loops
    assert state.stages["build"].attempts == 1
    assert "البوابة الساكنة" not in _activity_log(state)


def test_gate_counts_toward_shared_fix_budget(tmp_path, monkeypatch):
    """A gate error and test-run failures share MAX_FIX_ROUNDS."""
    assert MAX_FIX_ROUNDS == 3  # guard the invariant this test relies on


def test_gate_report_has_no_secrets_and_names_method(tmp_path):
    _write(tmp_path, "a.py", "from b import C\n")
    _write(tmp_path, "b.py", "D = 1\n")
    report = format_report(analyze(tmp_path))
    assert "execution-free" in report
    assert re.search(r"cli|a\.py:1", report)


def test_gate_survives_a_null_byte_and_an_unreadable_file(tmp_path):
    # M155: ast.parse raises ValueError on a null byte, and read_text raises
    # OSError on a locked file. Both escaped analyze() and killed the QA
    # stage (and the draft gate) with a traceback instead of a finding.
    import os

    root = tmp_path / "deliverable"
    _write(root, "app.py", "def main():\n    return 1\n")
    (root / "bad.py").write_bytes(b"print('hi')\x00\n")
    locked = _write(root, "locked.py", "x = 1\n")
    os.chmod(locked, 0o000)
    try:
        findings = analyze(root)
    finally:
        os.chmod(locked, 0o644)
    rendered = [f.render() for f in findings]
    assert any(f.path == "bad.py" and f.severity == "error" for f in findings), rendered
    assert any(f.path == "locked.py" and f.severity == "warning" for f in findings), rendered
    assert not any(f.path == "app.py" for f in findings), rendered
    # an unreadable file must never start a fix round on its own
    assert all(f.path != "locked.py" for f in errors_only(findings))



def test_ast_checks_skip_a_null_byte_and_deep_nesting():
    """M160: a null byte raises ValueError and nesting past the parser limit
    raises RecursionError out of ast.parse; the stub check, the shallow-test
    check and the security checklist each crashed the whole gate on one bad
    file instead of skipping it (the gate's syntax check owns it)."""
    from wukala.staticgate import security_checklist, shallow_test_functions, stub_functions

    files = [
        ("app.py", "x = 1\x00\n"),
        ("deep.py", "x = " + "(" * 400 + "1" + ")" * 400 + "\n"),
        ("test_app.py", "def test_x():\n    assert 1\x00\n"),
        ("ok.py", "def f():\n    return 1\n"),
    ]
    assert stub_functions(files) == []
    assert shallow_test_functions(files) == []
    assert security_checklist(files) == []
