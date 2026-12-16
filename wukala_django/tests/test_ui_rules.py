"""The dashboard rules: they reach the prompt, and the built page is checked.

He sent a reel of UI advice at 12:52pm on Dec 11 and said «لا حطه ف وكاله».
The rules live in `wk_teams/rules` (area Dashboard) so the design, build,
review and QA prompts carry them, and `wk_runs/gates/ui_rules.py` checks the
page a build actually produced - the point was that a run applies them, not
that a document says them.

The proof runs the real pipeline with a scripted mock model: a page that
follows the rules comes out clean, and the same pipeline on a page that breaks
them gets findings naming the rule ids.
"""
import json
import re

import pytest

from wk_core.config import load_config
from wk_core.llm import MockLLM
from wk_runs.engine import Pipeline
from wk_runs.gates.ui_rules import format_report, ui_findings
from wk_teams.rules import by_area, block_for

GOOD_PAGE = """<!doctype html>
<html lang="ar" dir="rtl">
<head>
  <meta charset="utf-8">
  <title>لوحة المؤشرات</title>
  <style>
    :root { --ink: #111; --line: #e5e5e5; }
    body { font-family: system-ui; color: var(--ink); background: #fff; }
    .panel { border: 1px solid var(--line); border-radius: 6px; padding: 16px; }
    .metrics { display: flex; gap: 16px; }
    .metric { font-variant-numeric: tabular-nums; }
    .metric.primary { font-size: 32px; font-weight: 700; }
    .metric.secondary { font-size: 15px; color: #666; }
    .menu { box-shadow: 0 2px 8px rgba(0,0,0,.12); }
  </style>
</head>
<body>
  <section class="panel">
    <p class="period" data-period="last 7 days">آخر 7 أيام</p>
    <div class="metrics">
      <div class="metric primary" data-metric data-primary>١٤٢ زيارة</div>
      <div class="metric secondary" data-metric>٨٦ طلب</div>
      <div class="metric secondary" data-metric>٣.٢ دقيقة</div>
    </div>
  </section>
</body>
</html>
"""

BAD_PAGE = """<!doctype html>
<html lang="ar" dir="rtl">
<head>
  <style>
    body { background: linear-gradient(180deg, #6366f1, #a855f7); }
    .card { box-shadow: 0 8px 24px rgba(0,0,0,.3); }
    .card2 { box-shadow: 0 8px 24px rgba(0,0,0,.3); }
    .card3 { box-shadow: 0 8px 24px rgba(0,0,0,.3); }
    .icon-tile { width: 40px; height: 40px; background: #f00; }
  </style>
</head>
<body>
  <div class="icon-grid">
    <div class="icon-tile">★</div><div class="icon-tile">★</div>
  </div>
  <div class="metric">142</div>
  <div class="metric">86</div>
</body>
</html>
"""


def _responder(page: str):
    def responder(system, messages):
        user = "\n".join(m["content"] for m in messages if m["role"] == "user")
        if "YOUR ASSIGNED FILES" in user:
            return f"```path:web/index.html\n{page}\n```"
        if "FILE PLAN REQUEST" in user:
            return json.dumps(
                [{"path": "web/index.html", "description": "the dashboard page"}]
            )
        # dev_count is 1, so the build is one call with the backlog instruction
        if "sprint backlog" in (system + user):
            return f"```path:web/index.html\n{page}\n```"
        return MockLLM._default_response(system, messages)

    return responder


def _run(tmp_path, monkeypatch, page):
    monkeypatch.delenv("WUKALA_MODEL", raising=False)
    monkeypatch.delenv("WUKALA_BASE_URL", raising=False)
    monkeypatch.chdir(tmp_path)
    cfg_file = tmp_path / "c.json"
    cfg_file.write_text(json.dumps({"pipeline": {"dev_count": 1, "self_refine": False}}))
    llm = MockLLM(_responder(page))
    run = Pipeline(load_config(cfg_file), llm, runs_root=tmp_path / "runs").start(
        "لوحة معلومات لمتابعة العادات مع مؤشرات"
    )
    return run, llm


# -- the rules reach the prompts ------------------------------------------


def test_the_dashboard_rules_are_a_real_area():
    rules = by_area("Dashboard")
    assert {r.id for r in rules} == {
        "ui.no_gradient_decor",
        "ui.one_primary",
        "ui.quiet_surfaces",
        "ui.no_icon_tiles",
        "ui.period_label",
        "ui.tabular_numerals",
        # the data-display rules from the dashboard reel (Dec 16)
        "ui.date_month_name",
        "ui.empty_state_first_run",
        "ui.kpi_abbreviate",
        "ui.delta_colour",
        "ui.names_not_clipped",
    }
    for rule in rules:
        assert rule.text and rule.why and rule.verify


