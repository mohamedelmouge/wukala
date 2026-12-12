"""The original's `test_pipeline.py`, ported to this build's engine.

The original drove `wukala.pipeline.Pipeline` over a `RunState` on disk; this
build drives `wk_runs.engine.Pipeline` over Run/Stage rows, so a state read
becomes a row read and `state.dir` becomes `run.dir`. The assertions are the
original's.

Translations are marked where the flow legitimately differs: the original
counted raw reviewer calls in one round (2 per round after ESC early stop);
this build's vote count is `pipeline.verdict_votes` (default 3, kept odd), so
that test asserts the round count and the build attempts, not the call count.
"""
import json

import pytest

from wk_core.config import load_config
from wk_core.llm import LLMError, MockLLM
from wk_runs.engine import STAGES, Pipeline
from wk_runs.models import Run


def make_pipeline(tmp_path, llm=None, monkeypatch=None, config=None):
    if monkeypatch:
        monkeypatch.delenv("WUKALA_MODEL", raising=False)
        monkeypatch.delenv("WUKALA_BASE_URL", raising=False)
        monkeypatch.chdir(tmp_path)
    if config is None:
        cfg = load_config(tmp_path / "missing.json")
    else:
        path = tmp_path / "c.json"
        path.write_text(json.dumps(config), encoding="utf-8")
        cfg = load_config(path)
    return Pipeline(cfg, llm or MockLLM(), runs_root=tmp_path / "runs")


def test_full_run_produces_tested_deliverable(tmp_path, monkeypatch):
    pipe = make_pipeline(tmp_path, monkeypatch=monkeypatch)
    run = pipe.start("تطبيق لتتبع المصاريف اليومية")

    assert run.status == "done"
    stages = run.stage_map
    for stage, _ in STAGES:
        assert stages[stage].status == "done", stage

    deliverable = run.dir / "deliverable"
    assert (deliverable / "main.py").exists()
    assert (deliverable / "tests" / "test_main.py").exists()
    assert (deliverable / "README.md").exists()

    # every stage saved an artifact, and the row round-trips
    assert (run.dir / "01-research.md").exists()
    assert (run.dir / "09-client-report-ar.md").exists()  # Arabic client report
    reloaded = Run.objects.get(run_id=run.run_id)
    assert reloaded.status == "done"
    assert reloaded.idea == run.idea


def test_each_stage_uses_its_configured_model(tmp_path, monkeypatch):
    config = {
        "models": {"planner": "planner-model", "coder": "coder-model"},
        "roles": {
            "researcher": {"model": "planner"},
            "po": {"model": "planner"},
            "scrum_master": {"model": "planner"},
            "architect": {"model": "planner"},
            "dev": {"model": "coder"},
            "reviewer": {"model": "coder"},
            "qa": {"model": "coder"},
            "devops": {"model": "planner"},
        },
    }
    pipe = make_pipeline(tmp_path, monkeypatch=monkeypatch, config=config)
    run = pipe.start("idea")

    models_by_stage = {stage: run.stage_map[stage].model for stage, _ in STAGES}
    assert models_by_stage["build"] == "coder-model"
    assert models_by_stage["research"] == "planner-model"
    assert models_by_stage["delivery"] == "planner-model"


def test_review_rejection_loops_back_to_dev(tmp_path, monkeypatch):
    reviews = []

    def responder(system, messages):
        user = "\n".join(m["content"] for m in messages if m["role"] == "user")
        if "Role key: reviewer" in system and "VERIFICATION RESULTS" in user:
            reviews.append(1)
            if len(reviews) <= 2:
                return "Found a bug.\n\nVerdict: CHANGES REQUESTED: fix input validation"
            return "Looks good now.\n\nVerdict: APPROVED"
        return MockLLM._default_response(system, messages)

    pipe = make_pipeline(tmp_path, llm=MockLLM(responder), monkeypatch=monkeypatch)
    run = pipe.start("idea")
    assert run.status == "done"
    assert run.stage_map["build"].attempts == 2
    # two rounds of review happened; the call count inside a round is the
    # configured vote count, so only the round count is asserted here
    assert len(reviews) >= 2


def test_run_fails_after_max_review_rounds(tmp_path, monkeypatch):
    builds = []

    def responder(system, messages):
        if "Role key: reviewer" in system:
            return "Still broken.\n\nVerdict: CHANGES REQUESTED: nope"
        if "Role key: dev" in system:
            builds.append(1)
            return "```path:main.py\ndef main():\n    print('attempt %d')\n```\n" % len(builds)
        return MockLLM._default_response(system, messages)

    pipe = make_pipeline(tmp_path, llm=MockLLM(responder), monkeypatch=monkeypatch)
    run = pipe.start("idea")
    assert run.status == "failed"
    assert run.stage_map["build"].attempts == 3  # initial + 2 review rounds


