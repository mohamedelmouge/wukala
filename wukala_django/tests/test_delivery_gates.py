"""The research and delivery gates, ported from the original pipeline:
business canvas (01a), investor view (01c), MoSCoW tags, unsourced-number
tagging, product fit (05p), docstring audit (08b) and the a11y audit (08c).
Same assertions as the originals; only the engine's shape changed.
"""
import json

from wk_core.config import load_config
from wk_core.llm import MockLLM
from wk_runs.engine import Pipeline
from wk_runs.gates import business_canvas, docstring_audit, report_gaps
from wk_runs.gates.a11y_audit import A11Y_FILE


def make_pipeline(tmp_path, llm=None, cfg_data=None, name="runs"):
    cfg_file = tmp_path / "c.json"
    cfg_file.write_text(json.dumps(cfg_data or {}))
    return Pipeline(load_config(cfg_file), llm or MockLLM(), runs_root=tmp_path / name)


def _log(run):
    return (run.dir / "00-activity.log").read_text(encoding="utf-8")


def test_business_canvas_written_and_feeds_later_stages(tmp_path, db):
    mock = MockLLM()
    run = make_pipeline(tmp_path, llm=mock).start("فكرة لتطبيق توصيل أكل")
    assert run.status == "done"
    canvas = run.dir / "01a-business-canvas.md"
    assert canvas.exists() and canvas.read_text(encoding="utf-8").strip()
    po_calls = [c for c in mock.calls if "Role key: po" in c["messages"][0]["content"]]
    assert any(
        "BUSINESS MODEL CANVAS" in "\n".join(m["content"] for m in c["messages"] if m["role"] == "user")
        for c in po_calls
    )


def test_business_canvas_can_be_turned_off(tmp_path, db):
    run = make_pipeline(tmp_path, cfg_data={"pipeline": {"business_canvas": False}}).start("فكرة")
    assert run.status == "done"
    assert not (run.dir / "01a-business-canvas.md").exists()


def test_canvas_competitors_grounded_in_live_market_results(tmp_path, db):
    mock = MockLLM()
    pipe = make_pipeline(tmp_path, llm=mock)
    run = pipe.start("فكرة لتطبيق توصيل أكل")
    assert run.status == "done"
    calls_before = len(mock.calls)
    market_results = [
        {"title": "Acme Food Delivery", "url": "https://acme.example", "snippet": "Acme delivers food in Cairo"}
    ]
    business_canvas.gate(
        pipe, run, "research", "research note", [], "m", 0.2,
        ctx={"market": (market_results, "duckduckgo")},
    )
    assert len(mock.calls) == calls_before + 1
    user_text = "\n".join(m["content"] for m in mock.calls[-1]["messages"] if m["role"] == "user")
    assert "Acme Food Delivery" in user_text
    assert "المنافسون" in user_text
    assert (run.dir / "01a-business-canvas.md").exists()


def test_product_fit_written_against_canvas(tmp_path, db):
    mock = MockLLM()
    run = make_pipeline(tmp_path, llm=mock).start("فكرة لتطبيق توصيل أكل")
    assert run.status == "done"
    fit = run.dir / "05p-product-fit.md"
    assert fit.exists() and fit.read_text(encoding="utf-8").strip()
    fit_calls = [
        c
        for c in mock.calls
        if "PRODUCT FIT CHECK" in "\n".join(m["content"] for m in c["messages"] if m["role"] == "user")
    ]
    assert len(fit_calls) == 1
    user_text = "\n".join(m["content"] for m in fit_calls[0]["messages"] if m["role"] == "user")
    assert "BUSINESS MODEL CANVAS" in user_text
    assert "MVP" in user_text


def test_product_fit_skipped_without_canvas(tmp_path, db):
    run = make_pipeline(tmp_path, cfg_data={"pipeline": {"business_canvas": False}}).start("فكرة")
    assert run.status == "done"
    assert not (run.dir / "05p-product-fit.md").exists()


def test_product_fit_can_be_turned_off(tmp_path, db):
    run = make_pipeline(tmp_path, cfg_data={"pipeline": {"product_fit": False}}).start("فكرة")
    assert run.status == "done"
    assert not (run.dir / "05p-product-fit.md").exists()


