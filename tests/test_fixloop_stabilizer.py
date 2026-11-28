"""M73: fix-loop stabilizer ("If It's Not Buggy, Don't Fix It",
Wang-Lin, Isopoussu & Mahon, arXiv:2609.10123).

LLMs in iterative fix loops claim bugs in bug-free code and reach
pseudo-bug-fixing cycles where the same change is added and removed
ad infinitum. The stabilizer fingerprints every build's files; two
identical consecutive builds, or a build equal to the one two rounds
ago, means the remaining rounds cannot converge - so the run fails
fast with the reason named, instead of burning to the round cap.
Fail-fast only: the review verdict is never weakened.
"""
import json
import re

from wukala.config import load_config
from wukala.llm import MockLLM
from wukala.pipeline import Pipeline

BUILD_A = (
    "```path:app.py\n"
    "def main():\n"
    "    print('a')\n"
    "```\n"
)
BUILD_B = (
    "```path:app.py\n"
    "def main():\n"
    "    print('b')\n"
    "```\n"
)


def make_pipeline(tmp_path, monkeypatch, llm):
    monkeypatch.delenv("WUKALA_MODEL", raising=False)
    monkeypatch.delenv("WUKALA_BASE_URL", raising=False)
    monkeypatch.chdir(tmp_path)
    cfg_file = tmp_path / "c.json"
    cfg_file.write_text(json.dumps({}))
    return Pipeline(load_config(cfg_file), llm, runs_root=tmp_path / "runs")


LESSON = "- keep functions small and defined before use"


def _scripted_dev(tmp_path, mode):
    """Build content keyed on real pipeline state, not call counting:
    the deliverable on disk holds the previous build's code, so
    "constant" re-emits BUILD_A and "alternate" emits the opposite of
    what is on disk. Every dev-role call in a round returns the same
    item, so hook revisions cannot scramble the sequence."""
    reviews = []

    def responder(system, messages):
        user = "\n".join(m["content"] for m in messages if m["role"] == "user")
        if "Role key: reviewer" in system:
            if mode == "converge" and "VERIFICATION RESULTS" in user:
                # verdict voting (M57): 3 revise calls per round; reject
                # the whole first round, approve the second
                reviews.append(1)
                if len(reviews) <= 3:
                    return "Found a bug.\n\nVerdict: CHANGES REQUESTED: fix it"
                return "Looks good.\n\nVerdict: APPROVED"
            return "Still broken.\n\nVerdict: CHANGES REQUESTED: nope"
        if re.search(r"Role key:\s*dev\b", system):
            if "SELF-REFLECTION REQUEST" in user:
                return LESSON
            if mode == "constant":
                return BUILD_A
            apps = list((tmp_path / "runs").glob("*/deliverable/app.py"))
            last = apps[0].read_text(encoding="utf-8") if apps else ""
            return BUILD_B if "print('a')" in last else BUILD_A
        return MockLLM._default_response(system, messages)

    return responder


def test_fingerprint_ignores_prose_and_file_order():
    one = "Intro words.\n```path:a.py\nx = 1\n```\n```path:b.py\ny = 2\n```\n"
    two = "Different prose.\n```path:b.py\ny = 2\n```\n```path:a.py\nx = 1\n```\n"
    assert Pipeline._build_fingerprint(one) == Pipeline._build_fingerprint(two)


def test_fingerprint_changes_with_code():
    assert Pipeline._build_fingerprint(BUILD_A) != Pipeline._build_fingerprint(
        BUILD_B
    )


def test_stuck_rules():
    stuck = Pipeline._fix_loop_stuck
    assert stuck([]) is None
    assert stuck(["a"]) is None
    assert stuck(["a", "b"]) is None
    assert stuck(["a", "a"]) == "identical"
    assert stuck(["a", "b", "c"]) is None
    assert stuck(["a", "b", "a"]) == "oscillating"
    assert stuck(["a", "b", "b"]) == "identical"  # consecutive wins first
    assert stuck(["a", "b", "c", "a"]) is None  # three rounds apart is fine


def test_identical_rebuilds_fail_fast(tmp_path, monkeypatch):
    llm = MockLLM(_scripted_dev(tmp_path, "constant"))
    pipe = make_pipeline(tmp_path, monkeypatch, llm)
    state = pipe.start("تطبيق مصاريف")
    assert state.status == "failed"
    # the round cap would have burned an initial build + 2 review rounds
    assert state.stages["build"].attempts == 2
    log = (state.dir / "00-activity.log").read_text(encoding="utf-8")
    assert "حلقة الإصلاح بتلف في مكانها" in log
    report = (state.dir / "05l-fix-loop.md").read_text(encoding="utf-8")
    assert "Stopped: identical" in report


def test_oscillating_builds_fail_fast(tmp_path, monkeypatch):
    llm = MockLLM(_scripted_dev(tmp_path, "alternate"))
    pipe = make_pipeline(tmp_path, monkeypatch, llm)
    state = pipe.start("تطبيق مصاريف")
    assert state.status == "failed"
    assert state.stages["build"].attempts == 3
    report = (state.dir / "05l-fix-loop.md").read_text(encoding="utf-8")
    assert "Stopped: oscillating" in report


def test_converging_loop_is_untouched(tmp_path, monkeypatch):
    llm = MockLLM(_scripted_dev(tmp_path, "converge"))
    pipe = make_pipeline(tmp_path, monkeypatch, llm)
    state = pipe.start("تطبيق مصاريف")
    assert state.status == "done"
    assert state.stages["build"].attempts == 2
    assert not (state.dir / "05l-fix-loop.md").exists()
