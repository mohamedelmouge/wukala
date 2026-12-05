"""M38: specialized tech-stack teams, #team tags, model fallback chains,
and clean stage failure."""
import json
import re
import threading
import time
import urllib.error
import urllib.request

import pytest

from wukala.config import load_config
from wukala.llm import LLMError, MockLLM
from wukala.pipeline import Pipeline
from wukala.stacks import (
    STACKS,
    detect_stack,
    extract_stack_tag,
    profile_for,
    valid_stack,
)


def make_pipeline(tmp_path, monkeypatch, llm=None, cfg_data=None):
    monkeypatch.delenv("WUKALA_MODEL", raising=False)
    monkeypatch.delenv("WUKALA_BASE_URL", raising=False)
    monkeypatch.chdir(tmp_path)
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


def test_pipeline_tag_forces_stack(tmp_path, monkeypatch):
    pipe = make_pipeline(tmp_path, monkeypatch)
    state = pipe.start("سيستم حجوزات #django للملاعب")
    assert state.stack == "django"
    assert "#" not in state.idea
    build_system = next(
        c["messages"][0]["content"]
        for c in pipe.llm.calls
        if "Role key: dev" in c["messages"][0]["content"]
    )
    assert "STACK: Django" in build_system


def test_pipeline_auto_detect(tmp_path, monkeypatch):
    pipe = make_pipeline(tmp_path, monkeypatch)
    state = pipe.start("React dashboard for sales")
    assert state.stack == "react"


def test_pipeline_explicit_stack_beats_detection(tmp_path, monkeypatch):
    pipe = make_pipeline(tmp_path, monkeypatch)
    state = pipe.start("تطبيق جانجو بسيط", stack="flask")
    assert state.stack == "flask"


def test_pipeline_invalid_stack_rejected(tmp_path, monkeypatch):
    pipe = make_pipeline(tmp_path, monkeypatch)
    with pytest.raises(ValueError):
        pipe.start("فكرة", stack="cobol")


def test_stack_suffix_only_on_tech_roles(tmp_path, monkeypatch):
    pipe = make_pipeline(tmp_path, monkeypatch)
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


# -- named roster members ----------------------------------------------------

def _team_responder(system, messages):
    user_text = "\n".join(m["content"] for m in messages if m["role"] == "user")
    if "FILE PLAN REQUEST" in user_text:
        return json.dumps(
            [
                {"path": "clinic/models.py", "description": "Django models"},
                {"path": "clinic/views.py", "description": "Django views"},
                {"path": "clinic/tests.py", "description": "Django tests"},
            ]
        )
    if "YOUR ASSIGNED FILES" in user_text:
        assigned = re.findall(
            r"^- ([\w./]+):", user_text.split("YOUR ASSIGNED FILES:")[1], re.M
        )
        return "\n".join(
            f"```path:{p}\n# {p}\nVALUE = '{p}'\n```" for p in assigned
        )
    return MockLLM._default_response(system, messages)


def test_named_members_own_files(tmp_path, monkeypatch):
    pipe = make_pipeline(
        tmp_path, monkeypatch, llm=MockLLM(_team_responder),
        cfg_data={"pipeline": {"dev_count": 3}},
    )
    state = pipe.start("عيادة أسنان", stack="django")
    assert state.status == "done"
    dev_calls = [
        c for c in pipe.llm.calls
        if "YOUR ASSIGNED FILES" in "\n".join(
            m["content"] for m in c["messages"] if m["role"] == "user"
        )
    ]
    owners = {}
    for call in dev_calls:
        system = call["messages"][0]["content"]
        user = "\n".join(m["content"] for m in call["messages"] if m["role"] == "user")
        files = re.findall(
            r"^- ([\w./]+):", user.split("YOUR ASSIGNED FILES:")[1], re.M
        )
        for f in files:
            owners[f] = system
    # each file landed with the member whose responsibility matches it
    assert "Models & Migrations Dev" in owners["clinic/models.py"]
    assert "Views & URLs Dev" in owners["clinic/views.py"]
    assert "Tests Dev" in owners["clinic/tests.py"]
    # every member hears exactly one responsibility
    for call in dev_calls:
        assert "Your sole responsibility:" in call["messages"][0]["content"]


