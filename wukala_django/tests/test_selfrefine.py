"""Self-Refine on the build output (05e), ported.

The dev critiques its own just-written code, then rewrites the complete
implementation fixing every point found (Madaan et al., arXiv:2303.17651).
The critique is kept in 05e-build-selfrefine.md. A guided critique that
finds nothing skips the rewrite call; prose from an older server keeps the
classic always-rewrite behavior. `pipeline.self_refine: false` opts out.
"""
import json
import re

import pytest

from wk_core.config import load_config
from wk_core.llm import MockLLM
from wk_runs.engine import Pipeline


def make_pipeline(tmp_path, llm, cfg_data=None):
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


def _rewrite_calls(llm):
    return [
        c
        for c in llm.calls
        if any(m["role"] == "user" and "Your self-critique found:" in m["content"] for m in c["messages"])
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


def _clean_responder(system, messages):
    user_text = "\n".join(m["content"] for m in messages if m["role"] == "user")
    if re.search(r"Role key:\s*dev\b", system):
        if "SELF-CRITIQUE (Self-Refine)" in user_text:
            return '{"problems_found": false, "critique": ""}'
        if "Rewrite the COMPLETE implementation" in user_text:
            return "SHOULD NOT BE CALLED\n\n```path:main.py\nX = 2\n```\n"
        return "Here is the implementation.\n\n```path:main.py\nX = 1\n```\n"
    return MockLLM._default_response(system, messages)


def test_self_refine_runs_by_default(tmp_path, db):
    llm = MockLLM(_refine_responder)
    run = make_pipeline(tmp_path, llm).start("تطبيق عادات بسيط")
    assert run.status == "done"
    assert len(_critique_calls(llm)) == 1
    build = (run.dir / "05-build-log.md").read_text(encoding="utf-8")
    assert "v2 fixed" in build and "(v1)" not in build
    trail = (run.dir / "05e-build-selfrefine.md").read_text(encoding="utf-8")
    assert "never written" in trail
    log = (run.dir / "00-activity.log").read_text(encoding="utf-8")
    assert "self-refine" in log


def test_self_refine_can_be_disabled(tmp_path, db):
    llm = MockLLM()
    run = make_pipeline(tmp_path, llm, {"pipeline": {"self_refine": False}}).start(
        "تطبيق عادات بسيط"
    )
    assert run.status == "done"
    assert not (run.dir / "05e-build-selfrefine.md").exists()
    assert _critique_calls(llm) == []


@pytest.mark.skip(reason="candidate competition (pipeline.candidates) is not ported yet")
def test_self_refine_skipped_during_competition(tmp_path, db):
    llm = MockLLM()
    run = make_pipeline(tmp_path, llm, {"pipeline": {"candidates": 2}}).start(
        "تطبيق عادات بسيط"
    )
    assert run.status == "done"
    assert _critique_calls(llm) == []
    assert not (run.dir / "05e-build-selfrefine.md").exists()


def test_clean_critique_skips_the_rewrite(tmp_path, db):
    llm = MockLLM(_clean_responder)
    run = make_pipeline(tmp_path, llm).start("تطبيق عادات بسيط")
    assert run.status == "done"
    assert len(_critique_calls(llm)) == 1
    assert not _rewrite_calls(llm)  # the rewrite never ran
    main = (run.dir / "deliverable" / "main.py").read_text(encoding="utf-8")
    assert "X = 1" in main
    doc = (run.dir / "05e-build-selfrefine.md").read_text(encoding="utf-8")
    assert "rewrite call was skipped" in doc
    log = (run.dir / "00-activity.log").read_text(encoding="utf-8")
    assert "وفّرنا نداء إعادة الكتابة" in log


def test_guided_critique_with_problems_still_rewrites(tmp_path, db):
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
    run = make_pipeline(tmp_path, llm).start("تطبيق عادات بسيط")
    assert run.status == "done"
    assert len(_rewrite_calls(llm)) == 1
    main = (run.dir / "deliverable" / "main.py").read_text(encoding="utf-8")
    assert "X = 2" in main
    doc = (run.dir / "05e-build-selfrefine.md").read_text(encoding="utf-8")
    assert "main.py is empty." in doc


def test_prose_critique_keeps_classic_rewrite(tmp_path, db):
    # older servers without response_format answer in prose: the pipeline
    # cannot know whether problems were found, so it must still rewrite
    llm = MockLLM(_refine_responder)
    run = make_pipeline(tmp_path, llm).start("تطبيق عادات بسيط")
    assert run.status == "done"
    assert len(_rewrite_calls(llm)) == 1