def test_resume_skips_completed_stages(tmp_path, monkeypatch):
    def stop_at_build(system, messages):
        if "Role key: dev" in system:
            raise RuntimeError("simulated crash")
        return MockLLM._default_response(system, messages)

    # self-refine would add dev calls after the resume; pinned off
    pipe = make_pipeline(
        tmp_path,
        llm=MockLLM(stop_at_build),
        monkeypatch=monkeypatch,
        config={"pipeline": {"self_refine": False}},
    )
    with pytest.raises(RuntimeError):
        pipe.start("idea")

    run_id = next((tmp_path / "runs").iterdir()).name
    good = MockLLM()
    pipe2 = Pipeline(pipe.config, good, runs_root=tmp_path / "runs")
    run = pipe2.resume(run_id)
    assert run.status == "done"
    # stages before build were not re-run: one research/product/... call each
    systems = [c["messages"][0]["content"] for c in good.calls]
    assert sum("Role key: po." in s for s in systems) == 0
    assert sum("Role key: dev." in s for s in systems) == 1


def test_manifest_lists_all_stages(tmp_path, monkeypatch, db):
    """Translation: the original called `run_manifest(state)`; this build's
    equivalent is what `manage.py wukala_runs --show <id>` prints."""
    from io import StringIO

    from django.core.management import call_command

    pipe = make_pipeline(tmp_path, monkeypatch=monkeypatch)
    run = pipe.start("idea")
    buf = StringIO()
    call_command("wukala_runs", "--show", run.run_id, stdout=buf)
    manifest = buf.getvalue()
    for stage, _ in STAGES:
        assert stage in manifest, stage
    assert "done" in manifest


def _always_reject(system, messages):
    if "Role key: reviewer" in system:
        return "Still broken.\n\nVerdict: CHANGES REQUESTED: nope"
    if "Role key: dev" in system:
        _always_reject.builds += 1
        return "```path:main.py\ndef main():\n    print('attempt %d')\n```\n" % _always_reject.builds
    return MockLLM._default_response(system, messages)


_always_reject.builds = 0


def test_max_review_rounds_zero_fails_on_first_rejection(tmp_path, monkeypatch):
    _always_reject.builds = 0
    pipe = make_pipeline(
        tmp_path,
        llm=MockLLM(_always_reject),
        monkeypatch=monkeypatch,
        config={"pipeline": {"max_review_rounds": 0}},
    )
    run = pipe.start("idea")
    assert run.status == "failed"
    assert run.stage_map["build"].attempts == 1


def test_max_review_rounds_custom_limit(tmp_path, monkeypatch):
    _always_reject.builds = 0
    pipe = make_pipeline(
        tmp_path,
        llm=MockLLM(_always_reject),
        monkeypatch=monkeypatch,
        config={"pipeline": {"max_review_rounds": 3}},
    )
    run = pipe.start("idea")
    assert run.status == "failed"
    assert run.stage_map["build"].attempts == 4  # initial + 3 rounds


def test_max_review_rounds_config_defaults_and_clamps(tmp_path, monkeypatch):
    monkeypatch.delenv("WUKALA_MODEL", raising=False)
    default_cfg = load_config(tmp_path / "missing.json")
    assert default_cfg.max_review_rounds == 2

    cfg_path = tmp_path / "wukala.config.json"
    cfg_path.write_text(json.dumps({"pipeline": {"max_review_rounds": 99}}))
    assert load_config(cfg_path).max_review_rounds == 10
    cfg_path.write_text(json.dumps({"pipeline": {"max_review_rounds": "junk"}}))
    assert load_config(cfg_path).max_review_rounds == 2


def test_model_timeout_fails_run_cleanly_and_resumes(tmp_path, monkeypatch):
    """M92: a model timeout must surface as a failed, resumable run with a
    clear Arabic message - never a silently dead worker thread."""

    def timed_out(system, messages):
        if "Role key: dev" in system:
            raise LLMError("model server at http://x:1 failed: timed out")
        return MockLLM._default_response(system, messages)

    pipe = make_pipeline(
        tmp_path,
        llm=MockLLM(timed_out),
        monkeypatch=monkeypatch,
        config={"pipeline": {"self_refine": False}},
    )
    run = pipe.start("idea")
    assert run.status == "failed"
    log = (run.dir / "00-activity.log").read_text(encoding="utf-8")
    assert "فشلت التشغيلة" in log
    assert "استكمال الجولة" in log

    resumed = Pipeline(pipe.config, MockLLM(), runs_root=tmp_path / "runs").resume(run.run_id)
    assert resumed.status == "done"


