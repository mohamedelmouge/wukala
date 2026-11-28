"""M52: design debate (multi-agent debate, Du et al., arXiv:2305.14325).

Two architects propose independently, exchange one debate round, and a
lead architect merges the strongest decisions into the final design. The
transcript is preserved as 04a-design-debate.md. Default on; disable with
pipeline.design_debate: false.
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


def _debate_responder(system, messages):
    user_text = "\n".join(m["content"] for m in messages if m["role"] == "user")
    if "architect A of TWO" in system:
        return "DESIGN A: split into two apps"
    if "architect B of TWO" in system:
        return "DESIGN B: one app, feature modules"
    if "EXCHANGE ROUND" in user_text:
        return "UPDATED DESIGN (adopted their stronger idea)"
    if "FINAL technical design" in user_text:
        return "FINAL MERGED DESIGN\n```contract\nGET /api/x/ -> x\n```"
    return MockLLM._default_response(system, messages)


def _architect_calls(llm):
    return [
        c for c in llm.calls
        if re.search(
            r"Role key:\s*architect\b",
            next(m["content"] for m in c["messages"] if m["role"] == "system"),
        )
    ]


def test_debate_shapes_the_design(tmp_path, monkeypatch):
    llm = MockLLM(_debate_responder)
    pipe = make_pipeline(tmp_path, monkeypatch, llm)
    state = pipe.start("جانجو باك اند مع ريأكت فرونت")
    assert state.status == "done"

    # 2 proposals + 2 debate updates + 1 merge
    assert len(_architect_calls(llm)) == 5
    # the merged design is the stage artifact
    design = (state.dir / "04-design.md").read_text(encoding="utf-8")
    assert "FINAL MERGED DESIGN" in design
    # the whole debate is preserved
    doc = (state.dir / "04a-design-debate.md").read_text(encoding="utf-8")
    for marker in ("Proposal A", "Proposal B", "after the debate round"):
        assert marker in doc
    assert "DESIGN A" in doc and "DESIGN B" in doc
    # composition contract extraction still reads the final design (M49)
    contract = (state.dir / "04b-api-contract.md").read_text(encoding="utf-8")
    assert "GET /api/x/" in contract
    log = (state.dir / "00-activity.log").read_text(encoding="utf-8")
    assert "نقاش التصميم" in log


def test_debate_can_be_disabled(tmp_path, monkeypatch):
    llm = MockLLM()
    pipe = make_pipeline(
        tmp_path, monkeypatch, llm, {"pipeline": {"design_debate": False}}
    )
    state = pipe.start("تطبيق عادات")
    assert state.status == "done"
    assert len(_architect_calls(llm)) == 1
    assert not (state.dir / "04a-design-debate.md").exists()
