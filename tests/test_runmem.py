"""Tests for cross-run agency memory (M46).

Grounded in retrieval-augmented generation (Lewis et al., 2020,
arXiv:2005.11401): prompts carry passages retrieved from the agency's own
run history.
"""

import json
import re

from wukala.config import load_config
from wukala.llm import MockLLM
from wukala.pipeline import Pipeline
from wukala.runmem import (
    MAX_BLOCK_CHARS,
    build_memory_context,
    retrieve,
)


def _write_run(runs_root, run_id, artifacts, mtime_offset=0):
    run_dir = runs_root / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    for name, text in artifacts.items():
        (run_dir / name).write_text(text, encoding="utf-8")
    return run_dir


def _make_pipeline(tmp_path, monkeypatch, llm, extra_pipeline_cfg=None, runs_root=None):
    monkeypatch.delenv("WUKALA_MODEL", raising=False)
    monkeypatch.delenv("WUKALA_BASE_URL", raising=False)
    monkeypatch.chdir(tmp_path)
    cfg_file = tmp_path / "cfg.json"
    cfg_file.write_text(
        json.dumps({"pipeline": extra_pipeline_cfg or {}}), encoding="utf-8"
    )
    return Pipeline(
        load_config(cfg_file), llm, runs_root=runs_root or (tmp_path / "runs")
    )


def _stage_prompts(pipe, stage_marker):
    return [
        c["messages"]
        for c in pipe.llm.calls
        if stage_marker in c["messages"][0]["content"]
    ]


# ---------------------------------------------------------------------------
# unit


def test_retrieves_relevant_passage(tmp_path):
    runs = tmp_path / "runs"
    _write_run(runs, "run-a", {"01-research.md": "دراسة عن تطبيقات تتبع المصاريف اليومية والميزانية"})
    _write_run(runs, "run-b", {"01-research.md": "متجر إلكتروني لبيع الإكسسوارات اليدوية والهدايا"})
    picked = retrieve(runs, "تطبيق لتتبع المصاريف والميزانية الشخصية")
    assert picked
    assert picked[0][0] == "run-a"
    assert "المصاريف" in picked[0][2]


def test_no_overlap_returns_empty(tmp_path):
    runs = tmp_path / "runs"
    _write_run(runs, "run-a", {"01-research.md": "zzqqxxyy uniquecontent"})
    assert retrieve(runs, "totally different words") == []
    assert build_memory_context(runs, "totally different words") == ""


def test_excludes_current_run(tmp_path):
    runs = tmp_path / "runs"
    _write_run(runs, "current", {"01-research.md": "expense tracker research notes"})
    assert retrieve(runs, "expense tracker", exclude_run_id="current") == []


def test_block_is_bounded(tmp_path):
    runs = tmp_path / "runs"
    big = "\n\n".join(f"فقرة رقم {i} " + "محتوى " * 40 for i in range(30))
    _write_run(runs, "run-a", {"02-product.md": big})
    block = build_memory_context(runs, "فقرة محتوى", max_chunks=6)
    assert len(block) <= MAX_BLOCK_CHARS + 200  # header slack


def test_english_and_arabic_share_vocabulary(tmp_path):
    runs = tmp_path / "runs"
    _write_run(runs, "run-a", {"04-design.md": "Django models with JWT auth and PostgreSQL storage"})
    picked = retrieve(runs, "نظام auth باستخدام JWT و Django")
    assert picked and "JWT" in picked[0][2]


def test_max_two_passages_per_artifact(tmp_path):
    runs = tmp_path / "runs"
    text = "\n\n".join(f"budget tracker note {i} with expenses" for i in range(10))
    _write_run(runs, "run-a", {"01-research.md": text})
    picked = retrieve(runs, "budget expenses tracker", max_chunks=6)
    from collections import Counter
    counts = Counter((r, a) for r, a, _ in picked)
    assert all(n <= 2 for n in counts.values())


# ---------------------------------------------------------------------------
# integration


def test_second_run_seeds_prompts_with_memory(tmp_path, monkeypatch):
    runs_root = tmp_path / "runs"

    def responder(system, messages):
        # the first run leaves an artifact that shares vocabulary with the idea
        if "Role key: researcher" in system:
            return "دراسة سوق تطبيقات تتبع المصاريف والميزانية الشخصية"
        return MockLLM._default_response(system, messages)

    pipe1 = _make_pipeline(tmp_path, monkeypatch, MockLLM(responder), runs_root=runs_root)
    state1 = pipe1.start("تطبيق لتتبع المصاريف اليومية")
    assert state1.status == "done"
    # first run: no history yet, so no memory block
    research_msgs = _stage_prompts(pipe1, "Role key: researcher")[0]
    assert not any("RELEVANT MEMORY FROM PAST RUNS" in m["content"] for m in research_msgs)

    pipe2 = _make_pipeline(tmp_path, monkeypatch, MockLLM(), runs_root=runs_root)
    state2 = pipe2.start("تطبيق لتتبع المصاريف اليومية")
    assert state2.status == "done"
    research_msgs2 = _stage_prompts(pipe2, "Role key: researcher")[0]
    mem = next(
        (m["content"] for m in research_msgs2 if "RELEVANT MEMORY FROM PAST RUNS" in m["content"]),
        None,
    )
    assert mem is not None
    assert state1.run_id in mem  # cites the earlier run
    # sprint and design stages got it too
    assert any(
        "RELEVANT MEMORY FROM PAST RUNS" in m["content"]
        for msgs in _stage_prompts(pipe2, "Role key: scrum_master")
        for m in msgs
    )
    assert any(
        "RELEVANT MEMORY FROM PAST RUNS" in m["content"]
        for msgs in _stage_prompts(pipe2, "Role key: architect")
        for m in msgs
    )
    # build/review/qa did NOT (bounded scope)
    assert not any(
        "RELEVANT MEMORY FROM PAST RUNS" in m["content"]
        for msgs in _stage_prompts(pipe2, "Role key: qa")
        for m in msgs
    )
    log = (state2.dir / "00-activity.log").read_text(encoding="utf-8")
    assert "ذاكرة الوكالة" in log


def test_memory_disabled_by_config(tmp_path, monkeypatch):
    runs_root = tmp_path / "runs"
    _write_run(runs_root, "old-run", {"01-research.md": "مصاريف ميزانية تتبع"})
    pipe = _make_pipeline(
        tmp_path, monkeypatch, MockLLM(),
        extra_pipeline_cfg={"run_memory": False}, runs_root=runs_root,
    )
    state = pipe.start("تطبيق لتتبع المصاريف اليومية")
    assert state.status == "done"
    research_msgs = _stage_prompts(pipe, "Role key: researcher")[0]
    assert not any("RELEVANT MEMORY FROM PAST RUNS" in m["content"] for m in research_msgs)


def test_irrelevant_history_not_injected(tmp_path, monkeypatch):
    runs_root = tmp_path / "runs"
    _write_run(runs_root, "old-run", {"01-research.md": "zzqqxxyy totally unrelated content"})
    pipe = _make_pipeline(tmp_path, monkeypatch, MockLLM(), runs_root=runs_root)
    state = pipe.start("تطبيق لتتبع المصاريف اليومية")
    assert state.status == "done"
    research_msgs = _stage_prompts(pipe, "Role key: researcher")[0]
    assert not any("RELEVANT MEMORY FROM PAST RUNS" in m["content"] for m in research_msgs)
