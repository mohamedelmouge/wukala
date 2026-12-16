"""The data-display dashboard rules (Dec 16 reel, Hamza Jilani).

Five things that break a dashboard once real data arrives, and the mechanical
check for each:
  1. a long name cut mid-word
  2. 1,284,950.75 overflowing a card
  3. falling sales wearing the success colour
  4. 12/08 - August or December?
  5. a first day of zeros and NaN%

The rules also live in `wk_teams/rules` (area Dashboard) so the design, build,
review and QA prompts carry them; these tests pin the checks on built pages.
"""
from wk_runs.gates.ui_rules import format_report, ui_findings
from wk_teams.rules import by_area, block_for

HEAD = '<!doctype html><html lang="ar" dir="rtl"><head><style>%s</style></head><body>%s</body></html>'


def _page(css: str = "", body: str = "") -> str:
    return HEAD % (css, body)


def _ids(page: str) -> set:
    return {f["rule"] for f in ui_findings([("web/index.html", page)])}


def test_a_numeric_slash_date_is_flagged():
    ids = _ids(_page(body='<p class="period">12/08</p><div class="metric">142</div>'))
    assert "ui.date_month_name" in ids


def test_a_date_with_its_month_name_is_fine():
    for body in ("<p>8 ديسمبر 2026</p>", "<p>2026-12-08</p>", "<p>08 Dec 2026</p>"):
        assert "ui.date_month_name" not in _ids(_page(body=body))


def test_nan_and_infinity_are_flagged():
    for bad in ("NaN%", "Infinity", "-Infinity", "undefined%"):
        ids = _ids(_page(body=f'<div class="metric">{bad}</div>'))
        assert "ui.empty_state_first_run" in ids, bad


def test_isnan_in_code_is_not_a_finding():
    page = _page(css="", body='<div class="metric">0</div>')
    page = page.replace("</body>", "<script>if (isNaN(x)) {}</script></body>")
    assert "ui.empty_state_first_run" not in _ids(page)


def test_a_big_decimal_in_a_card_is_flagged():
    ids = _ids(_page(body='<div class="metric">1,284,950.75</div>'))
    assert "ui.kpi_abbreviate" in ids


def test_an_abbreviated_card_is_fine():
    ids = _ids(_page(body='<div class="metric">1.28 مليون</div>'))
    assert "ui.kpi_abbreviate" not in ids


def test_a_fall_in_the_success_colour_is_flagged():
    ids = _ids(
        _page(body='<div class="metric">المبيعات <span class="success">▼ 12%</span></div>')
    )
    assert "ui.delta_colour" in ids


def test_a_fall_in_a_neutral_colour_is_fine():
    ids = _ids(_page(body='<div class="metric">المبيعات <span class="muted">▼ 12%</span></div>'))
    assert "ui.delta_colour" not in ids


def test_a_clipped_name_is_flagged():
    ids = _ids(
        _page(
            css=".customer-name { text-overflow: ellipsis; overflow: hidden; }",
            body='<td class="customer-name">عبدالرحمن بن عبدالعزيز</td>',
        )
    )
    assert "ui.names_not_clipped" in ids


def test_a_clipped_name_with_a_title_is_fine():
    ids = _ids(
        _page(
            css=".customer-name { text-overflow: ellipsis; overflow: hidden; }",
            body='<td class="customer-name" title="عبدالرحمن بن عبدالعزيز">عبدالرحمن…</td>',
        )
    )
    assert "ui.names_not_clipped" not in ids


def test_the_five_rules_reach_the_prompt():
    ids = {r.id for r in by_area("Dashboard")}
    for rule_id in (
        "ui.date_month_name",
        "ui.empty_state_first_run",
        "ui.kpi_abbreviate",
        "ui.delta_colour",
        "ui.names_not_clipped",
    ):
        assert rule_id in ids
        assert rule_id in block_for("django", "لوحة معلومات فيها مؤشرات", "build")


def test_the_report_names_the_rule_and_the_line():
    findings = ui_findings([("web/index.html", _page(body='<p>12/08</p>'))])
    report = format_report(findings)
    assert "[ui.date_month_name]" in report
    assert "web/index.html:" in report