def test_assumptions_lifted_from_research(tmp_path, monkeypatch):
    # M108: requirement clarification (ClarifyGPT), non-interactive variant:
    # open questions + assumptions get lifted into 01b-assumptions.md.
    def responder(system, messages):
        if "Role key: researcher" in system:
            return (
                "ملاحظة بحث\n\n"
                "## OPEN QUESTIONS AND ASSUMPTIONS\n"
                "- مين المستخدمين؟ افترضنا: أصحاب محلات\n"
                "- أي منصة؟ افترضنا: ويب\n"
            )
        return MockLLM._default_response(system, messages)

    mock = MockLLM(responder)
    pipe = make_pipeline(tmp_path, llm=mock, monkeypatch=monkeypatch)
    run = pipe.start("تطبيق مصاريف")
    assert run.status == "done"
    text = (run.dir / "01b-assumptions.md").read_text(encoding="utf-8")
    assert "أصحاب محلات" in text
    systems = [
        c["messages"][0]["content"]
        for c in mock.calls
        if "Role key: researcher" in c["messages"][0]["content"]
    ]
    assert any("OPEN QUESTIONS AND ASSUMPTIONS" in s for s in systems)


def test_assumptions_tolerant_and_toggle(tmp_path, monkeypatch):
    mock = MockLLM()
    pipe = make_pipeline(tmp_path, llm=mock, monkeypatch=monkeypatch)
    run = pipe.start("تطبيق مصاريف")
    assert run.status == "done"
    assert not (run.dir / "01b-assumptions.md").exists()
    log = (run.dir / "00-activity.log").read_text(encoding="utf-8")
    assert "ما كتبش الأسئلة المفتوحة" in log

    mock2 = MockLLM()
    pipe2 = make_pipeline(
        tmp_path, llm=mock2, monkeypatch=monkeypatch, config={"pipeline": {"clarify": False}}
    )
    st2 = pipe2.start("فكرة")
    assert st2.status == "done"
    assert not any(
        "OPEN QUESTIONS AND ASSUMPTIONS" in c["messages"][0]["content"] for c in mock2.calls
    )


def test_perceived_spec_lifted_and_checked_by_reviewer(tmp_path, monkeypatch):
    # M105: Specine - the dev restates its perceived spec, the reviewer
    # checks the code against it.
    def responder(system, messages):
        if "Role key: dev" in system:
            return (
                "```path:main.py\ndef main():\n    print('hi')\n```\n\n"
                "## PERCEIVED SPEC\n- شاشة واحدة لإضافة مصروف\n- خارج النطاق: تقارير\n"
            )
        return MockLLM._default_response(system, messages)

    mock = MockLLM(responder)
    pipe = make_pipeline(tmp_path, llm=mock, monkeypatch=monkeypatch)
    run = pipe.start("تطبيق مصاريف")
    assert run.status == "done"
    spec = run.dir / "04c-perceived-spec.md"
    assert spec.exists()
    assert "شاشة واحدة لإضافة مصروف" in spec.read_text(encoding="utf-8")
    review_prompts = [
        "\n".join(m["content"] for m in c["messages"])
        for c in mock.calls
        if "Role key: reviewer" in c["messages"][0]["content"]
    ]
    assert any("DEV'S PERCEIVED SPEC" in p for p in review_prompts)


def test_spec_align_can_be_turned_off(tmp_path, monkeypatch):
    mock = MockLLM()
    pipe = make_pipeline(
        tmp_path, llm=mock, monkeypatch=monkeypatch, config={"pipeline": {"spec_align": False}}
    )
    run = pipe.start("فكرة")
    assert run.status == "done"
    assert not (run.dir / "04c-perceived-spec.md").exists()
    assert not any("PERCEIVED SPEC" in c["messages"][0]["content"] for c in mock.calls)
    assert not any(
        "DEV'S PERCEIVED SPEC" in "\n".join(m["content"] for m in c["messages"])
        for c in mock.calls
    )


def test_qa_metamorphic_instruction_and_audit(tmp_path, monkeypatch):
    # M107: Wang & Zhu - relations between inputs and outputs, whatever the
    # implementation. An instruction plus a deterministic audit.
    def responder(system, messages):
        if "Role key: qa" in system:
            return (
                "تقرير QA\n\n```path:tests/test_main.py\n"
                "def test_idempotent():\n    # METAMORPHIC\n    assert f(f(x)) == f(x)\n"
                "def test_inverse():\n    # METAMORPHIC\n    assert decode(encode(x)) == x\n```\n"
            )
        return MockLLM._default_response(system, messages)

    mock = MockLLM(responder)
    pipe = make_pipeline(tmp_path, llm=mock, monkeypatch=monkeypatch)
    run = pipe.start("فكرة")
    assert run.status == "done"
    qa_prompts = [
        c["messages"][0]["content"]
        for c in mock.calls
        if "Role key: qa" in c["messages"][0]["content"]
    ]
    assert any("METAMORPHIC tests" in p for p in qa_prompts)
    log = (run.dir / "00-activity.log").read_text(encoding="utf-8")
    assert "اختبارات العلاقات (ميتامورفيك): 2" in log


