"""M83: report grounding (ALCE citation recall, Gao et al.,
arXiv:2305.14627).

The client report is the run's user-facing surface, and a small local
reporter can invent file names. The gate checks every path-like token
in the report against the deliverable + run artifacts - fully local,
no model call when the report is honest. One bounded reporter repair;
never blocks a run. pipeline.report_grounding: false opts out.
"""
import json
import re

from wukala.config import load_config
from wukala.llm import MockLLM
from wukala.pipeline import Pipeline, _phantom_report_paths

PHANTOM_REPORT = (
    "تقرير العميل\n\n"
    "التطبيق جاهز: الملف `api.py` فيه كل المنطق، والملف "
    "utils/helper.js بيدعم الواجهة. التشغيل من `main.py`.\n"
)
FIXED_REPORT = (
    "تقرير العميل\n\n"
    "التطبيق جاهز: كل المنطق في `main.py`. التشغيل من `main.py`.\n"
)


def make_pipeline(tmp_path, monkeypatch, llm, cfg_data=None):
    monkeypatch.delenv("WUKALA_MODEL", raising=False)
    monkeypatch.delenv("WUKALA_BASE_URL", raising=False)
    monkeypatch.chdir(tmp_path)
    cfg_file = tmp_path / "c.json"
    cfg_file.write_text(json.dumps(cfg_data or {}))
    return Pipeline(load_config(cfg_file), llm, runs_root=tmp_path / "runs")


def _responder(report_text, fixed_text=None):
    def responder(system, messages):
        user_text = "\n".join(
            m["content"] for m in messages if m["role"] == "user"
        )
        if re.search(r"Role key:\s*reporter\b", system):
            if "REPORT GROUNDING" in user_text:
                return fixed_text or report_text
            return report_text
        if re.search(r"Role key:\s*dev\b", system):
            if "SELF-CRITIQUE (Self-Refine)" in user_text:
                return "No problems found."
        return MockLLM._default_response(system, messages)

    return responder


def _repair_calls(llm):
    return [
        c
        for c in llm.calls
        if any("REPORT GROUNDING" in m["content"] for m in c["messages"])
    ]


# ---------------------------------------------------------------------------
# unit


def test_unit_phantom_detection():
    real = {"main.py", "README.md", "tests/test_main.py", "test_main.py"}
    assert _phantom_report_paths("`api.py`", real) == ["api.py"]
    assert _phantom_report_paths("utils/helper.js", real) == [
        "utils/helper.js"
    ]
    assert _phantom_report_paths("`main.py`", real) == []
    assert _phantom_report_paths("test_main.py", real) == []  # basename
    assert _phantom_report_paths("https://x.com/docs.html", real) == []
    assert _phantom_report_paths("Django==5.2.19", real) == []
    assert _phantom_report_paths("نص عربي من غير ملفات", real) == []


# ---------------------------------------------------------------------------
# integration


def test_phantom_report_gets_one_repair(tmp_path, monkeypatch):
    llm = MockLLM(_responder(PHANTOM_REPORT, FIXED_REPORT))
    pipe = make_pipeline(tmp_path, monkeypatch, llm)
    state = pipe.start("تطبيق عادات")
    assert state.status == "done"
    assert len(_repair_calls(llm)) == 1
    doc = (state.dir / "09a-report-grounding.md").read_text(
        encoding="utf-8"
    )
    assert "no phantom files" in doc
    assert "Report rewritten by the gate: yes" in doc
    report = (state.dir / "09-client-report-ar.md").read_text(
        encoding="utf-8"
    )
    assert "api.py" not in report
    log = (state.dir / "00-activity.log").read_text(encoding="utf-8")
    assert "فحص التقرير" in log


def test_honest_report_never_fires(tmp_path, monkeypatch):
    llm = MockLLM(_responder(FIXED_REPORT))
    pipe = make_pipeline(tmp_path, monkeypatch, llm)
    state = pipe.start("تطبيق عادات")
    assert state.status == "done"
    assert not _repair_calls(llm)
    doc = (state.dir / "09a-report-grounding.md").read_text(
        encoding="utf-8"
    )
    assert "no phantom files" in doc


def test_repair_never_blocks(tmp_path, monkeypatch):
    # The reporter keeps the phantom: the run still finishes and the
    # phantom is recorded.
    llm = MockLLM(_responder(PHANTOM_REPORT, PHANTOM_REPORT))
    pipe = make_pipeline(tmp_path, monkeypatch, llm)
    state = pipe.start("تطبيق عادات")
    assert state.status == "done"
    assert len(_repair_calls(llm)) == 1
    doc = (state.dir / "09a-report-grounding.md").read_text(
        encoding="utf-8"
    )
    assert "api.py" in doc


def test_report_grounding_disabled(tmp_path, monkeypatch):
    llm = MockLLM(_responder(PHANTOM_REPORT, FIXED_REPORT))
    pipe = make_pipeline(
        tmp_path, monkeypatch, llm, {"pipeline": {"report_grounding": False}}
    )
    state = pipe.start("تطبيق عادات")
    assert state.status == "done"
    assert not _repair_calls(llm)
    assert not (state.dir / "09a-report-grounding.md").exists()
