"""M59: skeleton-of-thought file expansion (Ning et al., arXiv:2307.15337).

The draft build is the skeleton; every substantial file (30+ lines, cap 6)
gets rewritten in its own focused dev call, then the build output is
reassembled. Short files stay as drafted. Skipped for dev teams and during
competition; pipeline.file_expansion: false opts out.
"""
import json
import re

from wukala.config import load_config
from wukala.llm import MockLLM
from wukala.pipeline import Pipeline

BIG_FILE = "import os\n" + "\n".join(f"VALUE_{i} = {i}" for i in range(35)) + "\n"
SMALL_FILE = "X = 1\n"


def make_pipeline(tmp_path, monkeypatch, llm, cfg_data=None):
    monkeypatch.delenv("WUKALA_MODEL", raising=False)
    monkeypatch.delenv("WUKALA_BASE_URL", raising=False)
    monkeypatch.chdir(tmp_path)
    cfg_file = tmp_path / "c.json"
    cfg_file.write_text(json.dumps(cfg_data or {}))
    return Pipeline(load_config(cfg_file), llm, runs_root=tmp_path / "runs")


def _expansion_calls(llm):
    return [
        c
        for c in llm.calls
        if any(
            m["role"] == "user" and "FILE EXPANSION (skeleton-of-thought)" in m["content"]
            for m in c["messages"]
        )
    ]


def _expansion_responder(system, messages):
    user_text = "\n".join(m["content"] for m in messages if m["role"] == "user")
    if re.search(r"Role key:\s*dev\b", system):
        if "FILE EXPANSION (skeleton-of-thought)" in user_text:
            return "```path:big.py\n# expanded with full attention\n" + BIG_FILE + "```\n"
        if "SELF-CRITIQUE (Self-Refine)" in user_text:
            return "No problems found."
        if "Rewrite the COMPLETE implementation" in user_text:
            # self-refine (M56) runs after expansion and rewrites everything;
            # a real model keeps the expanded files, so mirror that
            return (
                "Implementation refined.\n\n"
                "```path:big.py\n# expanded with full attention\n" + BIG_FILE + "```\n\n"
                "```path:small.py\n" + SMALL_FILE + "```\n"
            )
        return (
            "Implementation draft.\n\n"
            "```path:big.py\n" + BIG_FILE + "```\n\n"
            "```path:small.py\n" + SMALL_FILE + "```\n"
        )
    return MockLLM._default_response(system, messages)


def test_long_files_get_expanded_short_ones_do_not(tmp_path, monkeypatch):
    llm = MockLLM(_expansion_responder)
    pipe = make_pipeline(tmp_path, monkeypatch, llm)
    state = pipe.start("تطبيق عادات بسيط")
    assert state.status == "done"
    calls = _expansion_calls(llm)
    assert len(calls) == 1  # only big.py qualified
    assert "`big.py`" in calls[0]["messages"][-1]["content"]
    # the expanded version is what landed in the build artifact
    build = (state.dir / "05-build-log.md").read_text(encoding="utf-8")
    assert "expanded with full attention" in build
    # and in the actual deliverable
    assert "expanded with full attention" in (
        state.dir / "deliverable" / "big.py"
    ).read_text(encoding="utf-8")
    assert (state.dir / "deliverable" / "small.py").read_text(
        encoding="utf-8"
    ) == SMALL_FILE
    manifest = (state.dir / "05f-file-expansion.md").read_text(encoding="utf-8")
    assert "big.py" in manifest
    log = (state.dir / "00-activity.log").read_text(encoding="utf-8")
    assert "skeleton-of-thought" in log


def test_expansion_can_be_disabled(tmp_path, monkeypatch):
    llm = MockLLM(_expansion_responder)
    pipe = make_pipeline(
        tmp_path, monkeypatch, llm, {"pipeline": {"file_expansion": False}}
    )
    state = pipe.start("تطبيق عادات بسيط")
    assert state.status == "done"
    assert _expansion_calls(llm) == []
    assert not (state.dir / "05f-file-expansion.md").exists()


def test_expansion_skipped_for_dev_teams(tmp_path, monkeypatch):
    llm = MockLLM(_expansion_responder)
    pipe = make_pipeline(
        tmp_path, monkeypatch, llm, {"pipeline": {"dev_count": 2}}
    )
    state = pipe.start("تطبيق عادات بسيط")
    assert state.status == "done"
    # dev-team members already write one file each; no expansion on top
    assert _expansion_calls(llm) == []
