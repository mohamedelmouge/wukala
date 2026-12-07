"""Tech-stack teams, #team tags and model fallback chains (ported from
tests/test_stacks.py with the same assertions).

Not ported yet, and listed in PORTING.md: the JSON-API tests (the Django
API lands with the web batch) and the parallel dev-team test (needs the
dev-team gate).
"""
import json
import re

import pytest

from wk_core.config import load_config
from wk_core.llm import LLMError, MockLLM
from wk_runs.engine import Pipeline
from wk_teams.stacks import (
    STACKS,
    detect_stack,
    extract_stack_tag,
    profile_for,
    valid_stack,
)


def make_pipeline(tmp_path, settings, llm=None, cfg_data=None):
    settings.WUKALA_RUNS_DIR = tmp_path / "runs"
    cfg_file = tmp_path / "c.json"
    if cfg_data:
        cfg_file.write_text(json.dumps(cfg_data))
    return Pipeline(load_config(cfg_file), llm or MockLLM(), runs_root=tmp_path / "runs")

# -- detection ---------------------------------------------------------------

@pytest.mark.parametrize(
    "idea,expected",
    [
        ("تطبيق جانجو لإدارة مدرسة", "django"),
        ("Django booking system", "django"),
        ("React dashboard for sales", "react"),
        ("لوحة ريأكت للتحليلات", "react"),
        ("متجر لارافيل", "laravel"),
        ("express api for orders", "node"),
        ("تطبيق موبايل للحجوزات", "flutter"),
        ("FastAPI service", "fastapi"),
        ("تطبيق لتتبع المصاريف اليومية", "python"),
    ],
)
def test_detect_stack(idea, expected):
    assert detect_stack(idea) == expected


# -- team tags ---------------------------------------------------------------

def test_tag_forces_team_and_leaves_idea_clean():
    key, cleaned = extract_stack_tag("سيستم حجوزات #django للملاعب")
    assert key == "django"
    assert "#" not in cleaned
    assert "حجوزات" in cleaned


def test_arabic_tag_alias():
    assert extract_stack_tag("لوحة #ريأكت")[0] == "react"
    assert extract_stack_tag("متجر #لارافيل")[0] == "laravel"


def test_unknown_tag_ignored():
    assert extract_stack_tag("فكرة #نادرة جداً") == ("", "فكرة #نادرة جداً")


def test_pipeline_tag_forces_stack(tmp_path, settings, db):
    pipe = make_pipeline(tmp_path, settings)
    state = pipe.start("سيستم حجوزات #django للملاعب")
    assert state.stack == "django"
    assert "#" not in state.idea
    build_system = next(
        c["messages"][0]["content"]
        for c in pipe.llm.calls
        if "Role key: dev" in c["messages"][0]["content"]
    )
    assert "STACK: Django" in build_system


def test_pipeline_auto_detect(tmp_path, settings, db):
    pipe = make_pipeline(tmp_path, settings)
    state = pipe.start("React dashboard for sales")
    assert state.stack == "react"


def test_pipeline_explicit_stack_beats_detection(tmp_path, settings, db):
    pipe = make_pipeline(tmp_path, settings)
    state = pipe.start("تطبيق جانجو بسيط", stack="flask")
    assert state.stack == "flask"


def test_pipeline_invalid_stack_rejected(tmp_path, settings, db):
    pipe = make_pipeline(tmp_path, settings)
    with pytest.raises(ValueError):
        pipe.start("فكرة", stack="cobol")


def test_stack_suffix_only_on_tech_roles(tmp_path, settings, db):
    pipe = make_pipeline(tmp_path, settings)
    state = pipe.start("موقع جانجو", stack="django")
    assert state.status == "done"
    by_role = {}
    for call in pipe.llm.calls:
        system = call["messages"][0]["content"]
        role = re.search(r"Role key: (\w+)", system).group(1)
        by_role.setdefault(role, system)
    assert "STACK: Django" in by_role["architect"]
    assert "STACK: Django" in by_role["qa"]
    assert "STACK: Django" not in by_role["po"]
    assert "STACK: Django" not in by_role["researcher"]


# -- fallback chains ---------------------------------------------------------

class FlakyLLM(MockLLM):
    def __init__(self, broken_model):
        super().__init__()
        self.broken_model = broken_model

    def chat(self, model, messages, **kwargs):
        if model == self.broken_model:
            raise LLMError(f"model {model} not pulled")
        return super().chat(model, messages, **kwargs)


def test_fallback_model_saves_the_run(tmp_path, settings, db):
    pipe = make_pipeline(
        tmp_path, settings, llm=FlakyLLM("qwen2.5-coder:1.5b"),
        cfg_data={"fallbacks": ["tiny-model"]},
    )
    state = pipe.start("تطبيق ملاحظات")
    assert state.status == "done"
    for rec in state.stages.all():
        assert rec.model == "tiny-model", rec.key
    log = (state.dir / "00-activity.log").read_text(encoding="utf-8")
    assert "tiny-model" in log


def test_role_specific_fallback_wins(tmp_path, settings, db):
    cfg = load_config(tmp_path / "x.json")
    cfg.raw["fallbacks"] = ["global-small"]
    cfg.raw["roles"]["dev"] = {"fallbacks": ["dev-small"]}
    assert cfg.fallbacks_for("dev") == ["dev-small"]
    assert cfg.fallbacks_for("qa") == ["global-small"]
    assert cfg.fallbacks_for("po") == ["global-small"]


# -- clean failure -----------------------------------------------------------

class DeadLLM(MockLLM):
    def chat(self, model, messages, **kwargs):
        raise LLMError("cannot reach model server")


def test_dead_model_fails_clean_not_stuck_running(tmp_path, settings, db):
    pipe = make_pipeline(tmp_path, settings, llm=DeadLLM())
    state = pipe.start("فكرة أي كلام")
    assert state.status == "failed"
    assert state.stage_map["research"].status == "failed"
    log = (state.dir / "00-activity.log").read_text(encoding="utf-8")
    assert "فشلت التشغيلة" in log
