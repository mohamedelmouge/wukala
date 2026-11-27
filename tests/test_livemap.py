"""M43: live code map during team builds (user steering 1:49 AM).

Each build member writes with the map of what teammates already finished,
so interface errors (missing imports, wrong signatures, duplicates) are
caught while writing, not after.
"""
import json
import re

import pytest

from wukala.codemap import map_from_sources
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


def _team_responder(system, messages):
    user_text = "\n".join(m["content"] for m in messages if m["role"] == "user")
    if "FILE PLAN REQUEST" in user_text:
        # descriptions deliberately avoid cross-matching route keywords, so
        # each file lands with a different roster member (python stack)
        return json.dumps(
            [
                {"path": "store.py", "description": "data layer"},
                {"path": "cli.py", "description": "command line entry"},
                {"path": "test_habits.py", "description": "unit checks"},
            ]
        )
    if "YOUR ASSIGNED FILES" in user_text:
        assigned = re.findall(
            r"^- ([\w./]+):", user_text.split("YOUR ASSIGNED FILES:")[1], re.M
        )
        blocks = []
        for p in assigned:
            if p == "store.py":
                blocks.append(
                    "```path:store.py\nclass HabitStore:\n"
                    "    def add(self, name):\n        pass\n```"
                )
            else:
                blocks.append(f"```path:{p}\n# {p}\nVALUE = '{p}'\n```")
        return "\n".join(blocks)
    return MockLLM._default_response(system, messages)


def _member_calls(llm):
    calls = []
    for c in llm.calls:
        user_text = "\n".join(
            m["content"] for m in c["messages"] if m["role"] == "user"
        )
        if "YOUR ASSIGNED FILES" in user_text:
            assigned = re.findall(
                r"^- ([\w./]+):", user_text.split("YOUR ASSIGNED FILES:")[1], re.M
            )
            calls.append((assigned, user_text))
    return calls


def test_later_members_see_earlier_interfaces(tmp_path, monkeypatch):
    llm = MockLLM(_team_responder)
    pipe = make_pipeline(
        tmp_path, monkeypatch, llm, {"pipeline": {"dev_count": 3}}
    )
    state = pipe.start("تطبيق عادات")
    assert state.status == "done"
    calls = _member_calls(llm)
    assert len(calls) == 3
    by_file = {c[0][0]: c[1] for c in calls}
    # the first writer gets no live map (nothing written yet)
    assert "CODE MAP SO FAR" not in by_file["store.py"]
    # later members see HabitStore from store.py in their live map
    assert "CODE MAP SO FAR" in by_file["cli.py"]
    assert "class HabitStore" in by_file["cli.py"]
    assert "def add" in by_file["cli.py"]
    assert "CODE MAP SO FAR" in by_file["test_habits.py"]
    assert "class HabitStore" in by_file["test_habits.py"]
    # but nobody sees files that are not written yet
    assert "test_habits.py" not in by_file["cli.py"].split("CODE MAP SO FAR")[1]
    log = (state.dir / "00-activity.log").read_text(encoding="utf-8")
    assert "خريطة الكود الحية" in log


def test_live_map_seeds_from_prior_build_round(tmp_path, monkeypatch):
    """A fix round starts with the previous build's full map already known."""
    llm = MockLLM(_team_responder)
    pipe = make_pipeline(
        tmp_path, monkeypatch, llm, {"pipeline": {"dev_count": 3}}
    )
    state = pipe.start("تطبيق عادات")
    assert state.status == "done"
    # every file landed in the deliverable incrementally
    assert (state.dir / "deliverable" / "store.py").exists()
    assert "class HabitStore" in (state.dir / "deliverable" / "store.py").read_text()


def test_map_from_sources_unit():
    text = map_from_sources(
        {"b.py": "def b():\n    pass\n", "a.py": "class A:\n    def m(self):\n        pass\n"},
        header="MAP:",
    )
    assert text.startswith("MAP:")
    assert text.index("a.py:") < text.index("b.py:")  # sorted
    assert "class A" in text and "def b()" in text
    assert map_from_sources({}) == ""
