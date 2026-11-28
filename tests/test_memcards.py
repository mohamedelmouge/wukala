"""M58: GraphRAG-style distilled memory cards (Edge et al., arXiv:2404.16130).

Each completed run is distilled once into a structured memory card
(09-memory-card.md); future runs retrieve these dense global summaries
first and fill the remaining prompt budget with raw passages. Default on;
pipeline.memory_cards: false opts out. A failed card call never breaks a
finished run.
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


def _card_responder(system, messages):
    user_text = "\n".join(m["content"] for m in messages if m["role"] == "user")
    if "MEMORY CARD" in user_text:
        return (
            "IDEA: تطبيق عادات بسيط\n"
            "STACK: python\n"
            "KEY DECISIONS:\n- CARD-ALPHA-7 storage in sqlite\n"
            "WHAT FAILED: nothing\n"
            "OUTCOME: shipped"
        )
    return MockLLM._default_response(system, messages)


def test_completed_run_writes_a_memory_card(tmp_path, monkeypatch):
    llm = MockLLM(_card_responder)
    pipe = make_pipeline(tmp_path, monkeypatch, llm)
    state = pipe.start("تطبيق عادات بسيط")
    assert state.status == "done"
    card = (state.dir / "09-memory-card.md").read_text(encoding="utf-8")
    assert "CARD-ALPHA-7" in card
    log = (state.dir / "00-activity.log").read_text(encoding="utf-8")
    assert "memory card" in log
    # exactly one distillation call, made by the reporter role
    card_calls = [
        c
        for c in llm.calls
        if any(
            m["role"] == "user" and "MEMORY CARD" in m["content"]
            for m in c["messages"]
        )
    ]
    assert len(card_calls) == 1
    system = next(
        m["content"] for m in card_calls[0]["messages"] if m["role"] == "system"
    )
    assert re.search(r"Role key:\s*reporter\b", system)


def test_next_run_retrieves_the_distilled_card(tmp_path, monkeypatch):
    llm = MockLLM(_card_responder)
    pipe = make_pipeline(tmp_path, monkeypatch, llm)
    first = pipe.start("تطبيق عادات بسيط")
    assert first.status == "done"

    mark = len(llm.calls)
    second = pipe.start("تطبيق عادات للدراسة")
    assert second.status == "done"
    # the researcher of the SECOND run saw run 1's distilled summary
    research_calls = [
        c
        for c in llm.calls[mark:]
        if re.search(
            r"Role key:\s*researcher\b",
            next(m["content"] for m in c["messages"] if m["role"] == "system"),
        )
    ]
    assert research_calls
    seen = "\n".join(
        m["content"] for m in research_calls[0]["messages"] if m["role"] == "user"
    )
    assert "CARD-ALPHA-7" in seen
    assert "distilled summary" in seen


def test_memory_cards_can_be_disabled(tmp_path, monkeypatch):
    llm = MockLLM(_card_responder)
    pipe = make_pipeline(
        tmp_path, monkeypatch, llm, {"pipeline": {"memory_cards": False}}
    )
    state = pipe.start("تطبيق عادات بسيط")
    assert state.status == "done"
    assert not (state.dir / "09-memory-card.md").exists()
    assert not any(
        "MEMORY CARD" in m["content"]
        for c in llm.calls
        for m in c["messages"]
    )
