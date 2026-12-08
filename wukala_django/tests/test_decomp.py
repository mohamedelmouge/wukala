"""Least-to-most task decomposition (05d), ported.

Before any code is written the scrum master breaks the build into ordered
subtasks (shared foundations first); the plan is kept in
05d-task-decomposition.md and injected into every build attempt, so the team
implements step by step instead of emitting all files in one shot.
"""
import json
import re

from wk_core.config import load_config
from wk_core.llm import MockLLM
from wk_runs.engine import Pipeline


def make_pipeline(tmp_path, llm, cfg_data=None):
    cfg_file = tmp_path / "c.json"
    cfg_file.write_text(json.dumps(cfg_data or {}))
    return Pipeline(load_config(cfg_file), llm, runs_root=tmp_path / "runs")


def _decomp_calls(llm):
    return [
        c
        for c in llm.calls
        if any(m["role"] == "user" and "TASK DECOMPOSITION - least-to-most" in m["content"] for m in c["messages"])
    ]


def test_decomposition_runs_by_default(tmp_path, db):
    llm = MockLLM()
    run = make_pipeline(tmp_path, llm).start("تطبيق عادات بسيط")
    assert run.status == "done"
    plan = (run.dir / "05d-task-decomposition.md").read_text(encoding="utf-8")
    assert "least-to-most" in plan
    dev_calls = [
        c
        for c in llm.calls
        if re.search(r"Role key:\s*dev\b", next(m["content"] for m in c["messages"] if m["role"] == "system"))
    ]
    assert dev_calls
    assert any("TASK PLAN - implement the subtasks" in m["content"] for m in dev_calls[0]["messages"])
    assert len(_decomp_calls(llm)) == 1


def test_decomposition_can_be_disabled(tmp_path, db):
    llm = MockLLM()
    run = make_pipeline(tmp_path, llm, {"pipeline": {"task_decomposition": False}}).start(
        "تطبيق عادات بسيط"
    )
    assert run.status == "done"
    assert not (run.dir / "05d-task-decomposition.md").exists()
    assert _decomp_calls(llm) == []


def test_plan_is_reused_across_fix_rounds(tmp_path, db):
    # a review rejection forces a second build attempt; the scrum master must
    # decompose only once and the saved plan is reused. The rejection has to be
    # unanimous now that the verdict is voted on (self-consistency, M57).
    verdicts = iter(["CHANGES REQUESTED"] * 3 + ["APPROVED"] * 3)

    def responder(system, messages):
        user_text = "\n".join(m["content"] for m in messages if m["role"] == "user")
        # only the gating revise call is voted on; the CoVE draft, questions and
        # answers calls must not eat a verdict from the iterator
        if re.search(r"Role key:\s*reviewer\b", system) and "VERIFICATION RESULTS" in user_text:
            return "Reviewed.\n\nVerdict: " + next(verdicts, "APPROVED")
        return MockLLM._default_response(system, messages)

    llm = MockLLM(responder)
    run = make_pipeline(tmp_path, llm).start("تطبيق عادات بسيط")
    assert run.status == "done"
    assert run.stage_map["build"].attempts == 2
    assert len(_decomp_calls(llm)) == 1
