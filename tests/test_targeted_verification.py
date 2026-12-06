"""M63: targeted verification questions on the build (Chain of Targeted
Verification Questions, Nguyen et al., arXiv:2405.13932).

A stdlib AST walk finds bug-prone nodes in the generated Python and the
dev answers one localized yes/no question per node; a NO repairs only the
affected files. No execution, no extra dependencies, zero calls when the
code is clean.
"""
import json
import re

from wukala.config import load_config
from wukala.llm import MockLLM
from wukala.pipeline import Pipeline
from wukala.verifq import parse_answers, render_questions, targeted_questions

BUGGY = (
    "Here is the implementation.\n\n"
    "```path:app.py\n"
    "def add(item, items=[]):\n"
    "    items.append(item)\n"
    "    return items\n"
    "\n"
    "def main():\n"
    "    print(add(1))\n"
    "```\n"
)

FIXED = (
    "```path:app.py\n"
    "def add(item, items=None):\n"
    "    if items is None:\n"
    "        items = []\n"
    "    items.append(item)\n"
    "    return items\n"
    "\n"
    "def main():\n"
    "    print(add(1))\n"
    "```\n"
)


def make_pipeline(tmp_path, monkeypatch, llm, cfg_data=None):
    monkeypatch.delenv("WUKALA_MODEL", raising=False)
    monkeypatch.delenv("WUKALA_BASE_URL", raising=False)
    monkeypatch.chdir(tmp_path)
    cfg_file = tmp_path / "c.json"
    cfg_file.write_text(json.dumps(cfg_data or {}))
    return Pipeline(load_config(cfg_file), llm, runs_root=tmp_path / "runs")


def _buggy_responder(system, messages):
    user_text = "\n".join(m["content"] for m in messages if m["role"] == "user")
    if re.search(r"Role key:\s*reviewer\b", system):
        return "Looks fine.\n\nVerdict: APPROVED"
    if re.search(r"Role key:\s*dev\b", system):
        if "TARGETED VERIFICATION" in user_text:
            return "Q1: NO - the default list is mutated by append."
        if "Rewrite the COMPLETE corrected version" in user_text:
            return FIXED
        return BUGGY
    return MockLLM._default_response(system, messages)


def test_unit_questions_hit_the_four_patterns():
    code = (
        "```path:a.py\n"
        "def f(x=[]):\n"
        "    try:\n"
        "        h = open('f')\n"
        "    except:\n"
        "        pass\n"
        "    if x == None:\n"
        "        return h\n"
        "```\n"
    )
    qs = targeted_questions(code)
    assert len(qs) == 4
    assert all(q.path == "a.py" for q in qs)


def test_unit_clean_code_and_non_python_are_quiet():
    assert targeted_questions("```path:a.py\ndef f():\n    return 1\n```\n") == []
    assert targeted_questions("```path:a.js\nlet x = 1\n```\n") == []
    assert targeted_questions("```path:a.py\ndef broken(:\n```\n") == []


def test_unit_cap_and_answer_parsing():
    code = "```path:a.py\n" + "\n".join(
        f"def f{i}(x=[]):\n    return x" for i in range(9)
    ) + "\n```\n"
    qs = targeted_questions(code)
    assert len(qs) == 5  # capped
    assert parse_answers("Q1: YES\nQ3: NO bug\nQ9: NO out of range", len(qs)) == [(2, True)]
    assert parse_answers("no answers here", 5) == []


def test_no_questions_no_calls_with_default_build(tmp_path, monkeypatch):
    # the default build is pattern-clean: zero extra dev calls, no artifact
    llm = MockLLM()
    pipe = make_pipeline(tmp_path, monkeypatch, llm)
    state = pipe.start("تطبيق عادات بسيط")
    assert state.status == "done"
    assert not list((tmp_path / "runs").rglob("05g-targeted-verification.md"))
    assert not any(
        "TARGETED VERIFICATION" in m["content"]
        for c in llm.calls
        for m in c["messages"]
    )


def test_bug_confirmed_repairs_only_the_affected_file(tmp_path, monkeypatch):
    llm = MockLLM(_buggy_responder)
    pipe = make_pipeline(tmp_path, monkeypatch, llm)
    state = pipe.start("أداة تتبع مصاريف")
    assert state.status == "done"
    docs = list((tmp_path / "runs").rglob("05g-targeted-verification.md"))
    assert docs, "verification artifact missing"
    text = docs[0].read_text(encoding="utf-8")
    assert "Q1:" in text and "mutable default" in text
    assert "app.py" in text.split("## Repaired files")[1]
    # the repaired code (no mutable default) is what the run delivered
    apps = list((tmp_path / "runs").rglob("deliverable/app.py"))
    assert apps, "deliverable app.py missing"
    delivered = apps[0].read_text(encoding="utf-8")
    assert "items=None" in delivered
    assert "def add(item, items=[])" not in delivered


def test_flag_off_skips_verification(tmp_path, monkeypatch):
    llm = MockLLM(_buggy_responder)
    pipe = make_pipeline(
        tmp_path, monkeypatch, llm,
        cfg_data={"pipeline": {"targeted_verification": False}},
    )
    state = pipe.start("أداة تتبع مصاريف")
    assert state.status == "done"
    assert not list((tmp_path / "runs").rglob("05g-targeted-verification.md"))
    assert not any(
        "TARGETED VERIFICATION" in m["content"]
        for c in llm.calls
        for m in c["messages"]
    )


def test_unparseable_files_are_skipped_not_a_crash():
    """M160: a null byte (ValueError) or nesting past the parser limit
    (RecursionError) out of ast.parse crashed the targeted-verification
    scan instead of skipping that one file."""
    deep = "x = " + "(" * 400 + "1" + ")" * 400 + "\n"
    code = (
        "```path:a.py\n"
        "y = 1\x00\n"
        "```\n"
        "```path:b.py\n" + deep + "```\n"
        "```path:c.py\n"
        "def f(x=[]):\n"
        "    return x\n"
        "```\n"
    )
    qs = targeted_questions(code)
    assert [q.path for q in qs] == ["c.py"]
