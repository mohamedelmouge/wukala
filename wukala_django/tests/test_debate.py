"""Design debate (04a) and the API contract block (04b), ported (multi-agent
debate, Du et al., arXiv:2305.14325 - M52).

Two architects propose independently, exchange one debate round, and a lead
architect merges the strongest decisions into the final design. The
transcript is preserved as 04a-design-debate.md. Consensus early-stop
(ReConcile, arXiv:2309.13007): when the two designs agree, the remaining
calls are skipped. Default on; disable with pipeline.design_debate: false.
"""
import json
import re

from wk_core.config import load_config
from wk_core.llm import MockLLM
from wk_runs.engine import Pipeline
from wk_runs.gates.design_debate import designs_agree, token_jaccard


def make_pipeline(tmp_path, llm, cfg_data=None):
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
        # each architect keeps its own core decision, so they never agree
        if "DESIGN A: split" in user_text:
            return "UPDATED DESIGN B: one app with feature modules, kept mine"
        return "UPDATED DESIGN A: two apps, adopted their caching idea"
    if "FINAL technical design" in user_text:
        return "FINAL MERGED DESIGN\n```contract\nGET /api/x/ -> x\n```"
    return MockLLM._default_response(system, messages)


def _architect_calls(llm):
    return [
        c
        for c in llm.calls
        if re.search(
            r"Role key:\s*architect\b",
            next(m["content"] for m in c["messages"] if m["role"] == "system"),
        )
    ]


def test_debate_shapes_the_design(tmp_path, db):
    llm = MockLLM(_debate_responder)
    run = make_pipeline(tmp_path, llm).start("جانجو باك اند مع ريأكت فرونت")
    assert run.status == "done"

    # 2 proposals + 2 debate updates + 1 merge
    assert len(_architect_calls(llm)) == 5
    # the merged design is the stage artifact
    design = (run.dir / "04-design.md").read_text(encoding="utf-8")
    assert "FINAL MERGED DESIGN" in design
    # the whole debate is preserved
    doc = (run.dir / "04a-design-debate.md").read_text(encoding="utf-8")
    for marker in ("Proposal A", "Proposal B", "after the debate round"):
        assert marker in doc
    assert "DESIGN A" in doc and "DESIGN B" in doc
    # composition contract extraction still reads the final design (M49)
    contract = (run.dir / "04b-api-contract.md").read_text(encoding="utf-8")
    assert "GET /api/x/" in contract
    log = (run.dir / "00-activity.log").read_text(encoding="utf-8")
    assert "نقاش التصميم" in log


def test_debate_can_be_disabled(tmp_path, db):
    llm = MockLLM()
    run = make_pipeline(tmp_path, llm, {"pipeline": {"design_debate": False}}).start(
        "تطبيق عادات"
    )
    assert run.status == "done"
    assert len(_architect_calls(llm)) == 1
    assert not (run.dir / "04a-design-debate.md").exists()


def _consensus_responder(system, messages):
    if "architect A of TWO" in system:
        return "DESIGN: one Django app\n```contract\nGET /api/x/ -> x\n```\n- get_x(id) -> dict"
    if "architect B of TWO" in system:
        return "DESIGN: one Django app\n```contract\nGET /api/x/ -> x\n```\n- get_x(id) -> dict"
    return MockLLM._default_response(system, messages)


def _exchange_consensus_responder(system, messages):
    user_text = "\n".join(m["content"] for m in messages if m["role"] == "user")
    if "architect A of TWO" in system:
        return "DESIGN A: two apps, very different from B, custom tokens xyz"
    if "architect B of TWO" in system:
        return "DESIGN B: one app, feature modules, nothing like A at all"
    if "EXCHANGE ROUND" in user_text:
        return "CONVERGED DESIGN: one app with modules\n```contract\nGET /api/x/ -> x\n```"
    return MockLLM._default_response(system, messages)


def test_token_jaccard_basics():
    assert token_jaccard("", "") == 1.0
    assert token_jaccard("the quick fox", "the quick fox") == 1.0
    assert token_jaccard("alpha beta gamma", "delta epsilon zeta") == 0.0
    # one differing word in four-union keeps similarity high
    assert token_jaccard("a b c", "a b d") == 0.5


def test_designs_agree_strictness():
    base = "DESIGN: one app\n```contract\nGET /api/x/ -> x\n```\n- get_x(id) -> dict"
    assert designs_agree(base, base)
    # identical except the contract -> NOT consensus
    other_contract = base.replace("GET /api/x/ -> x", "POST /api/y/ -> y")
    assert not designs_agree(base, other_contract)
    # identical except a declared interface -> NOT consensus
    other_iface = base.replace("- get_x(id) -> dict", "- get_z(id) -> dict")
    assert not designs_agree(base, other_iface)
    # clearly different prose -> NOT consensus
    assert not designs_agree(base, "something entirely different " * 20)


def test_consensus_at_proposal_stage_skips_debate(tmp_path, db):
    llm = MockLLM(_consensus_responder)
    run = make_pipeline(tmp_path, llm).start("جانجو باك اند مع ريأكت فرونت")
    assert run.status == "done"
    # only the two proposals ran - exchange and merge were skipped
    assert len(_architect_calls(llm)) == 2
    design = (run.dir / "04-design.md").read_text(encoding="utf-8")
    assert "DESIGN: one Django app" in design
    doc = (run.dir / "04a-design-debate.md").read_text(encoding="utf-8")
    assert "Consensus reached at proposal stage" in doc
    # contract extraction still works on the agreed design
    contract = (run.dir / "04b-api-contract.md").read_text(encoding="utf-8")
    assert "GET /api/x/" in contract
    log = (run.dir / "00-activity.log").read_text(encoding="utf-8")
    assert "اتفقوا من أول تصميمين" in log


def test_consensus_after_exchange_skips_only_merge(tmp_path, db):
    llm = MockLLM(_exchange_consensus_responder)
    run = make_pipeline(tmp_path, llm).start("جانجو باك اند")
    assert run.status == "done"
    # 2 proposals + 2 exchange updates; merge skipped
    assert len(_architect_calls(llm)) == 4
    design = (run.dir / "04-design.md").read_text(encoding="utf-8")
    assert "CONVERGED DESIGN" in design
    doc = (run.dir / "04a-design-debate.md").read_text(encoding="utf-8")
    assert "Consensus reached after the exchange round" in doc
    log = (run.dir / "00-activity.log").read_text(encoding="utf-8")
    assert "اتفاق بعد جولة التبادل" in log


def test_disagreement_keeps_full_debate(tmp_path, db):
    # the original M52 responder proposes two different designs
    llm = MockLLM(_debate_responder)
    run = make_pipeline(tmp_path, llm).start("جانجو باك اند مع ريأكت فرونت")
    assert run.status == "done"
    assert len(_architect_calls(llm)) == 5
    design = (run.dir / "04-design.md").read_text(encoding="utf-8")
    assert "FINAL MERGED DESIGN" in design