def test_qa_metamorphic_audit_records_absence(tmp_path, monkeypatch):
    pipe = make_pipeline(tmp_path, monkeypatch=monkeypatch)
    run = pipe.start("فكرة")
    assert run.status == "done"
    log = (run.dir / "00-activity.log").read_text(encoding="utf-8")
    assert "ما كتبش اختبارات علاقات (ميتامورفيك)" in log


def test_metamorphic_tests_can_be_turned_off(tmp_path, monkeypatch):
    mock = MockLLM()
    pipe = make_pipeline(
        tmp_path,
        llm=mock,
        monkeypatch=monkeypatch,
        config={"pipeline": {"metamorphic_tests": False}},
    )
    run = pipe.start("فكرة")
    assert run.status == "done"
    assert not any(
        "METAMORPHIC tests" in c["messages"][0]["content"] for c in mock.calls
    )
    log = (run.dir / "00-activity.log").read_text(encoding="utf-8")
    assert "ميتامورفيك" not in log


def test_parse_suggestions_tolerant():
    from wk_runs.gates.suggestions import parse_suggestions

    items = parse_suggestions(
        "مقدمة\n- [HIGH] إضافة بحث :: أسهل في الاستخدام\n2. [weird] ألوان\n* تصدير\n- ab\n"
    )
    assert [i["title"] for i in items] == ["إضافة بحث", "ألوان", "تصدير"]
    assert items[0]["priority"] == "HIGH" and items[1]["priority"] == "MED"
    assert items[0]["reason"] == "أسهل في الاستخدام"
    assert all(i["status"] == "pending" for i in items)
    assert parse_suggestions("") == []


def test_suggestions_written_after_delivery_and_toggle(tmp_path, monkeypatch):
    # the mock reviewer answers the proposal call with plain text: the run
    # must complete either way, and the activity log must say what happened
    pipe = make_pipeline(tmp_path, monkeypatch=monkeypatch)
    run = pipe.start("تطبيق مصاريف")
    assert run.status == "done"
    log = (run.dir / "00-activity.log").read_text(encoding="utf-8")
    assert "اقتراحات التعديل" in log or "اقترح" in log

    pipe2 = make_pipeline(
        tmp_path, monkeypatch=monkeypatch, config={"pipeline": {"suggestions": False}}
    )
    s2 = pipe2.start("فكرة")
    assert not (s2.dir / "suggestions.json").exists()


def test_suggestions_are_written_when_the_reviewer_proposes(tmp_path, monkeypatch):
    """Beyond the original's assertion: the file it checks for is really
    written, with the parser's shape and nothing applied."""
    def responder(system, messages):
        if "IMPROVEMENT PROPOSALS" in "\n".join(m["content"] for m in messages):
            return (
                "- [HIGH] تصدير Excel :: العميل طلبه ضمنيا\n"
                "- [LOW] وضع ليلي :: راحة العين\n"
            )
        return MockLLM._default_response(system, messages)

    pipe = make_pipeline(tmp_path, llm=MockLLM(responder), monkeypatch=monkeypatch)
    run = pipe.start("تطبيق مصاريف")
    assert run.status == "done"
    items = json.loads((run.dir / "suggestions.json").read_text(encoding="utf-8"))
    assert [i["title"] for i in items] == ["تصدير Excel", "وضع ليلي"]
    assert items[0]["priority"] == "HIGH"
    assert all(i["status"] == "pending" for i in items)
    log = (run.dir / "00-activity.log").read_text(encoding="utf-8")
    assert "الموديل اقترح 2 تعديل" in log


def test_known_gaps_toggle_and_report_section(tmp_path, monkeypatch):
    from wk_runs.gates.report_gaps import KNOWN_GAPS_HEADING, known_gaps

    pipe = make_pipeline(tmp_path, monkeypatch=monkeypatch)
    run = pipe.start("تطبيق مصاريف")
    report = (run.dir / "09-client-report-ar.md").read_text(encoding="utf-8")
    assert (KNOWN_GAPS_HEADING in report) == bool(known_gaps(run))

    pipe2 = make_pipeline(
        tmp_path, monkeypatch=monkeypatch, config={"pipeline": {"known_gaps": False}}
    )
    s2 = pipe2.start("فكرة")
    r2 = (s2.dir / "09-client-report-ar.md").read_text(encoding="utf-8")
    assert KNOWN_GAPS_HEADING not in r2
