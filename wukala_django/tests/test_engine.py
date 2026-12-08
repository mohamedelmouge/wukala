"""The pipeline engine through the Django path: a real run end to end."""
from __future__ import annotations

from wk_core.config import load_config
from wk_core.llm import MockLLM
from wk_runs.engine import ARTIFACT_NAMES, BUILD_ARTIFACT, STAGES, Pipeline
from wk_runs.models import Artifact, Event, Run, Stage


def make_pipeline(tmp_path, settings, llm=None, cfg_data=None):
    import json

    settings.WUKALA_RUNS_DIR = tmp_path / "runs"
    cfg_file = tmp_path / "c.json"
    if cfg_data:
        cfg_file.write_text(json.dumps(cfg_data))
    return Pipeline(load_config(cfg_file), llm or MockLLM(), runs_root=tmp_path / "runs")


def test_full_run_end_to_end(tmp_path, settings, db):
    pipe = make_pipeline(tmp_path, settings)
    run = pipe.start("موقع حجز مواعيد لعيادة أسنان")

    assert run.status == "done"
    assert Run.objects.filter(run_id=run.run_id).count() == 1
    stages = run.stage_map
    assert [k for k, _ in STAGES] == list(stages)
    for key, _role in STAGES:
        assert stages[key].status == "done", key

    expected = set(ARTIFACT_NAMES.values()) | {BUILD_ARTIFACT, "08-test-results.txt"}
    for name in expected:
        assert (run.dir / name).is_file(), name
    assert Artifact.objects.filter(run=run, name="01-research.md").exists()

    assert (run.dir / "deliverable" / "main.py").is_file()
    assert (run.dir / "deliverable" / "README.md").is_file()

    log = (run.dir / "00-activity.log").read_text(encoding="utf-8")
    assert "تشغيلة جديدة بدأت" in log
    assert "التشغيلة خلصت بنجاح" in log
    assert Event.objects.filter(run=run).count() > 5

    test_log = (run.dir / "08-test-results.txt").read_text(encoding="utf-8")
    assert "SKIPPED" in test_log


def test_run_is_owned_by_the_user_who_started_it(tmp_path, settings, db):
    from django.contrib.auth import get_user_model

    user = get_user_model().objects.create_user("mona", password="x")
    pipe = make_pipeline(tmp_path, settings)
    run = pipe.start("متجر إلكتروني صغير", owner=user)
    assert run.owner == user


def test_cancel_file_stops_the_run(tmp_path, settings, db):
    pipe = make_pipeline(tmp_path, settings)
    run = pipe.create_run("فكرة")
    (run.dir / "CANCEL").write_text("cancel\n", encoding="utf-8")
    run = pipe.execute(run)
    assert run.status == "canceled"
    assert "research" not in run.stage_map  # stopped before the first stage


def test_review_rejection_loops_back_to_the_dev_and_fails_after_max_rounds(tmp_path, settings, db):
    builds = []

    class RejectingReviewer(MockLLM):
        def _default_response(self, system, messages):
            if "Role key: reviewer" in system:
                return "Not good enough.\n\nVerdict: CHANGES REQUESTED: fix the entry point"
            if "Role key: dev" in system:
                # evolve cosmetically but never fix: the round cap, not the
                # fix-loop stabilizer (M73), is what stops this run
                builds.append(1)
                return (
                    "```path:main.py\n"
                    f"def main():\n    print('attempt {len(builds)}')\n"
                    "```\n"
                )
            return MockLLM._default_response(system, messages)

    pipe = make_pipeline(
        tmp_path, settings, llm=RejectingReviewer(), cfg_data={"pipeline": {"max_review_rounds": 1}}
    )
    run = pipe.start("فكرة")
    assert run.status == "failed"
    assert run.stage_map["build"].attempts == 2  # initial build + one round
    log = (run.dir / "00-activity.log").read_text(encoding="utf-8")
    assert "المراجعة طلبت تعديلات" in log
    assert "فشلت التشغيلة: المراجعة رفضت" in log


def test_validation_retry_is_recorded(tmp_path, settings, db):
    calls = {"research": 0}

    class BadThenGood(MockLLM):
        def _default_response(self, system, messages):
            if "Role key: researcher" in system:
                calls["research"] += 1
                if calls["research"] == 1:
                    return ""  # empty research note fails validation
            return MockLLM._default_response(system, messages)

    pipe = make_pipeline(tmp_path, settings, llm=BadThenGood())
    run = pipe.start("فكرة")
    assert run.status == "done"
    assert run.stage_map["research"].validation_retries == 1


def test_resume_continues_from_the_first_unfinished_stage(tmp_path, settings, db):
    pipe = make_pipeline(tmp_path, settings)
    run = pipe.create_run("فكرة")
    Stage.objects.create(run=run, key="research", role="researcher", status="done")
    run = pipe.resume(run.run_id)
    assert run.status == "done"
    assert run.stage_map["product"].status == "done"
