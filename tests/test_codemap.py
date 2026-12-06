"""M41: per-language code map used during development (RepoGraph/aider-style).

Grounding: RepoGraph (ICLR 2025, arXiv:2410.14684) + the aider repo-map
pattern. Pure-python v1: stdlib ast for Python, tolerant regex for
JS/TS/PHP/Dart. Zero-install.
"""
import json
from pathlib import Path

import pytest

from wukala.codemap import build_map, map_file, map_python
from wukala.config import load_config
from wukala.llm import MockLLM
from wukala.pipeline import Pipeline


def make_pipeline(tmp_path, monkeypatch, llm, cfg_data):
    monkeypatch.delenv("WUKALA_MODEL", raising=False)
    monkeypatch.delenv("WUKALA_BASE_URL", raising=False)
    monkeypatch.chdir(tmp_path)
    cfg_file = tmp_path / "c.json"
    cfg_file.write_text(json.dumps(cfg_data))
    return Pipeline(load_config(cfg_file), llm, runs_root=tmp_path / "runs")


PY_SRC = '''import os
from typing import List

class Habits(Tracker):
    def add(self):
        pass
    def streak(self):
        pass

def main(argv):
    pass
'''


def test_python_map_uses_real_ast():
    lines = map_python(PY_SRC)
    joined = "\n".join(lines)
    assert "imports os" in joined
    assert "imports typing: List" in joined
    assert "class Habits(Tracker)" in joined
    assert "def add()" in joined and "def streak()" in joined
    assert "def main(argv)" in joined


def test_regex_maps_for_other_languages():
    js = "\n".join(map_file(Path("app.ts"),
        "import { useState } from 'react'\n"
        "export class Store extends Base {}\n"
        "export function load(id: number) {}\n"
        "const save = async (data) => {}\n"))
    assert "imports react" in js or "useState" in js
    assert "class Store" in js
    assert "def load" in js and "def save" in js
    php = "\n".join(map_file(Path("UserController.php"),
        "<?php\nuse App\\Models\\User;\n"
        "class UserController extends Controller {\n"
        "  public function index() {}\n}\n"))
    assert "imports App\\Models\\User" in php
    assert "class UserController" in php and "def index" in php
    dart = "\n".join(map_file(Path("main.dart"),
        "import 'package:flutter/material.dart';\n"
        "class MyApp extends StatelessWidget {\n"
        "  Widget build(BuildContext context) {\n  }\n}\n"))
    assert "imports package:flutter/material.dart" in dart
    assert "widget MyApp (StatelessWidget)" in dart


def test_build_map_compact_and_bounded(tmp_path):
    (tmp_path / "a.py").write_text(PY_SRC, encoding="utf-8")
    (tmp_path / "b.py").write_text("def b():\n    pass\n", encoding="utf-8")
    text = build_map(tmp_path)
    assert text.startswith("CODE MAP")
    assert "a.py:" in text and "b.py:" in text
    assert len(text) < 5000
    assert build_map(tmp_path / "nope") == ""


def test_map_injected_into_review_and_qa(tmp_path, monkeypatch):
    llm = MockLLM()  # defaults pass M40 validation
    pipe = make_pipeline(tmp_path, monkeypatch, llm, {})
    state = pipe.start("تطبيق عادات")
    assert state.status == "done"
    review_call = next(
        c for c in llm.calls
        if "Role key: reviewer." in c["messages"][0]["content"]
    )
    review_user = "\n".join(
        m["content"] for m in review_call["messages"] if m["role"] == "user"
    )
    assert "CODE MAP of the current codebase" in review_user
    assert "main.py:" in review_user and "def main()" in review_user
    qa_call = next(
        c for c in llm.calls if "Role key: qa." in c["messages"][0]["content"]
    )
    qa_user = "\n".join(
        m["content"] for m in qa_call["messages"] if m["role"] == "user"
    )
    assert "CODE MAP" in qa_user
    assert (state.dir / "05b-code-map.md").exists()
    log = (state.dir / "00-activity.log").read_text(encoding="utf-8")
    assert "خريطة الكود" in log


def test_map_disabled_by_config(tmp_path, monkeypatch):
    llm = MockLLM()
    pipe = make_pipeline(
        tmp_path, monkeypatch, llm, {"pipeline": {"code_map": False}}
    )
    state = pipe.start("تطبيق عادات")
    assert state.status == "done"
    for c in llm.calls:
        all_text = "\n".join(m["content"] for m in c["messages"])
        assert "CODE MAP of the current codebase" not in all_text
    assert not (state.dir / "05b-code-map.md").exists()


def test_map_survives_a_null_byte_and_keeps_the_other_files(tmp_path):
    # M157: ast.parse raises ValueError (not SyntaxError) on a null byte, and
    # that escaped build_map() into the stage that only wanted a navigation
    # aid, killing the run
    from wukala.codemap import build_map, map_python

    assert map_python("x = 1\x00\n") == ["  (unparseable python)"]
    (tmp_path / "ok.py").write_text("def a():\n    return 1\n", encoding="utf-8")
    (tmp_path / "bad.py").write_bytes(b"x = 1\x00\n")
    text = build_map(tmp_path)
    assert "ok.py" in text and "def a()" in text
    assert "bad.py" in text and "(unparseable python)" in text

