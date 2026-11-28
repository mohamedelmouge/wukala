"""M65: cross-run memory reaches the build stage (Voyager's skill library,
Fan et al., arXiv:2305.16291).

Until now cross-run memory was injected only into research, product,
sprint and design - the dev, whose mistakes cost the retry rounds, saw
nothing from past runs. The build stage now retrieves by the technical
content (idea + stack + design), so a mistake made in an earlier run is
in the prompt before the model repeats it.
"""
import json

from wukala.config import load_config
from wukala.llm import MockLLM
from wukala.pipeline import Pipeline


def _make_pipeline(tmp_path, monkeypatch, llm, runs_root, extra_pipeline_cfg=None):
    monkeypatch.delenv("WUKALA_MODEL", raising=False)
    monkeypatch.delenv("WUKALA_BASE_URL", raising=False)
    monkeypatch.chdir(tmp_path)
    cfg_file = tmp_path / "cfg.json"
    cfg_file.write_text(
        json.dumps({"pipeline": extra_pipeline_cfg or {}}), encoding="utf-8"
    )
    return Pipeline(load_config(cfg_file), llm, runs_root=runs_root)


def _stage_prompts(pipe, stage_marker):
    return [
        c["messages"]
        for c in pipe.llm.calls
        if stage_marker in c["messages"][0]["content"]
    ]


def _has_memory(msgs_list):
    return any(
        "RELEVANT MEMORY FROM PAST RUNS" in m["content"]
        for msgs in msgs_list
        for m in msgs
    )


def test_build_gets_memory_on_second_run(tmp_path, monkeypatch):
    runs_root = tmp_path / "runs"

    def responder(system, messages):
        if "Role key: researcher" in system:
            return "دراسة سوق تطبيقات تتبع المصاريف والميزانية الشخصية"
        return MockLLM._default_response(system, messages)

    pipe1 = _make_pipeline(tmp_path, monkeypatch, MockLLM(responder), runs_root)
    state1 = pipe1.start("تطبيق لتتبع المصاريف اليومية")
    assert state1.status == "done"
    # the first run's dev saw no history
    assert not _has_memory(_stage_prompts(pipe1, "Role key: dev"))

    pipe2 = _make_pipeline(tmp_path, monkeypatch, MockLLM(), runs_root)
    state2 = pipe2.start("تطبيق لتتبع المصاريف اليومية")
    assert state2.status == "done"
    dev_msgs = _stage_prompts(pipe2, "Role key: dev")
    assert _has_memory(dev_msgs), "build stage got no cross-run memory"
    mem = next(
        m["content"]
        for msgs in dev_msgs
        for m in msgs
        if "RELEVANT MEMORY FROM PAST RUNS" in m["content"]
    )
    assert state1.run_id in mem
    # review and qa stay out of scope (bounded prompts)
    assert not _has_memory(_stage_prompts(pipe2, "Role key: reviewer"))
    assert not _has_memory(_stage_prompts(pipe2, "Role key: qa"))


def test_build_retrieval_uses_technical_content(tmp_path, monkeypatch):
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

    pipe = _make_pipeline(tmp_path, monkeypatch, MockLLM(responder), runs_root)
    state = pipe.start("مكتبة لمتابعة الكتب اللي قريتها")
    assert state.status == "done"
    dev_msgs = _stage_prompts(pipe, "Role key: dev")
    assert _has_memory(dev_msgs), "build query ignored the technical content"


def test_build_memory_disabled_by_config(tmp_path, monkeypatch):
    runs_root = tmp_path / "runs"
    old = runs_root / "old-run"
    old.mkdir(parents=True)
    (old / "01-research.md").write_text("مصاريف ميزانية تتبع", encoding="utf-8")
    pipe = _make_pipeline(
        tmp_path, monkeypatch, MockLLM(), runs_root,
        extra_pipeline_cfg={"run_memory": False},
    )
    state = pipe.start("تطبيق لتتبع المصاريف اليومية")
    assert state.status == "done"
    assert not _has_memory(_stage_prompts(pipe, "Role key: dev"))
