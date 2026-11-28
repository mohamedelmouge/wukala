"""M55: Least-to-most task decomposition (Zhou et al., arXiv:2205.10625).

Before any code is written, the scrum master breaks the build into ordered
subtasks (shared foundations first); the plan is kept in
05d-task-decomposition.md and injected into every build attempt, so the dev
team implements step by step instead of emitting all files in one shot.
Default on; pipeline.task_decomposition: false opts out.
"""
import json
import re

from wukala.config import load_config
from wukala.llm import MockLLM
from wukala.pipeline import Pipeline


def make_pipeline(tmp_path, monkeypatch, llm, cfg_data=None):
    monkeypatch.delenv("WUKALA_MODEL", raising=False)
    monkeypatch.delenv("WUKALA_BASE_URL", raising=False)
    monkeypatch.chdir(tmp_path)
    cfg_file = tmp_path / "c.json"
    cfg_file.write_text(json.dumps(cfg_data or {}))
    return Pipeline(load_config(cfg_file), llm, runs_root=tmp_path / "runs")


def _decomp_calls(llm):
    return [
        c
        for c in llm.calls
        if any(
            m["role"] == "user" and "TASK DECOMPOSITION - least-to-most" in m["content"]
            for m in c["messages"]
        )
    ]


def test_decomposition_runs_by_default(tmp_path, monkeypatch):
    llm = MockLLM()
    pipe = make_pipeline(tmp_path, monkeypatch, llm)
    state = pipe.start("تطبيق عادات بسيط")
    assert state.status == "done"
    # the plan was written once and is auditable
    plan = (state.dir / "05d-task-decomposition.md").read_text(encoding="utf-8")
    assert "least-to-most" in plan
    # ...and injected into the dev team's context
    dev_calls = [
        c
        for c in llm.calls
        if re.search(
            r"Role key:\s*dev\b",
            next(m["content"] for m in c["messages"] if m["role"] == "system"),
        )
    ]
    assert dev_calls
    assert any(
        "TASK PLAN - implement the subtasks" in m["content"]
        for m in dev_calls[0]["messages"]
    )
    assert len(_decomp_calls(llm)) == 1


def test_decomposition_can_be_disabled(tmp_path, monkeypatch):
    llm = MockLLM()
    pipe = make_pipeline(
        tmp_path, monkeypatch, llm, {"pipeline": {"task_decomposition": False}}
    )
    state = pipe.start("تطبيق عادات بسيط")
    assert state.status == "done"
    assert not (state.dir / "05d-task-decomposition.md").exists()
    assert _decomp_calls(llm) == []


def test_plan_is_reused_across_fix_rounds(tmp_path, monkeypatch):
    # 3 verdict votes per review round (M57): round 1 all reject, round 2
    # all approve
    verdicts = iter(["CHANGES REQUESTED"] * 3 + ["APPROVED"] * 3)

    def responder(system, messages):
        user_text = "\n".join(m["content"] for m in messages if m["role"] == "user")
        if re.search(r"Role key:\s*reviewer\b", system):
            if "VERIFICATION RESULTS" in user_text:
                return "Reviewed after verification.\n\nVerdict: " + next(verdicts)
        return MockLLM._default_response(system, messages)

    llm = MockLLM(responder)
    pipe = make_pipeline(tmp_path, monkeypatch, llm)
    state = pipe.start("تطبيق عادات بسيط")
    assert state.status == "done"
    # a review rejection forced a second build attempt, but the scrum
    # master decomposed only once - the saved plan was reused
    assert len(_decomp_calls(llm)) == 1
