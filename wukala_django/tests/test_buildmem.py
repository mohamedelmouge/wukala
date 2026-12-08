"""Cross-run memory reaches the build stage, ported (Voyager's skill library,
Fan et al., arXiv:2305.16291 - M65).

Before this, cross-run memory was injected only into research, product,
sprint and design - the dev, whose mistakes cost the retry rounds, saw
nothing from past runs. The build stage retrieves by the technical content
(idea + stack + design), so a mistake made in an earlier run is in the
prompt before the model repeats it.
"""
import json

from wk_core.config import load_config
from wk_core.llm import MockLLM
from wk_runs.engine import Pipeline


def _make_pipeline(tmp_path, llm, runs_root, extra_pipeline_cfg=None):
    cfg_file = tmp_path / "cfg.json"
    cfg_file.write_text(
        json.dumps({"pipeline": extra_pipeline_cfg or {}}), encoding="utf-8"
    )
    return Pipeline(load_config(cfg_file), llm, runs_root=runs_root)


def _stage_prompts(llm, stage_marker):
    return [
        c["messages"]
        for c in llm.calls
        if stage_marker in c["messages"][0]["content"]
    ]


def _has_memory(msgs_list):
    return any(
        "RELEVANT MEMORY FROM PAST RUNS" in m["content"]
        for msgs in msgs_list
        for m in msgs
    )


def test_build_gets_memory_on_second_run(tmp_path, db):
    runs_root = tmp_path / "runs"

    def responder(system, messages):
        if "Role key: researcher" in system:
            return "دراسة سوق تطبيقات تتبع المصاريف والميزانية الشخصية"
        return MockLLM._default_response(system, messages)

    llm1 = MockLLM(responder)
    pipe1 = _make_pipeline(tmp_path, llm1, runs_root)
    run1 = pipe1.start("تطبيق لتتبع المصاريف اليومية")
    assert run1.status == "done"
    # the first run's dev saw no history
    assert not _has_memory(_stage_prompts(llm1, "Role key: dev"))

    llm2 = MockLLM()
    pipe2 = _make_pipeline(tmp_path, llm2, runs_root)
    run2 = pipe2.start("تطبيق لتتبع المصاريف اليومية")
    assert run2.status == "done"
    dev_msgs = _stage_prompts(llm2, "Role key: dev")
    assert _has_memory(dev_msgs), "build stage got no cross-run memory"
    mem = next(
        m["content"]
        for msgs in dev_msgs
        for m in msgs
        if "RELEVANT MEMORY FROM PAST RUNS" in m["content"]
    )
    assert run1.run_id in mem
    # review and qa stay out of scope (bounded prompts)
    assert not _has_memory(_stage_prompts(llm2, "Role key: reviewer"))
    assert not _has_memory(_stage_prompts(llm2, "Role key: qa"))


def test_build_retrieval_uses_technical_content(tmp_path, db):
    # the old run shares NO idea vocabulary with the new run, only the
    # technical stack named in the design: the build query must still
    # find it
    runs_root = tmp_path / "runs"
    old = runs_root / "run-old"
    old.mkdir(parents=True)
    (old / "04-design.md").write_text(
        "TECHNICAL DESIGN: sqlite database with WAL mode and indexed "
        "timestamps for the ledger tables.",
        encoding="utf-8",
    )

    def responder(system, messages):
        if "Role key: architect" in system:
            return (
                "TECHNICAL DESIGN\n\n```contract\nstorage: sqlite with WAL mode\n```\n"
                "Use sqlite for persistence."
            )
        return MockLLM._default_response(system, messages)

    llm = MockLLM(responder)
    pipe = _make_pipeline(tmp_path, llm, runs_root)
    run = pipe.start("مكتبة لمتابعة الكتب اللي قريتها")
    assert run.status == "done"
    dev_msgs = _stage_prompts(llm, "Role key: dev")
    assert _has_memory(dev_msgs), "build query ignored the technical content"


def test_build_memory_disabled_by_config(tmp_path, db):
    runs_root = tmp_path / "runs"
    old = runs_root / "old-run"
    old.mkdir(parents=True)
    (old / "01-research.md").write_text("مصاريف ميزانية تتبع", encoding="utf-8")
    llm = MockLLM()
    pipe = _make_pipeline(tmp_path, llm, runs_root, extra_pipeline_cfg={"run_memory": False})
    run = pipe.start("تطبيق لتتبع المصاريف اليومية")
    assert run.status == "done"
    assert not _has_memory(_stage_prompts(llm, "Role key: dev"))
