"""Role-scoped context (ported from tests/test_subscribe.py).

Each stage reads only the artifacts its role actually consumes, not the whole
raw history - smaller prompts, less dilution (the MetaGPT message-pool idea).
Stages absent from the map, and the reporter, keep the full history.
"""
import json
import re

import pytest

from wk_core.config import load_config
from wk_core.llm import MockLLM
from wk_runs.engine import Pipeline


def _make_pipeline(tmp_path, monkeypatch, llm):
    monkeypatch.delenv("WUKALA_MODEL", raising=False)
    monkeypatch.delenv("WUKALA_BASE_URL", raising=False)
    monkeypatch.chdir(tmp_path)
    cfg_file = tmp_path / "c.json"
    cfg_file.write_text(json.dumps({"pipeline": {"design_debate": False}}))
    return Pipeline(load_config(cfg_file), llm, runs_root=tmp_path / "runs")


def _role_users(llm, role):
    out = []
    for c in llm.calls:
        system = next(m["content"] for m in c["messages"] if m["role"] == "system")
        if re.search(r"Role key:\s*" + role + r"\b", system):
            out.append(
                "\n".join(m["content"] for m in c["messages"] if m["role"] == "user")
            )
    return out


def test_each_role_reads_only_its_subscriptions(tmp_path, monkeypatch):
    llm = MockLLM()
    pipe = _make_pipeline(tmp_path, monkeypatch, llm)
    run = pipe.start("تطبيق عادات بسيط")
    assert run.status == "done"

    architect = _role_users(llm, "architect")[0]
    assert "PRODUCT BRIEF" in architect and "SPRINT BACKLOG" in architect
    assert "RESEARCH NOTE" not in architect

    dev = _role_users(llm, "dev")[0]
    assert "TECHNICAL DESIGN" in dev and "SPRINT BACKLOG" in dev
    assert "RESEARCH NOTE" not in dev and "PRODUCT BRIEF" not in dev

    reviewer = _role_users(llm, "reviewer")[0]
    assert "TECHNICAL DESIGN" in reviewer and "IMPLEMENTATION" in reviewer
    assert "RESEARCH NOTE" not in reviewer and "SPRINT BACKLOG" not in reviewer

    qa = _role_users(llm, "qa")[0]
    assert "TECHNICAL DESIGN" in qa and "IMPLEMENTATION" in qa
    assert "CODE REVIEW" not in qa

    # the reporter still summarizes the whole run
    reporter = _role_users(llm, "reporter")[0]
    for label in ("RESEARCH NOTE", "PRODUCT BRIEF", "SPRINT BACKLOG",
                  "TECHNICAL DESIGN", "IMPLEMENTATION", "CODE REVIEW",
                  "QA RESULT"):
        assert label in reporter, label


def test_prompts_shrink_for_scoped_roles(tmp_path, monkeypatch):
    """Scoped stages see strictly less than the unscoped run did."""
    llm = MockLLM()
    pipe = _make_pipeline(tmp_path, monkeypatch, llm)
    run = pipe.start("تطبيق عادات بسيط")
    assert run.status == "done"
    reviewer = _role_users(llm, "reviewer")[0]
    # pre-subscription the reviewer also received research + product + sprint
    assert "CLIENT IDEA" in reviewer  # the idea itself always stays
    assert len(reviewer) < 2500  # design + code only on a small mock run
