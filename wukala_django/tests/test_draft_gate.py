"""Draft static gate (FrugalGPT cascade, arXiv:2305.05176), ported.

The cheapest component (execution-free static analysis) runs on the raw
build draft before the expensive ones. Errors go back to the dev for a
bounded redraft; a draft still broken after DRAFT_GATE_MAX_REDRAFTS
proceeds anyway, so the gate can never fail a run on its own.
"""
import json
import re

from wk_core.config import load_config
from wk_core.llm import MockLLM
from wk_runs.engine import Pipeline

BROKEN = (
    "Implementation draft.\n\n"
    "```path:store.py\nclass HabitStore:\n    def add(self, entry):\n        return entry\n```\n\n"
    "```path:cli.py\nfrom store import Missing\n```\n"
)
FIXED = (
    "Implementation redrafted.\n\n"
    "```path:store.py\nclass HabitStore:\n    def add(self, entry):\n        return entry\n```\n\n"
    "```path:cli.py\nfrom store import HabitStore\n```\n"
)


def make_pipeline(tmp_path, llm, cfg_data=None):
    cfg_file = tmp_path / "c.json"
    cfg_file.write_text(json.dumps(cfg_data or {}))
    return Pipeline(load_config(cfg_file), llm, runs_root=tmp_path / "runs")


def _redraft_calls(llm):
    return [
        c
        for c in llm.calls
        if any(
            m["role"] == "user" and "STATIC ANALYSIS OF YOUR DRAFT" in m["content"]
            for m in c["messages"]
        )
    ]


def _log(run):
    return (run.dir / "00-activity.log").read_text(encoding="utf-8")


def test_broken_draft_redrafted_before_expansion(tmp_path, db):
    def responder(system, messages):
        user_text = "\n".join(m["content"] for m in messages if m["role"] == "user")
        if re.search(r"Role key:\s*dev\b", system):
            if "STATIC ANALYSIS OF YOUR DRAFT" in user_text:
                return FIXED
            if "Rewrite the COMPLETE implementation" in user_text:
                return FIXED
            return BROKEN
        return MockLLM._default_response(system, messages)

    llm = MockLLM(responder)
    run = make_pipeline(tmp_path, llm).start("تطبيق عادات")
    assert run.status == "done"
    # exactly one redraft was needed
    assert len(_redraft_calls(llm)) == 1
    doc = (run.dir / "05m-draft-gate.md").read_text(encoding="utf-8")
    assert "Round 1: 1 errors" in doc
    assert "Draft clean after redraft 1" in doc
    assert "بوابة المسودة" in _log(run)
    # the deliverable holds the FIXED code
    cli = (run.dir / "deliverable" / "cli.py").read_text(encoding="utf-8")
    assert "HabitStore" in cli and "Missing" not in cli


def test_clean_draft_never_fires(tmp_path, db):
    def responder(system, messages):
        if re.search(r"Role key:\s*dev\b", system):
            return FIXED
        return MockLLM._default_response(system, messages)

    # FIXED is clean, so neither the gate nor self-refine changes anything
    llm = MockLLM(responder)
    run = make_pipeline(tmp_path, llm).start("تطبيق عادات")
    assert run.status == "done"
    assert not (run.dir / "05m-draft-gate.md").exists()
    assert "بوابة المسودة" not in _log(run)
    assert not _redraft_calls(llm)


def test_broken_beyond_bound_proceeds_unchanged(tmp_path, db):
    def responder(system, messages):
        if re.search(r"Role key:\s*dev\b", system):
            return BROKEN
        return MockLLM._default_response(system, messages)

    llm = MockLLM(responder)
    run = make_pipeline(tmp_path, llm).start("تطبيق عادات")
    # the gate redrafts at most DRAFT_GATE_MAX_REDRAFTS (2) per build attempt
    doc = (run.dir / "05m-draft-gate.md").read_text(encoding="utf-8")
    assert "still has errors" in doc
    assert len(_redraft_calls(llm)) >= 2
    # the run ultimately fails via the normal qa static-gate fix loop (the
    # draft gate itself never fails runs)
    assert run.status == "failed"


def test_draft_gate_disabled_with_static_gate(tmp_path, db):
    def responder(system, messages):
        if re.search(r"Role key:\s*dev\b", system):
            return BROKEN
        return MockLLM._default_response(system, messages)

    llm = MockLLM(responder)
    run = make_pipeline(
        tmp_path, llm, {"pipeline": {"static_gate": False}}
    ).start("تطبيق عادات")
    assert run.status == "done"
    assert not (run.dir / "05m-draft-gate.md").exists()
    assert "بوابة المسودة" not in _log(run)
    assert not _redraft_calls(llm)
