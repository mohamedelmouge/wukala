"""M40: structured stage-output validation with corrective retry.

Technique: Reflexion (Shinn et al. 2023, arXiv:2303.11366) - stage outputs
are checked against structural criteria, failures are fed back as
corrective natural-language feedback, and the stage retries (bounded).
"""
import json

import pytest

from wukala.config import load_config
from wukala.llm import MockLLM
from wukala.pipeline import Pipeline
from wukala.validate import validate_stage_output


def make_pipeline(tmp_path, monkeypatch, llm, cfg_data):
    monkeypatch.delenv("WUKALA_MODEL", raising=False)
    monkeypatch.delenv("WUKALA_BASE_URL", raising=False)
    monkeypatch.chdir(tmp_path)
    cfg_file = tmp_path / "c.json"
    cfg_file.write_text(json.dumps(cfg_data))
    return Pipeline(load_config(cfg_file), llm, runs_root=tmp_path / "runs")


class FlakyReviewerMock(MockLLM):
    """First reviewer output has no Verdict line; later ones do."""

    def __init__(self, always_bad=False):
        super().__init__()
        self.review_calls = 0
        self.saw_corrective = False
        self.always_bad = always_bad

    def chat(self, model, messages, **kwargs):
        system = messages[0]["content"]
        user = "\n".join(m["content"] for m in messages if m["role"] == "user")
        # M101's product-fit call is also reviewer-role; it is not a review
        if "Role key: reviewer." in system and "PRODUCT FIT CHECK" not in user and "IMPROVEMENT PROPOSALS" not in user:
            self.review_calls += 1
            if "failed these validation checks" in user:
                self.saw_corrective = True
            super().chat(model, messages, **kwargs)  # record the call
            if self.always_bad or self.review_calls == 1:
                return "Some unstructured thoughts about the code, no verdict."
            return "Review notes: clean structure, good tests.\nVerdict: APPROVED"
        return super().chat(model, messages, **kwargs)


def test_corrective_retry_fixes_bad_review(tmp_path, monkeypatch):
    llm = FlakyReviewerMock()
    # CoVe off: the corrective-retry path under test is the single-call
    # review pipeline (with CoVe on, the draft is not the validated output)
    pipe = make_pipeline(
        tmp_path, monkeypatch, llm, {"pipeline": {"review_verification": False}}
    )
    state = pipe.start("تطبيق ملاحظات")
    assert state.status == "done"
    assert llm.review_calls == 2  # one bad + one corrected
    assert llm.saw_corrective
    rec = state.stages["review"]
    assert rec.validation_retries == 1
    assert rec.validation_failures == []  # final output passed
    log = (state.dir / "00-activity.log").read_text(encoding="utf-8")
    assert "محاولة تصحيحية" in log


class AlwaysBareDevMock(MockLLM):
    """Dev never produces file blocks, no matter the corrective feedback."""

    def __init__(self):
        super().__init__()
        self.dev_calls = 0

    def chat(self, model, messages, **kwargs):
        system = messages[0]["content"]
        if "Role key: dev." in system and "JUDGE" not in system:
            self.dev_calls += 1
            super().chat(model, messages, **kwargs)  # record
            return "I would write some code here, roughly like this..."
        return super().chat(model, messages, **kwargs)


def test_bounded_retries_then_proceed_recorded(tmp_path, monkeypatch):
    llm = AlwaysBareDevMock()
    pipe = make_pipeline(
        tmp_path, monkeypatch, llm,
        {"pipeline": {"validate_retries": 2, "static_gate": False, "self_refine": False}},
    
    )
    state = pipe.start("تطبيق ملاحظات")
    assert state.status == "done"  # pipeline does not die on a stubborn stage
    assert llm.dev_calls == 3  # original + 2 bounded retries
    rec = state.stages["build"]
    assert rec.validation_retries == 2
    assert rec.validation_failures  # remaining failures recorded, not hidden
    log = (state.dir / "00-activity.log").read_text(encoding="utf-8")
    assert "المحاولات التصحيحية خلصت" in log


class BareDevMock(MockLLM):
    """Dev returns prose without any path: file block until corrected."""

    def __init__(self):
        super().__init__()
        self.dev_calls = 0

    def chat(self, model, messages, **kwargs):
        system = messages[0]["content"]
        if (
            "Role key: dev." in system
            and "FILE PLAN REQUEST" not in system
            and "JUDGE" not in system
        ):
            self.dev_calls += 1
            super().chat(model, messages, **kwargs)  # record
            if self.dev_calls == 1:
                return "I would write some code here, roughly like this..."
            return "```path:main.py\nprint('fixed')\n```"
        return super().chat(model, messages, **kwargs)


