"""The designer (04e): a UI spec before the build, then one critique of it.

Wukala had no designer: the architect wrote the technical design, the dev
decided the interface silently, and the only UI judgement was the mechanical
gate on the finished page. This adds the missing step - the `designer` role
writes the screens, states, components, type and spacing scale and colour
tokens, a critic reads it before any code, and the developer builds to it.

Nothing here may change the technical design: the spec is its own artifact.
"""
import json
import re

from wk_core.config import load_config
from wk_core.llm import MockLLM
from wk_runs.engine import Pipeline
from wk_runs.gates import ui_spec
from wk_teams.roles import ROLE_BY_KEY

IDEA = "لوحة معلومات لمتابعة العادات مع مؤشرات"

BACKLOG = (
    "Sprint goal: habit dashboard.\n\n"
    "#1: تسجيل عادة جديدة (S)\n"
    "#2: لوحة مؤشرات أسبوعية (M)\n"
)
DESIGN = (
    "TECHNICAL DESIGN\n\n"
    "1. Stack: django.\n"
    "2. File plan: web/index.html (the dashboard page for #2).\n"
    "3. Data & interfaces: functions.\n"
    "4. Simplifications: none.\n"
    "TRACEABILITY\n#1 -> app.py habit\n#2 -> web/index.html dashboard\n"
)
SPEC = (
    "## 1. Screens\n1. Dashboard - route / - the weekly numbers.\n"
    "## 5. Type & spacing scale\nHeading 24px, body 15px, spacing 8/16/24.\n"
    "## 6. Colour tokens\nsurface #ffffff, ink #111111, accent #2f6f4f.\n"
)
CRITIQUE = (
    "1. major - states - the empty first-run state has no text - what does a "
    "new user see before the first habit?\n"
    "2. minor - components - the metric card has no props listed.\n"
)


def _responder(system, messages):
    if "design critic" in system:
        return CRITIQUE
    if re.search(r"Role key:\s*designer\b", system):
        return SPEC
    user = "\n".join(m["content"] for m in messages if m["role"] == "user")
    if re.search(r"Role key:\s*scrum_master\b", system):
        return BACKLOG
    if re.search(r"Role key:\s*architect\b", system):
        return DESIGN
    return MockLLM._default_response(system, messages)


def _run(tmp_path, monkeypatch, responder=_responder, cfg=None, idea=IDEA):
    monkeypatch.delenv("WUKALA_MODEL", raising=False)
    monkeypatch.delenv("WUKALA_BASE_URL", raising=False)
    monkeypatch.chdir(tmp_path)
    cfg_file = tmp_path / "c.json"
    cfg_file.write_text(json.dumps(cfg or {"pipeline": {"dev_count": 1, "self_refine": False}}))
    llm = MockLLM(responder)
    run = Pipeline(load_config(cfg_file), llm, runs_root=tmp_path / "runs").start(idea)
    return run, llm


def _spec(tmp_path):
    found = list((tmp_path / "runs").rglob(ui_spec.UI_SPEC_FILE))
    assert len(found) == 1
    return found[0].read_text(encoding="utf-8")


def _designer_calls(llm):
    return [c for c in llm.calls if re.search(r"Role key:\s*designer\b", c["messages"][0]["content"])]


def _critic_calls(llm):
    return [c for c in llm.calls if "design critic" in c["messages"][0]["content"]]


def test_the_designer_writes_a_spec_and_the_critic_reviews_it(tmp_path, monkeypatch):
    run, llm = _run(tmp_path, monkeypatch)
    assert run.status == "done"
    text = _spec(tmp_path)
    assert "## 1. Screens" in text
    assert "Critique findings: 2." in text
    assert "empty first-run state" in text
    # the design stage can retry its own validation, and each attempt gets a
    # spec for the design it just produced
    assert len(_designer_calls(llm)) >= 1
    assert len(_critic_calls(llm)) == len(_designer_calls(llm))


def test_the_developer_builds_to_the_spec(tmp_path, monkeypatch):
    run, llm = _run(tmp_path, monkeypatch)
    assert run.status == "done"
    build_prompts = [
        "\n".join(m["content"] for m in c["messages"] if m["role"] == "user")
        for c in llm.calls
    ]
    assert any("UI SPEC (04e)" in p for p in build_prompts)
    assert any("surface #ffffff" in p for p in build_prompts)


def test_the_technical_design_is_untouched(tmp_path, monkeypatch):
    run, _ = _run(tmp_path, monkeypatch)
    assert run.status == "done"
    design = list((tmp_path / "runs").rglob("04-design.md"))[0].read_text(encoding="utf-8")
    assert "web/index.html" in design
    assert "surface #ffffff" not in design


def test_a_build_with_no_interface_gets_no_spec(tmp_path, monkeypatch):
    def cli_responder(system, messages):
        if re.search(r"Role key:\s*architect\b", system):
            return (
                "TECHNICAL DESIGN\n\n1. Stack: python.\n"
                "2. File plan: rename.py handles every argument.\n"
                "3. Data & interfaces: functions.\n4. Simplifications: none.\n"
            )
        return _responder(system, messages)

    run, llm = _run(
        tmp_path, monkeypatch, responder=cli_responder, idea="cli tool to rename files"
    )
    assert run.status == "done"
    assert _designer_calls(llm) == []
    assert not list((tmp_path / "runs").rglob(ui_spec.UI_SPEC_FILE))


def test_the_flag_turns_both_calls_off(tmp_path, monkeypatch):
    run, llm = _run(
        tmp_path, monkeypatch, cfg={"pipeline": {"dev_count": 1, "ui_spec": False}}
    )
    assert run.status == "done"
    assert _designer_calls(llm) == [] and _critic_calls(llm) == []
    assert not list((tmp_path / "runs").rglob(ui_spec.UI_SPEC_FILE))


def test_a_clean_critique_says_so(tmp_path, monkeypatch):
    def responder(system, messages):
        if "design critic" in system:
            return "NO FINDINGS"
        return _responder(system, messages)

    run, _ = _run(tmp_path, monkeypatch, responder=responder)
    assert run.status == "done"
    assert "Critique findings: 0." in _spec(tmp_path)


def test_an_unnumbered_critique_is_not_a_clean_one(tmp_path, monkeypatch):
    def responder(system, messages):
        if "design critic" in system:
            return "The states section is thin."
        return _responder(system, messages)

    run, _ = _run(tmp_path, monkeypatch, responder=responder)
    assert run.status == "done"
    text = _spec(tmp_path)
    assert "Critique findings: unnumbered answer" in text
    assert "states section is thin" in text


def test_count_findings_units():
    assert ui_spec.count_findings("NO FINDINGS") == 0
    assert ui_spec.count_findings("1. a\n2. b\n") == 2
    assert ui_spec.count_findings("") == 0
    assert ui_spec.count_findings("prose") is None


def test_the_designer_is_a_real_role():
    role = ROLE_BY_KEY["designer"]
    assert role.title_ar == "المصمم"
    for section in ("Screens", "States", "Components", "Type & spacing", "Colour tokens", "RTL"):
        assert section in role.system_prompt