def test_docstring_audit_counts_gaps(tmp_path, db):
    pipe = make_pipeline(tmp_path)
    run = pipe.start("تطبيق مصاريف")
    assert run.status == "done"
    d = run.dir / "deliverable"
    (d / "lib.py").write_text(
        'def full(a, b):\n    """Add a and b."""\n    return a + b\n\n'
        'def partial(x, y):\n    """Uses x."""\n    return x\n\n'
        "def bare():\n    return 1\n\n"
        "def _private():\n    return 2\n",
        encoding="utf-8",
    )
    docstring_audit.gate(pipe, run, "delivery", "", [], "m", 0.2)
    text = (run.dir / "08b-docstring-audit.md").read_text(encoding="utf-8")
    assert "موثّق بالكامل (كل المعاملات مذكورة): 1" in text
    assert "`bare`" in text and "y" in text
    assert "_private" not in text
    assert "فحص التوثيق" in _log(run)


def test_docstring_audit_toggle_off(tmp_path, db):
    run = make_pipeline(tmp_path, cfg_data={"pipeline": {"docstring_audit": False}}).start("فكرة")
    assert run.status == "done"
    assert not (run.dir / "08b-docstring-audit.md").exists()


def test_extract_investor_view_and_verdict():
    canvas = (
        "## شرائح العملاء\n- طلبة\n"
        "## INVESTOR CASE: حجج مع وضد\nFOR: سوق كبير جدا ومفتوح\nAGAINST: منافسة شديدة\nVerdict: pivot\n"
        "## نطاق الـ MVP\n- بحث\n"
        "## RISKIEST ASSUMPTION: الفرضية الأخطر\nالطلبة هيدفعوا. تجربة: ٣٠ حجز مسبق.\n"
    )
    view = business_canvas.extract_investor_view(canvas)
    assert "INVESTOR CASE" in view and "RISKIEST ASSUMPTION" in view
    assert "شرائح العملاء" not in view and "نطاق الـ MVP" not in view
    assert business_canvas.investor_verdict(view) == "PIVOT"
    assert business_canvas.extract_investor_view("## شرائح العملاء\n- طلبة\n") == ""
    assert business_canvas.investor_verdict("") == ""


def test_canvas_prompt_asks_for_investor_sections_and_toggle(tmp_path, db):
    pipe = make_pipeline(tmp_path)
    run = pipe.start("تطبيق مصاريف")
    assert run.status == "done"
    calls = [
        c
        for c in pipe.llm.calls
        if "BUSINESS MODEL CANVAS for this idea" in "\n".join(m["content"] for m in c["messages"])
    ]
    assert calls and "INVESTOR CASE" in calls[0]["messages"][1]["content"]
    assert "رؤية المستثمر" in _log(run)
    llm = MockLLM()
    p2 = make_pipeline(tmp_path, llm=llm, cfg_data={"pipeline": {"investor_view": False}}, name="runs3")
    s2 = p2.start("فكرة")
    assert not (s2.dir / "01c-investor-view.md").exists()
    assert not any("INVESTOR CASE" in "\n".join(m["content"] for m in c["messages"]) for c in llm.calls)


def test_moscow_counts_and_prompt_toggle(tmp_path, db):
    c = business_canvas.moscow_counts(
        "- [MUST] بحث\n- [must] دخول\n- [ SHOULD ] تقارير\n- [COULD] ألوان\n- بدون وسم"
    )
    assert c == {"MUST": 2, "SHOULD": 1, "COULD": 1}
    assert sum(business_canvas.moscow_counts("").values()) == 0
    pipe = make_pipeline(tmp_path)
    run = pipe.start("تطبيق مصاريف")
    assert any(
        "[MUST]" in c["messages"][1]["content"]
        for c in pipe.llm.calls
        if "BUSINESS MODEL CANVAS for this idea" in "\n".join(m["content"] for m in c["messages"])
    )
    assert "ترتيب نطاق الـ MVP" in _log(run)
    llm = MockLLM()
    s2 = make_pipeline(tmp_path, llm=llm, cfg_data={"pipeline": {"moscow": False}}, name="runs4").start("فكرة")
    assert not any(
        "[MUST]" in "\n".join(m["content"] for m in c["messages"])
        and "BUSINESS MODEL CANVAS for this idea" in "\n".join(m["content"] for m in c["messages"])
        for c in llm.calls
    )
    assert "ترتيب نطاق الـ MVP" not in _log(s2)