def test_build_without_files_gets_retried(tmp_path, monkeypatch):
    llm = BareDevMock()
    pipe = make_pipeline(
        tmp_path, monkeypatch, llm, {"pipeline": {"self_refine": False}}
    )
    state = pipe.start("تطبيق ملاحظات")
    assert state.status == "done"
    assert llm.dev_calls == 2
    assert (state.dir / "deliverable" / "main.py").read_text() == "print('fixed')\n"


def test_validation_can_be_disabled(tmp_path, monkeypatch):
    llm = AlwaysBareDevMock()
    pipe = make_pipeline(
        tmp_path, monkeypatch, llm,
        {"pipeline": {"validate_outputs": False, "static_gate": False, "self_refine": False}},
    
    )
    state = pipe.start("تطبيق ملاحظات")
    assert state.status == "done"
    assert llm.dev_calls == 1  # no retries at all
    assert state.stages["build"].validation_retries == 0


def test_validate_stage_output_unit():
    assert validate_stage_output("review", "Verdict: APPROVED") == []
    assert validate_stage_output("review", "no verdict") != []
    assert validate_stage_output("qa", "```path:t.py\nx=1\n```\nVerdict: PASS") == []
    assert validate_stage_output("qa", "```path:t.py\nx=1\n```") != []
    assert validate_stage_output("build", "just prose") != []
    assert validate_stage_output("build", "```path:m.py\nx=1\n```") == []
    assert validate_stage_output("research", "x" * 60) == []
    assert validate_stage_output("research", "short") != []
    assert validate_stage_output("product", "I'm sorry, I cannot do that.") != []
    assert validate_stage_output("delivery", "no readme block") != []


def test_product_story_gate():
    from wukala.validate import validate_stage_output

    good = (
        "Brief: x\n"
        "1. As a student, I want to add an expense so that I track money.\n"
        "   - when I add it, then it is listed\n   - when I delete it, then it is gone\n"
    )
    assert validate_stage_output("product", good) == []
    no_benefit = good.replace(" so that I track money", "")
    assert any("so that" in f for f in validate_stage_output("product", no_benefit))
    few = (
        "Brief: x\n1. As a student, I want a so that b.\n2. As a user, I want c so that d.\n"
        "   - when a, then b\n"
    )
    assert any("معايير القبول" in f for f in validate_stage_output("product", few))
    arabic = "ملخص المنتج: تطبيق مصاريف للطلبة، بيسجل المصروفات ويعرض الإجمالي الشهري بشكل واضح."
    assert validate_stage_output("product", arabic) == []


class RepairBreaksReviewerMock(MockLLM):
    """First review has no verdict; the corrective retry raises an LLMError
    (timeout on a small model)."""

    def __init__(self, mode):
        super().__init__()
        self.mode = mode

    def chat(self, model, messages, **kwargs):
        from wukala.llm import LLMError

        system = messages[0]["content"]
        user = "\n".join(m["content"] for m in messages if m["role"] == "user")
        if (
            "Role key: reviewer." in system
            and "PRODUCT FIT CHECK" not in user
            and "IMPROVEMENT PROPOSALS" not in user
        ):
            if "failed these validation checks" in user:
                if self.mode == "error":
                    raise LLMError("timeout")
                return "I'm sorry, I cannot"  # worse: apology and too short
            return "Notes about the code with no verdict line at all, long enough to count as a real review of it."
        return super().chat(model, messages, **kwargs)


@pytest.mark.parametrize("mode", ["error", "worse"])
def test_failed_or_worse_repair_keeps_the_usable_output(tmp_path, monkeypatch, mode):
    pipe = make_pipeline(
        tmp_path, monkeypatch, RepairBreaksReviewerMock(mode),
        {"pipeline": {"review_verification": False, "max_review_rounds": 0}},
    )
    state = pipe.start("تطبيق ملاحظات")
    review = (state.dir / "06-review.md").read_text(encoding="utf-8")
    assert "Notes about the code" in review
    assert "sorry" not in review


def test_review_verdict_accepts_underscore_like_the_parser():
    # M141: parse_guided_verdict normalizes CHANGES_REQUESTED; validation
    # must not reject what the parser accepts (a wasted bounded retry).
    from wukala.validate import validate_stage_output

    out = "مراجعة كاملة للكود.\nVerdict: CHANGES_REQUESTED\n- ملاحظة"
    assert not any("Verdict" in f for f in validate_stage_output("review", out))