# -- model fallback chains ---------------------------------------------------

class FlakyLLM(MockLLM):
    """Fails for one model, answers for others."""

    def __init__(self, broken_model):
        super().__init__()
        self.broken_model = broken_model

    def chat(self, model, messages, **kwargs):
        if model == self.broken_model:
            raise LLMError(f"model {model} not pulled")
        return super().chat(model, messages, **kwargs)


def test_fallback_model_saves_the_run(tmp_path, monkeypatch):
    pipe = make_pipeline(
        tmp_path,
        monkeypatch,
        llm=FlakyLLM("qwen2.5-coder:1.5b"),
        cfg_data={"fallbacks": ["tiny-model"]},
    )
    state = pipe.start("تطبيق ملاحظات")
    assert state.status == "done"
    for stage, rec in state.stages.items():
        assert rec.model == "tiny-model", stage
    log = (state.dir / "00-activity.log").read_text(encoding="utf-8")
    assert "tiny-model" in log


def test_role_specific_fallback_wins(tmp_path, monkeypatch):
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


def test_dead_model_fails_clean_not_stuck_running(tmp_path, monkeypatch):
    pipe = make_pipeline(tmp_path, monkeypatch, llm=DeadLLM())
    state = pipe.start("فكرة أي كلام")
    assert state.status == "failed"
    assert state.stages["research"].status == "failed"
    log = (state.dir / "00-activity.log").read_text(encoding="utf-8")
    assert "فشلت التشغيلة" in log


# -- API surface -------------------------------------------------------------

def test_api_accepts_and_rejects_stack(tmp_path, monkeypatch):
    from wukala.dj.runner import make_dj_server

    monkeypatch.delenv("WUKALA_MODEL", raising=False)
    monkeypatch.delenv("WUKALA_BASE_URL", raising=False)
    cfg = load_config(tmp_path / "missing.json")
    httpd = make_dj_server(cfg, "mock", "127.0.0.1", 0, tmp_path / "runs")
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{httpd.server_port}"
    try:
        req = urllib.request.Request(
            base + "/api/runs",
            data=json.dumps({"idea": "متجر", "stack": "cobol"}).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as excinfo:
            urllib.request.urlopen(req, timeout=10)
        assert excinfo.value.code == 400

        req = urllib.request.Request(
            base + "/api/runs",
            data=json.dumps({"idea": "لوحة تحليلات #react"}).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            run_id = json.loads(resp.read().decode())["id"]
        deadline = time.time() + 60
        while time.time() < deadline:
            with urllib.request.urlopen(base + "/api/runs", timeout=10) as resp:
                runs = json.loads(resp.read().decode())["runs"]
            match = next((r for r in runs if r["id"] == run_id), None)
            if match and match["status"] in ("done", "failed"):
                break
            time.sleep(0.5)
        assert match["stack"] == "react"
        assert match["stack_title_ar"].startswith("React")
    finally:
        httpd.shutdown()


def test_team_tag_survives_an_earlier_non_tag_hash():
    # M153: "#1" is not a team tag. Stopping at the first #token meant a real
    # "#django" later in the idea was ignored - the forced team was lost and
    # the token leaked into the artifacts.
    key, cleaned = extract_stack_tag("#1 فكرة في السوق بـ #django")
    assert key == "django"
    assert "#django" not in cleaned
    assert "#1" in cleaned
    assert extract_stack_tag("#1 #2 #react app") == ("react", "#1 #2 app")
    assert extract_stack_tag("#1 متجر") == ("", "#1 متجر")

