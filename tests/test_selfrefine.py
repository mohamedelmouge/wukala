"""M56: Self-Refine on the build output (Madaan et al., arXiv:2303.17651).

The dev critiques its own just-written code, then rewrites the complete
implementation fixing every point found. The critique is kept in
05e-build-selfrefine.md. Default on for single-dev and dev-team builds;
skipped while candidate competition is on; pipeline.self_refine: false
opts out.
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


def _critique_calls(llm):
    return [
        c
        for c in llm.calls
        if any(
            m["role"] == "user" and "SELF-CRITIQUE (Self-Refine)" in m["content"]
            for m in c["messages"]
        )
    ]


def _refine_responder(system, messages):
    user_text = "\n".join(m["content"] for m in messages if m["role"] == "user")
    if re.search(r"Role key:\s*dev\b", system):
        if "SELF-CRITIQUE (Self-Refine)" in user_text:
            return "main.py imports helper.py which was never written."
        if "Rewrite the COMPLETE implementation" in user_text:
            return (
                "Here is the FIXED implementation (v2).\n\n"
                "```path:helper.py\nX = 1\n```\n\n"
                "```path:main.py\nimport helper\nprint('v2 fixed')\n```\n"
            )
        return "Here is the implementation (v1).\n\n```path:main.py\nimport helper\n```\n"
    return MockLLM._default_response(system, messages)


def test_self_refine_runs_by_default(tmp_path, monkeypatch):
    llm = MockLLM(_refine_responder)
    pipe = make_pipeline(tmp_path, monkeypatch, llm)
    state = pipe.start("تطبيق عادات بسيط")
    assert state.status == "done"
    # one critique + one rewrite happened
    assert len(_critique_calls(llm)) == 1
    # the REFINED build is the stage artifact, not the first shot
    build = (state.dir / "05-build-log.md").read_text(encoding="utf-8")
    assert "v2 fixed" in build and "(v1)" not in build
    # the critique trail is auditable
    trail = (state.dir / "05e-build-selfrefine.md").read_text(encoding="utf-8")
    assert "never written" in trail
    log = (state.dir / "00-activity.log").read_text(encoding="utf-8")
    assert "self-refine" in log


def test_self_refine_can_be_disabled(tmp_path, monkeypatch):
    llm = MockLLM()
    pipe = make_pipeline(
        tmp_path, monkeypatch, llm, {"pipeline": {"self_refine": False}}
    )
    state = pipe.start("تطبيق عادات بسيط")
    assert state.status == "done"
    assert not (state.dir / "05e-build-selfrefine.md").exists()
    assert _critique_calls(llm) == []


def test_self_refine_skipped_during_competition(tmp_path, monkeypatch):
    llm = MockLLM()
    pipe = make_pipeline(
        tmp_path, monkeypatch, llm, {"pipeline": {"candidates": 2}}
    )
    state = pipe.start("تطبيق عادات بسيط")
    assert state.status == "done"
    # competition is its own quality mechanism; no self-refine on top
    assert _critique_calls(llm) == []
    assert not (state.dir / "05e-build-selfrefine.md").exists()


"""M77: Self-Refine's stopping criterion - a critique that finds no
problems must not trigger a pointless rewrite (Madaan et al.,
arXiv:2303.17651). Guided critique (CRITIQUE_SCHEMA) lets a small model
say "nothing found" reliably; prose fallback keeps the classic
always-rewrite behavior."""


def _rewrite_calls(llm):
    return [
        c
        for c in llm.calls
        if any(
            m["role"] == "user" and "Your self-critique found:" in m["content"]
            for m in c["messages"]
        )
    ]


def _clean_responder(system, messages):
    user_text = "\n".join(m["content"] for m in messages if m["role"] == "user")
    if re.search(r"Role key:\s*dev\b", system):
        if "SELF-CRITIQUE (Self-Refine)" in user_text:
            return '{"problems_found": false, "critique": ""}'
        if "Rewrite the COMPLETE implementation" in user_text:
            return "SHOULD NOT BE CALLED\n\n```path:main.py\nX = 2\n```\n"
        return "Here is the implementation.\n\n```path:main.py\nX = 1\n```\n"
    return MockLLM._default_response(system, messages)


def test_clean_critique_skips_the_rewrite(tmp_path, monkeypatch):
    llm = MockLLM(_clean_responder)
    pipe = make_pipeline(tmp_path, monkeypatch, llm)
    state = pipe.start("تطبيق عادات بسيط")
    assert state.status == "done"
    assert len(_critique_calls(llm)) == 1
    assert not _rewrite_calls(llm)  # the rewrite never ran
    # the original build is untouched
    main = (state.dir / "deliverable" / "main.py").read_text(encoding="utf-8")
    assert "X = 1" in main
    doc = (state.dir / "05e-build-selfrefine.md").read_text(encoding="utf-8")
    assert "rewrite call was skipped" in doc
    log = (state.dir / "00-activity.log").read_text(encoding="utf-8")
    assert "وفّرنا نداء إعادة الكتابة" in log


def test_guided_critique_with_problems_still_rewrites(tmp_path, monkeypatch):
    def responder(system, messages):
        user_text = "\n".join(m["content"] for m in messages if m["role"] == "user")
        if re.search(r"Role key:\s*dev\b", system):
            if "SELF-CRITIQUE (Self-Refine)" in user_text:
                return '{"problems_found": true, "critique": "main.py is empty."}'
            if "Rewrite the COMPLETE implementation" in user_text:
                return "FIXED.\n\n```path:main.py\nX = 2\n```\n"
            return "Here is the implementation.\n\n```path:main.py\nX = 1\n```\n"
        return MockLLM._default_response(system, messages)

    llm = MockLLM(responder)
    pipe = make_pipeline(tmp_path, monkeypatch, llm)
    state = pipe.start("تطبيق عادات بسيط")
    assert state.status == "done"
    assert len(_rewrite_calls(llm)) == 1
    main = (state.dir / "deliverable" / "main.py").read_text(encoding="utf-8")
    assert "X = 2" in main
    # the guided critique text is what the rewrite was fed
    doc = (state.dir / "05e-build-selfrefine.md").read_text(encoding="utf-8")
    assert "main.py is empty." in doc


def test_prose_critique_keeps_classic_rewrite(tmp_path, monkeypatch):
    # older servers without response_format answer in prose: the pipeline
    # cannot know whether problems were found, so it must still rewrite
    llm = MockLLM(_refine_responder)
    pipe = make_pipeline(tmp_path, monkeypatch, llm)
    state = pipe.start("تطبيق عادات بسيط")
    assert state.status == "done"
    assert len(_rewrite_calls(llm)) == 1