def test_the_rules_reach_the_build_prompt():
    block = block_for("react", "dashboard to track habits with metrics", "build")
    for rule_id in (
        "ui.no_gradient_decor",
        "ui.one_primary",
        "ui.quiet_surfaces",
        "ui.period_label",
        "ui.tabular_numerals",
    ):
        assert rule_id in block


def test_an_arabic_dashboard_idea_loads_them_too():
    block = block_for("django", "لوحة معلومات فيها مؤشرات", "design")
    assert "ui.one_primary" in block


# -- the checks themselves -------------------------------------------------


def test_a_clean_page_has_no_findings():
    assert ui_findings([("web/index.html", GOOD_PAGE)]) == []


def test_a_page_that_breaks_the_rules_names_every_rule():
    findings = ui_findings([("web/index.html", BAD_PAGE)])
    ids = {f["rule"] for f in findings}
    assert ids == {
        "ui.no_gradient_decor",
        "ui.quiet_surfaces",
        "ui.no_icon_tiles",
        "ui.period_label",
        "ui.tabular_numerals",
        "ui.one_primary",
    }
    report = format_report(findings)
    assert "ui.one_primary" in report


def test_non_frontend_files_are_ignored():
    assert ui_findings([("app/main.py", "box-shadow: 0 0 1px")]) == []


# -- through the real pipeline --------------------------------------------


def test_a_generated_page_that_follows_the_rules_ships_clean(tmp_path, monkeypatch):
    run, llm = _run(tmp_path, monkeypatch, GOOD_PAGE)
    assert run.status == "done"
    page = (run.dir / "deliverable" / "web" / "index.html").read_text(encoding="utf-8")
    # the four things he asked for are in the artifact a user would open
    assert "tabular-nums" in page
    assert "data-period" in page
    assert page.count("data-primary") == 1
    assert "linear-gradient" not in page
    assert page.count("box-shadow") <= 2
    # the build prompt carried the rules
    build_prompts = [
        "\n".join(m["content"] for m in c["messages"] if m["role"] == "user")
        for c in llm.calls
    ]
    assert any("ui.one_primary" in p for p in build_prompts)
    # and the gate's own report says the page is clean
    report = (run.dir / "07c-ui-rules.md").read_text(encoding="utf-8")
    assert "مفيش مخالفة" in report


def test_a_generated_page_that_breaks_them_is_flagged(tmp_path, monkeypatch):
    run, _ = _run(tmp_path, monkeypatch, BAD_PAGE)
    assert run.status == "done"  # the page still ships; the gate reports it
    report = (run.dir / "07c-ui-rules.md").read_text(encoding="utf-8")
    for rule_id in (
        "ui.no_gradient_decor",
        "ui.quiet_surfaces",
        "ui.period_label",
        "ui.tabular_numerals",
        "ui.one_primary",
    ):
        assert rule_id in report
    assert "[ui." in report
    log = (run.dir / "00-activity.log").read_text(encoding="utf-8")
    assert "قواعد التصميم" in log


def test_the_reviewer_is_told_which_rules_the_page_broke(tmp_path, monkeypatch):
    """A run does not only carry the rules as text: when the built page breaks
    them, the reviewer's own prompt names the rule ids before it judges, so a
    rejection is aimed instead of vague."""
    monkeypatch.delenv("WUKALA_MODEL", raising=False)
    monkeypatch.delenv("WUKALA_BASE_URL", raising=False)
    monkeypatch.chdir(tmp_path)
    cfg_file = tmp_path / "c.json"
    cfg_file.write_text(json.dumps({"pipeline": {"dev_count": 1, "self_refine": False}}))
    llm = MockLLM(_responder(BAD_PAGE))
    run = Pipeline(load_config(cfg_file), llm, runs_root=tmp_path / "runs").start(
        "لوحة معلومات لمتابعة العادات مع مؤشرات"
    )
    assert run.status == "done"
    review_prompts = [
        "\n".join(m["content"] for m in c["messages"] if m["role"] == "user")
        for c in llm.calls
        if any(
            "Role key: reviewer" in m["content"]
            for m in c["messages"]
            if m["role"] == "system"
        )
    ]
    assert review_prompts, "the reviewer was never called"
    assert any("ui.no_gradient_decor" in p for p in review_prompts)
    assert any("UI RULES (dashboard)" in p for p in review_prompts)
