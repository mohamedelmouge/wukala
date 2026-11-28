"""M76: draft static gate (FrugalGPT-style cascade, Chen et al.,
arXiv:2305.05176).

The execution-free static analysis runs on the raw build draft BEFORE the
expensive calls (per-file expansion, self-refine, review). A draft with
broken imports goes straight back to the dev for a bounded redraft; a
draft still broken after the bound proceeds unchanged, so the gate never
adds a new way for a run to fail. Tied to pipeline.static_gate.
"""
import json
import re

from wukala.config import load_config
from wukala.llm import MockLLM
from wukala.pipeline import Pipeline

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


def make_pipeline(tmp_path, monkeypatch, llm, cfg_data=None):
    monkeypatch.delenv("WUKALA_MODEL", raising=False)
    monkeypatch.delenv("WUKALA_BASE_URL", raising=False)
    monkeypatch.chdir(tmp_path)
    cfg_file = tmp_path / "c.json"
    cfg_file.write_text(json.dumps(cfg_data or {}))
    return Pipeline(load_config(cfg_file), llm, runs_root=tmp_path / "runs")


def _dev_calls(llm):
    return [
        c for c in llm.calls
        if re.search(
            r"Role key:\s*dev\b",
            next(m["content"] for m in c["messages"] if m["role"] == "system"),
        )
    ]


def _redraft_calls(llm):
    return [
        c for c in llm.calls
        if any(
            m["role"] == "user" and "STATIC ANALYSIS OF YOUR DRAFT" in m["content"]
            for m in c["messages"]
        )
    ]


def _log(state):
    return (state.dir / "00-activity.log").read_text(encoding="utf-8")


def test_broken_draft_redrafted_before_expansion(tmp_path, monkeypatch):
    def responder(system, messages):
        user_text = "\n".join(m["content"] for m in messages if m["role"] == "user")
        if re.search(r"Role key:\s*dev\b", system):
            if "STATIC ANALYSIS OF YOUR DRAFT" in user_text:
                return FIXED
            if "SELF-CRITIQUE (Self-Refine)" in user_text:
                return "No problems found."
            if "Rewrite the COMPLETE implementation" in user_text:
                return FIXED
            return BROKEN
        return MockLLM._default_response(system, messages)

    llm = MockLLM(responder)
    pipe = make_pipeline(tmp_path, monkeypatch, llm)
    state = pipe.start("تطبيق عادات")
    assert state.status == "done"
    # exactly one redraft was needed
    assert len(_redraft_calls(llm)) == 1
    doc = (state.dir / "05m-draft-gate.md").read_text(encoding="utf-8")
    assert "Round 1: 1 errors" in doc
    assert "Draft clean after redraft 1" in doc
    assert "بوابة المسودة" in _log(state)
    # the deliverable holds the FIXED code
    cli = (state.dir / "deliverable" / "cli.py").read_text(encoding="utf-8")
    assert "HabitStore" in cli and "Missing" not in cli


def test_clean_draft_never_fires(tmp_path, monkeypatch):
    def responder(system, messages):
        if re.search(r"Role key:\s*dev\b", system):
            return FIXED
        return MockLLM._default_response(system, messages)
    # FIXED is clean, so neither the gate nor self-refine changes anything

    llm = MockLLM(responder)
    pipe = make_pipeline(tmp_path, monkeypatch, llm)
    state = pipe.start("تطبيق عادات")
    assert state.status == "done"
    assert not (state.dir / "05m-draft-gate.md").exists()
    assert "بوابة المسودة" not in _log(state)
    assert not _redraft_calls(llm)


def test_broken_beyond_bound_proceeds_unchanged(tmp_path, monkeypatch):
    def responder(system, messages):
        if re.search(r"Role key:\s*dev\b", system):
            if "SELF-CRITIQUE (Self-Refine)" in "\n".join(
                m["content"] for m in messages if m["role"] == "user"
            ):
                return "No problems found."
            return BROKEN
        return MockLLM._default_response(system, messages)

    llm = MockLLM(responder)
    pipe = make_pipeline(tmp_path, monkeypatch, llm)
    state = pipe.start("تطبيق عادات")
    # the gate redrafts at most DRAFT_GATE_MAX_REDRAFTS (2) per build attempt
    doc = (state.dir / "05m-draft-gate.md").read_text(encoding="utf-8")
    assert "still has errors" in doc
    first_build_redrafts = [
        c for c in _redraft_calls(llm)
    ]
    # 2 redrafts per build attempt, and the run ultimately fails via the
    # normal qa static-gate fix loop (the draft gate itself never fails runs)
    assert len(first_build_redrafts) >= 2
    assert state.status == "failed"


def test_draft_gate_disabled_with_static_gate(tmp_path, monkeypatch):
    def responder(system, messages):
        if re.search(r"Role key:\s*dev\b", system):
            if "SELF-CRITIQUE (Self-Refine)" in "\n".join(
                m["content"] for m in messages if m["role"] == "user"
            ):
                return "No problems found."
            return BROKEN
        return MockLLM._default_response(system, messages)

    llm = MockLLM(responder)
    pipe = make_pipeline(
        tmp_path, monkeypatch, llm, {"pipeline": {"static_gate": False}}
    )
    state = pipe.start("تطبيق عادات")
    assert state.status == "done"
    assert not (state.dir / "05m-draft-gate.md").exists()
    assert "بوابة المسودة" not in _log(state)
    assert not _redraft_calls(llm)
