"""Self-consistency voting on the review verdict (06b), ported (Wang et al.,
arXiv:2203.11171 - M57).

The CoVe revise step (the verdict that gates the build) is sampled N times
at a higher temperature and the MAJORITY verdict wins, so one noisy sample
cannot flip a run from approve to reject. The tally and every sample are
kept in 06b-verdict-votes.md. Default 3 votes; pipeline.verdict_votes: 1
restores the single revise call.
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


def _build_attempts(run):
    return next(s.attempts for s in run.stages.all() if s.key == "build")


def _revise_calls(llm):
    return [
        c
        for c in llm.calls
        if any(
            m["role"] == "user" and "VERIFICATION RESULTS" in m["content"]
            for m in c["messages"]
        )
    ]


def _flaky_revise_responder(verdicts):
    """Return each verdict from the list on successive revise calls."""
    it = iter(verdicts)

    def responder(system, messages):
        user_text = "\n".join(m["content"] for m in messages if m["role"] == "user")
        if re.search(r"Role key:\s*reviewer\b", system):
            if "VERIFICATION RESULTS" in user_text:
                verdict = next(it, "APPROVED")
                return f"Review after verification ({verdict}).\n\nVerdict: {verdict}"
        return MockLLM._default_response(system, messages)

    return responder


def test_majority_overrides_a_noisy_sample(tmp_path, db):
    # one noisy rejection among approvals must not gate the run
    llm = MockLLM(_flaky_revise_responder(["CHANGES REQUESTED", "APPROVED", "APPROVED"]))
    run = make_pipeline(tmp_path, llm).start("تطبيق عادات بسيط")
    assert run.status == "done"
    assert len(_revise_calls(llm)) == 3
    assert _build_attempts(run) == 1  # no spurious rebuild
    # an APPROVED sample is the stage artifact
    review = (run.dir / "06-review.md").read_text(encoding="utf-8")
    assert "Verdict: APPROVED" in review
    # the tally and every sample are auditable
    votes_doc = (run.dir / "06b-verdict-votes.md").read_text(encoding="utf-8")
    assert "APPROVED: 2" in votes_doc and "CHANGES REQUESTED: 1" in votes_doc
    assert "Sample 3" in votes_doc
    log = (run.dir / "00-activity.log").read_text(encoding="utf-8")
    assert "self-consistency" in log


def test_majority_rejection_sends_back_to_build(tmp_path, db):
    verdicts = ["APPROVED", "CHANGES REQUESTED", "CHANGES REQUESTED"] + ["APPROVED"] * 2
    llm = MockLLM(_flaky_revise_responder(verdicts))
    run = make_pipeline(tmp_path, llm).start("تطبيق عادات بسيط")
    assert run.status == "done"
    # round 1 majority rejected -> a second build attempt happened
    assert _build_attempts(run) == 2
    # round 1 splits (3 votes), round 2 agrees (ESC stops after 2)
    assert len(_revise_calls(llm)) == 5


def test_single_vote_restores_one_revise_call(tmp_path, db):
    llm = MockLLM()
    run = make_pipeline(tmp_path, llm, {"pipeline": {"verdict_votes": 1}}).start(
        "تطبيق عادات بسيط"
    )
    assert run.status == "done"
    assert len(_revise_calls(llm)) == 1
    assert not (run.dir / "06b-verdict-votes.md").exists()


def test_esc_stops_after_two_agreeing_samples(tmp_path, db):
    """M74: with the default 3 votes, two agreeing samples make the third
    provably irrelevant - it is skipped (ESC, Li et al.,
    arXiv:2401.10480), the winner is unchanged, and the artifact and
    activity log say so."""
    llm = MockLLM(_flaky_revise_responder(["APPROVED", "APPROVED", "APPROVED"]))
    run = make_pipeline(tmp_path, llm).start("تطبيق عادات بسيط")
    assert run.status == "done"
    assert len(_revise_calls(llm)) == 2  # the third call never happened
    review = (run.dir / "06-review.md").read_text(encoding="utf-8")
    assert "Verdict: APPROVED" in review
    votes_doc = (run.dir / "06b-verdict-votes.md").read_text(encoding="utf-8")
    assert "Early-stopping (ESC, arXiv:2401.10480)" in votes_doc
    assert "Sample 3" not in votes_doc
    log = (run.dir / "00-activity.log").read_text(encoding="utf-8")
    assert "إيقاف مبكر (ESC)" in log


def test_esc_still_samples_on_a_split(tmp_path, db):
    """A 1-1 split after two samples must take the third - ESC never
    changes the winner, it only skips provably irrelevant calls."""
    llm = MockLLM(_flaky_revise_responder(["CHANGES REQUESTED", "APPROVED", "APPROVED"]))
    run = make_pipeline(tmp_path, llm).start("تطبيق عادات بسيط")
    assert run.status == "done"
    assert len(_revise_calls(llm)) == 3
    votes_doc = (run.dir / "06b-verdict-votes.md").read_text(encoding="utf-8")
    assert "Early-stopping" not in votes_doc


def test_esc_scales_to_five_votes(tmp_path, db):
    """With 5 configured votes, three straight agreements decide the
    majority (3 > 2 remaining), saving two calls."""
    llm = MockLLM(_flaky_revise_responder(["APPROVED"] * 5))
    run = make_pipeline(tmp_path, llm, {"pipeline": {"verdict_votes": 5}}).start(
        "تطبيق عادات بسيط"
    )
    assert run.status == "done"
    assert len(_revise_calls(llm)) == 3