def test_known_gaps_from_run_files(tmp_path, db):
    pipe = make_pipeline(tmp_path)
    run = pipe.start("تطبيق مصاريف")
    (run.dir / "08-test-results.txt").write_text("SKIPPED: off by default\n", encoding="utf-8")
    (run.dir / "05p-product-fit.md").write_text("ملخص\nFit: PARTIAL\n", encoding="utf-8")
    (run.dir / "08a-readme-check.md").write_text("x\n", encoding="utf-8")
    (run.dir / "07b-static-gate.md").unlink(missing_ok=True)
    joined = "\n".join(report_gaps.known_gaps(run))
    assert "SKIPPED" in joined and "PARTIAL" in joined and "08a-readme-check.md" in joined
    assert "07b" not in joined
    out, _model = report_gaps.gate(pipe, run, "report", "تقرير", [], "m", 0.2)
    assert report_gaps.KNOWN_GAPS_HEADING in out
    assert out.count(report_gaps.KNOWN_GAPS_HEADING) == 1
    again, _m2 = report_gaps.gate(pipe, run, "report", out, [], "m", 0.2)
    assert again == out  # idempotent
    for f in ("08-test-results.txt", "05p-product-fit.md", "08a-readme-check.md"):
        (run.dir / f).unlink()


def test_flag_ungrounded_numbers():
    sources = "تطبيق مصاريف للطلبة. السوق فيه 2000000 طالب حسب البحث. السعر 50 جنيه"
    canvas = (
        "## شرائح العملاء\n"
        "- 2,000,000 طالب جامعي\n"
        "- سوق 5 مليون مستخدم\n"
        "- السعر 50 جنيه شهريا\n"
        "- اشتراك 99 جنيه و 30% خصم\n"
        "- في سنة 2026 هنبدأ\n"
        "- ٣ مراحل بس\n"
    )
    out, n = business_canvas.flag_ungrounded_numbers(canvas, sources)
    lines = out.splitlines()
    tag = business_canvas.UNSOURCED_TAG
    assert tag not in lines[1]
    assert tag in lines[2]
    assert tag not in lines[3]
    assert lines[4].count(tag) == 1
    assert tag not in lines[5]
    assert tag not in lines[6]
    assert n == 2
    out2, n2 = business_canvas.flag_ungrounded_numbers(out, sources)
    assert out2 == out and n2 == 0
    assert business_canvas.flag_ungrounded_numbers("", "x") == ("", 0)


def test_number_grounding_toggle(tmp_path, db):
    s = make_pipeline(tmp_path, cfg_data={"pipeline": {"number_grounding": False}}, name="runs6").start("فكرة")
    canvas = (s.dir / "01a-business-canvas.md").read_text(encoding="utf-8")
    assert business_canvas.UNSOURCED_TAG not in canvas


def test_a11y_lint_findings():
    from wk_runs.a11y import lint_html

    bad = (
        "<html><body><img src='a.png'><input id='n' type='text'>"
        "<input type='hidden' name='x'><p>مرحبا بيك في التطبيق</p></body></html>"
    )
    f = lint_html(bad)
    assert any("alt" in x for x in f)
    assert any("label" in x for x in f)
    assert any("lang" in x for x in f)
    assert any("rtl" in x for x in f)
    good = (
        "<html lang='ar' dir='rtl'><body><img src='a.png' alt='x'>"
        "<label for='n'>الاسم</label><input id='n' type='text'>"
        "<label>بريد <input type='email'></label><input type='submit'>"
        "<p>مرحبا بيك في التطبيق</p></body></html>"
    )
    assert lint_html(good) == []
    assert lint_html("<div>مرحبا بيك في التطبيق</div>") == []


def test_a11y_audit_file_and_known_gap(tmp_path, db):
    pipe = make_pipeline(tmp_path)
    run = pipe.start("تطبيق مصاريف")
    d = run.dir / "deliverable"
    (d / "templates").mkdir(exist_ok=True)
    (d / "templates" / "index.html").write_text(
        "<html><body><img src='a.png'></body></html>", encoding="utf-8"
    )
    from wk_runs.gates import a11y_audit

    a11y_audit.gate(pipe, run, "delivery", "", [], "m", 0.2)
    text = (run.dir / A11Y_FILE).read_text(encoding="utf-8")
    assert "templates/index.html" in text and "alt" in text
    assert any(A11Y_FILE in g for g in report_gaps.known_gaps(run))
    (d / "templates" / "index.html").write_text(
        "<html lang='ar' dir='rtl'><body></body></html>", encoding="utf-8"
    )
    a11y_audit.gate(pipe, run, "delivery", "", [], "m", 0.2)
    assert not (run.dir / A11Y_FILE).exists()
