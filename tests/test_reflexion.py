"""M51: Reflexion memory (Shinn et al., arXiv:2303.11366).

After a failed attempt (review rejection, static-gate errors, failing
tests) the team verbalizes short lessons into 05c-reflections.md. Every
later build attempt reads ALL accumulated lessons, so the same mistake is
not made twice. Distinct from M45's static gate (execution-free error
feedback): this is cross-attempt, cross-signal episodic memory.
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


def _flaky_reviewer(llm_holder):
    """First review DRAFT rejects, later drafts approve; reflections answered.

    With CoVe (M54) a review round is draft + verification sub-calls; only
    the draft call decides the round, so count draft calls only."""
    def responder(system, messages):
        user_text = "\n".join(m["content"] for m in messages if m["role"] == "user")
        if "SELF-REFLECTION REQUEST" in user_text:
            return "- models.py imports Store from store.py but never defines it\n- keep function names identical to the design"
        # with CoVe (M54) the REVISED review is the verdict that gates the
        # round, so reject/approve on the revise call, one per round
        is_revise = (
            re.search(r"Role key:\s*reviewer\b", system)
            and "VERIFICATION RESULTS" in user_text
        )
        if is_revise:
            # verdict voting (M57) with ESC early-stopping (M74,
            # arXiv:2401.10480): two agreeing samples end a round, so a
            # round is 2 revise calls; reject the whole first round,
            # approve everything after
            llm_holder["reviews"] = llm_holder.get("reviews", 0) + 1
            if llm_holder["reviews"] <= 2:
                return "Problems found.\n\nVerdict: CHANGES REQUESTED"
            return "Looks good.\n\nVerdict: APPROVED"
        return MockLLM._default_response(system, messages)
    return responder


def _dev_calls(llm):
    out = []
    for c in llm.calls:
        system = next(m["content"] for m in c["messages"] if m["role"] == "system")
        if re.search(r"Role key:\s*dev\b", system) and not any(
            "SELF-REFLECTION REQUEST" in m["content"]
            for m in c["messages"]
        ):
            user_text = "\n".join(
                m["content"] for m in c["messages"] if m["role"] == "user"
            )
            out.append(user_text)
    return out


def test_lessons_flow_into_rebuild_after_rejection(tmp_path, monkeypatch):
    holder = {}
    llm = MockLLM(_flaky_reviewer(holder))
    # self-refine (M56) would multiply the dev calls this test counts
    pipe = make_pipeline(
        tmp_path, monkeypatch, llm, {"pipeline": {"self_refine": False}}
    )
    state = pipe.start("تطبيق عادات بسيط")
    assert state.status == "done"
    assert holder["reviews"] == 4  # 2 votes per round after ESC early stop (M74)

    # the reflection memory landed on disk with the lesson
    refl = (state.dir / "05c-reflections.md").read_text(encoding="utf-8")
    assert "المراجعة" in refl
    assert "never defines it" in refl

    # the SECOND build attempt carried the lessons; the first did not
    dev_calls = _dev_calls(llm)
    assert len(dev_calls) == 2
    assert "LESSONS FROM YOUR TEAM'S PREVIOUS FAILED ATTEMPTS" not in dev_calls[0]
    assert "LESSONS FROM YOUR TEAM'S PREVIOUS FAILED ATTEMPTS" in dev_calls[1]
    assert "never defines it" in dev_calls[1]

    # exactly one reflection call happened (no cost on the happy path)
    reflections = [
        c for c in llm.calls
        if any("SELF-REFLECTION REQUEST" in m["content"] for m in c["messages"])
    ]
    assert len(reflections) == 1
    log = (state.dir / "00-activity.log").read_text(encoding="utf-8")
    assert "تأمل ذاتي" in log


def test_happy_path_pays_nothing(tmp_path, monkeypatch):
    llm = MockLLM()
    pipe = make_pipeline(tmp_path, monkeypatch, llm)
    state = pipe.start("تطبيق عادات بسيط")
    assert state.status == "done"
    assert not (state.dir / "05c-reflections.md").exists()
    assert not any(
        "SELF-REFLECTION REQUEST" in m["content"]
        for c in llm.calls
        for m in c["messages"]
    )
    dev_calls = _dev_calls(llm)
    assert dev_calls
    assert all(
        "LESSONS FROM YOUR TEAM'S PREVIOUS FAILED ATTEMPTS" not in call
        for call in dev_calls
    )


def test_gate_errors_also_reflect(tmp_path, monkeypatch):
    """Static-gate failures (M45) feed the same reflection memory."""
    builds = []

    def responder(system, messages):
        user_text = "\n".join(m["content"] for m in messages if m["role"] == "user")
        if "SELF-REFLECTION REQUEST" in user_text:
            return "- store.py imports a module that does not exist; define it locally"
        if re.search(r"Role key:\s*dev\b", system):
            # always write a broken sibling import: the gate flags it, the
            # fix round repeats it (mock cannot learn), and the run fails
            # after max fix rounds - which is what we assert on. The code
            # evolves cosmetically per round so the fix-loop stabilizer
            # (M73) stays out of this test's way.
            builds.append(1)
            return (
                "```path:store.py\nclass HabitStore:\n    pass\n```\n"
                "```path:cli.py\nfrom store import Missing\n"
                f"print(Missing)  # fix round {len(builds)}\n```"
            )
        return MockLLM._default_response(system, messages)

    llm = MockLLM(responder)
    pipe = make_pipeline(tmp_path, monkeypatch, llm)
    state = pipe.start("تطبيق عادات")
    assert state.status == "failed"  # mock never fixes the import
    refl = (state.dir / "05c-reflections.md").read_text(encoding="utf-8")
    assert "البوابة الساكنة" in refl
    assert "does not exist" in refl
    # one reflection per fix round
    assert refl.count("SELF") == 0  # prompts never leak into the memory
    assert refl.count("## ") >= 1
