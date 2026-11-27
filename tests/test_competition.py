"""M39: candidate competition - multiagent debate + LLM-as-a-Judge.

Techniques: Du et al. 2023 (arXiv:2305.14325), LLM-as-a-Judge survey
(arXiv:2412.05579).
"""
import json
import re

import pytest

from wukala.config import load_config
from wukala.llm import MockLLM
from wukala.pipeline import Pipeline


def make_pipeline(tmp_path, monkeypatch, llm, cfg_data):
    monkeypatch.delenv("WUKALA_MODEL", raising=False)
    monkeypatch.delenv("WUKALA_BASE_URL", raising=False)
    monkeypatch.chdir(tmp_path)
    cfg_file = tmp_path / "c.json"
    cfg_file.write_text(json.dumps(cfg_data))
    return Pipeline(load_config(cfg_file), llm, runs_root=tmp_path / "runs")


class CompetitionMock(MockLLM):
    """Each dev build call returns a distinct solution; the judge picks #2."""

    def __init__(self, winner_line="WINNER: 2"):
        super().__init__()
        self.build_calls = 0
        self.judge_calls = 0
        self.debate_calls = 0
        self.winner_line = winner_line

    def chat(self, model, messages, **kwargs):
        system = messages[0]["content"]
        user = "\n".join(m["content"] for m in messages if m["role"] == "user")
        if "JUDGE of a coding competition" in system:
            self.judge_calls += 1
            super().chat(model, messages, **kwargs)  # record the call
            return (
                self.winner_line
                + "\nSCORES: c1=6, c2=9\nWHY: candidate 2 has real tests."
            )
        if "DEBATE ROUND" in user:
            self.debate_calls += 1
            return super().chat(model, messages, **kwargs)
        # dev-role build candidates; "Role key: dev." must not match "devops"
        if (
            "Role key: dev." in system
            and "FILE PLAN REQUEST" not in user
            and "YOUR ASSIGNED FILES" not in user
        ):
            self.build_calls += 1
            n = self.build_calls
            super().chat(model, messages, **kwargs)  # record the call
            return (
                f"# solution {n}\n```path:main.py\n"
                f"VALUE = 'candidate-{n}'\n```\n"
                f"```path:tests/test_main.py\n# tests {n}\n```"
            )
        return super().chat(model, messages, **kwargs)


def test_competition_picks_winner(tmp_path, monkeypatch):
    llm = CompetitionMock()
    pipe = make_pipeline(tmp_path, monkeypatch, llm, {"pipeline": {"candidates": 3}})
    state = pipe.start("تطبيق ملاحظات")
    assert state.status == "done"
    assert llm.build_calls == 3
    assert llm.judge_calls == 1
    cand_dir = state.dir / "candidates"
    assert (cand_dir / "candidate-1.md").exists()
    assert (cand_dir / "candidate-3.md").exists()
    assert (cand_dir / "judge-verdict.md").exists()
    # the deliverable carries the WINNING candidate's code
    main = (state.dir / "deliverable" / "main.py").read_text()
    assert "candidate-2" in main
    log = (state.dir / "00-activity.log").read_text(encoding="utf-8")
    assert "الحكم اختار المتسابق 2" in log
    assert "مناظرة البناء بدأت" in log


def test_debate_round_writes_critiques(tmp_path, monkeypatch):
    llm = CompetitionMock()
    pipe = make_pipeline(
        tmp_path, monkeypatch, llm, {"pipeline": {"candidates": 2, "debate": True}}
    )
    state = pipe.start("تطبيق ملاحظات")
    assert state.status == "done"
    assert llm.debate_calls == 2
    assert (state.dir / "candidates" / "debate-1.md").exists()


def test_candidate_cap_protects_the_machine(tmp_path, monkeypatch):
    llm = CompetitionMock()
    pipe = make_pipeline(tmp_path, monkeypatch, llm, {"pipeline": {"candidates": 1000}})
    state = pipe.start("تطبيق ملاحظات")
    assert state.status == "done"
    assert llm.build_calls == Pipeline.CANDIDATE_CAP


def test_unclear_verdict_falls_back_to_first(tmp_path, monkeypatch):
    llm = CompetitionMock(winner_line="I cannot decide, they are all fine")
    pipe = make_pipeline(tmp_path, monkeypatch, llm, {"pipeline": {"candidates": 2}})
    state = pipe.start("تطبيق ملاحظات")
    assert state.status == "done"
    main = (state.dir / "deliverable" / "main.py").read_text()
    assert "candidate-1" in main
    log = (state.dir / "00-activity.log").read_text(encoding="utf-8")
    assert "افتراضياً" in log


def test_single_candidate_keeps_normal_path(tmp_path, monkeypatch):
    llm = CompetitionMock()
    pipe = make_pipeline(tmp_path, monkeypatch, llm, {"pipeline": {"candidates": 1}})
    state = pipe.start("تطبيق ملاحظات")
    assert state.status == "done"
    assert not (state.dir / "candidates").exists()
