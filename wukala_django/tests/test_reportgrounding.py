"""Report grounding (ALCE citation recall, arXiv:2305.14627), ported.

The client report is the run's user-facing surface, and a small local
reporter can invent file names. The gate checks every path-like token in
the report against the deliverable + run artifacts - fully local, no model
call when the report is honest. One bounded reporter repair; never blocks
a run. pipeline.report_grounding: false opts out.
"""
import json
import re

from wk_core.config import load_config
from wk_core.llm import MockLLM
from wk_runs.engine import Pipeline
from wk_runs.gates.report_grounding import phantom_report_paths

PHANTOM_REPORT = (
    "تقرير العميل\n\n"
    "التطبيق جاهز: الملف `api.py` فيه كل المنطق، والملف "
    "utils/helper.js بيدعم الواجهة. التشغيل من `main.py`.\n"
)
FIXED_REPORT = (
    "تقرير العميل\n\n"
    "التطبيق جاهز: كل المنطق في `main.py`. التشغيل من `main.py`.\n"
)


def make_pipeline(tmp_path, llm, cfg_data=None):
    cfg_file = tmp_path / "c.json"
    cfg_file.write_text(json.dumps(cfg_data or {}))
    return Pipeline(load_config(cfg_file), llm, runs_root=tmp_path / "runs")


def _responder(report_text, fixed_text=None):
    def responder(system, messages):
        user_text = "\n".join(m["content"] for m in messages if m["role"] == "user")
        if re.search(r"Role key:\s*reporter\b", system):
            if "REPORT GROUNDING" in user_text:
                return fixed_text or report_text
            return report_text
        return MockLLM._default_response(system, messages)

    return responder


def _repair_calls(llm):
    return [
        c for c in llm.calls if any("REPORT GROUNDING" in m["content"] for m in c["messages"])
    ]


def test_unit_phantom_detection():
    real = {"main.py", "README.md", "tests/test_main.py", "test_main.py"}
    assert phantom_report_paths("`api.py`", real) == ["api.py"]
    assert phantom_report_paths("utils/helper.js", real) == ["utils/helper.js"]
    assert phantom_report_paths("`main.py`", real) == []
    assert phantom_report_paths("test_main.py", real) == []  # basename
    assert phantom_report_paths("https://x.com/docs.html", real) == []
    assert phantom_report_paths("Django==5.2.19", real) == []
    assert phantom_report_paths("نص عربي من غير ملفات", real) == []


def test_phantom_report_gets_one_repair(tmp_path, db):
    llm = MockLLM(_responder(PHANTOM_REPORT, FIXED_REPORT))
    run = make_pipeline(tmp_path, llm).start("تطبيق عادات")
    assert run.status == "done"
    assert len(_repair_calls(llm)) == 1
    doc = (run.dir / "09a-report-grounding.md").read_text(encoding="utf-8")
    assert "no phantom files" in doc
    assert "Report rewritten by the gate: yes" in doc
    report = (run.dir / "09-client-report-ar.md").read_text(encoding="utf-8")
    assert "api.py" not in report
    log = (run.dir / "00-activity.log").read_text(encoding="utf-8")
    assert "فحص التقرير" in log


def test_honest_report_never_fires(tmp_path, db):
    llm = MockLLM(_responder(FIXED_REPORT))
    run = make_pipeline(tmp_path, llm).start("تطبيق عادات")
    assert run.status == "done"
    assert not _repair_calls(llm)
    doc = (run.dir / "09a-report-grounding.md").read_text(encoding="utf-8")
    assert "no phantom files" in doc


def test_repair_never_blocks(tmp_path, db):
    # The reporter keeps the phantom: the run still finishes and the
    # phantom is recorded.
    llm = MockLLM(_responder(PHANTOM_REPORT, PHANTOM_REPORT))
    run = make_pipeline(tmp_path, llm).start("تطبيق عادات")
    assert run.status == "done"
    assert len(_repair_calls(llm)) == 1
    doc = (run.dir / "09a-report-grounding.md").read_text(encoding="utf-8")
    assert "api.py" in doc


def test_report_grounding_disabled(tmp_path, db):
    llm = MockLLM(_responder(PHANTOM_REPORT, FIXED_REPORT))
    run = make_pipeline(
        tmp_path, llm, {"pipeline": {"report_grounding": False}}
    ).start("تطبيق عادات")
    assert run.status == "done"
    assert not _repair_calls(llm)
    assert not (run.dir / "09a-report-grounding.md").exists()
