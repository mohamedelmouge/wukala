"""Chain-of-Verification review (06a), ported (Dhuliawala et al.,
arXiv:2309.11495 - M54).

The reviewer drafts its review, plans factual verification questions about
its own claims, answers them strictly from the code, then writes the final
corrected review - the verified verdict, not the draft, gates the build.
Default on; pipeline.review_verification: false opts out.
"""
import json
import re

from wk_core.config import load_config
from wk_core.llm import MockLLM
from wk_runs.engine import Pipeline


def make_pipeline(tmp_path, llm, cfg_data=None):
    cfg_file = tmp_path / "c.json"
    cfg_file.write_text(json.dumps(cfg_data or {}))
    return Pipeline(load_config(cfg_file), llm, runs_root=tmp_path / "runs")


def _cove_responder(system, messages):
    user_text = "\n".join(m["content"] for m in messages if m["role"] == "user")
    if re.search(r"Role key:\s*reviewer\b", system):
        if "VERIFICATION PLANNING" in user_text:
            return "Q: Does main.py import a missing helper?\nQ: Do tests cover main?"
        if "Answer each question below" in user_text:
            return (
                "Q: Does main.py import a missing helper? NO - the code is "
                "self-contained.\nQ: Do tests cover main? YES."
            )
        if "VERIFICATION RESULTS" in user_text:
            return "Corrected review after verification.\n\nVerdict: APPROVED"
        # draft: makes a FALSE claim the verification will disprove
        return "main.py imports a missing helper - broken.\n\nVerdict: CHANGES REQUESTED"
    return MockLLM._default_response(system, messages)


def _reviewer_calls(llm):
    return [
        c
        for c in llm.calls
        if re.search(
            r"Role key:\s*reviewer\b",
            next(m["content"] for m in c["messages"] if m["role"] == "system"),
        )
        and "PRODUCT FIT CHECK"
        not in "\n".join(m["content"] for m in c["messages"] if m["role"] == "user")
        and "IMPROVEMENT PROPOSALS"
        not in "\n".join(m["content"] for m in c["messages"] if m["role"] == "user")
    ]


def test_verification_overrides_a_wrong_draft(tmp_path, db):
    llm = MockLLM(_cove_responder)
    run = make_pipeline(tmp_path, llm).start("تطبيق عادات بسيط")
    # draft wrongly rejected, verification corrected it -> run proceeds
    assert run.status == "done"
    # draft, plan, answers, then verdict votes (M57): 2 not 3, because ESC
    # (M74, arXiv:2401.10480) stops sampling once two votes agree
    assert len(_reviewer_calls(llm)) == 5

    # the VERIFIED review is the stage artifact, not the draft
    review = (run.dir / "06-review.md").read_text(encoding="utf-8")
    assert "Corrected review after verification" in review
    # the whole Q&A trail is auditable
    trail = (run.dir / "06a-review-verification.md").read_text(encoding="utf-8")
    assert "missing helper" in trail and "NO" in trail
    assert "Draft review" in trail and "Verification questions" in trail
    log = (run.dir / "00-activity.log").read_text(encoding="utf-8")
    assert "chain-of-verification" in log


def test_cove_can_be_disabled(tmp_path, db):
    llm = MockLLM()
    run = make_pipeline(tmp_path, llm, {"pipeline": {"review_verification": False}}).start(
        "تطبيق عادات بسيط"
    )
    assert run.status == "done"
    assert len(_reviewer_calls(llm)) == 1
    assert not (run.dir / "06a-review-verification.md").exists()
