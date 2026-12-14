"""A broken check must never take the run with it.

Found by injecting a gate that raises: the exception walked out of
`Pipeline.start` and the whole run was lost, even though the stage's output was
already in hand. The original's inline checks were wrapped the same way these
are now - a check that breaks is skipped, named in the activity log, and the
run continues.
"""
from pathlib import Path

import pytest

from wk_core.config import load_config
from wk_core.llm import MockLLM
from wk_runs import engine as engine_mod


@pytest.fixture
def pipe(runs_dir):
    cfg = load_config(Path(runs_dir).parent / "missing.json")
    return engine_mod.Pipeline(cfg, MockLLM(), runs_root=runs_dir)


def _boom(*a, **k):
    raise RuntimeError("check exploded")


def test_a_gate_that_raises_is_skipped_and_the_run_finishes(pipe):
    engine_mod.GATES.setdefault("research", []).append(_boom)
    try:
        run = pipe.start("فكرة")
    finally:
        engine_mod.GATES["research"].remove(_boom)
    assert run.status == "done"
    assert (run.dir / "01-research.md").exists()
    log = (run.dir / "00-activity.log").read_text(encoding="utf-8")
    assert "وقع (RuntimeError)" in log


def test_a_post_gate_that_raises_is_skipped_too(pipe):
    engine_mod.POST_GATES.setdefault("delivery", []).append(_boom)
    try:
        run = pipe.start("فكرة")
    finally:
        engine_mod.POST_GATES["delivery"].remove(_boom)
    assert run.status == "done"
    log = (run.dir / "00-activity.log").read_text(encoding="utf-8")
    assert "وقع (RuntimeError)" in log


def test_a_hook_that_raises_is_skipped(pipe):
    engine_mod.PRE_HOOKS.setdefault("research", []).append(_boom)
    try:
        run = pipe.start("فكرة")
    finally:
        engine_mod.PRE_HOOKS["research"].remove(_boom)
    assert run.status == "done"
    log = (run.dir / "00-activity.log").read_text(encoding="utf-8")
    assert "وقع قبل الموديل (RuntimeError)" in log


def test_the_log_names_the_check(pipe):
    engine_mod.GATES.setdefault("research", []).append(_boom)
    try:
        run = pipe.start("فكرة")
    finally:
        engine_mod.GATES["research"].remove(_boom)
    log = (run.dir / "00-activity.log").read_text(encoding="utf-8")
    assert "test_gate_failures" in log  # the module the check lives in


# -- required checks fail closed -------------------------------------------


def _boom_in(module_name):
    """A gate that raises, pretending to live in `wk_runs.gates.<module_name>`."""

    def boom(*a, **k):
        raise RuntimeError("required check exploded")

    boom.__module__ = f"wk_runs.gates.{module_name}"
    return boom


def test_a_required_check_that_crashes_stops_the_run(pipe):
    """The verdict decides whether a build is accepted. If it crashes, the run
    must not continue as though the build had been approved."""
    check = _boom_in("verdict")
    engine_mod.GATES.setdefault("review", []).append(check)
    try:
        with pytest.raises(RuntimeError):
            pipe.start("فكرة")
    finally:
        engine_mod.GATES["review"].remove(check)
    from wk_runs.models import Run

    run = Run.objects.latest("id")
    assert run.status == "failed"
    log = (run.dir / "00-activity.log").read_text(encoding="utf-8")
    assert "فحص مطلوب وقع (verdict" in log
    assert "اتوقفت" in log


def test_every_required_check_is_listed_and_none_is_advisory(pipe):
    """A required check must be one the registry knows, and the registry must
    not quietly include advisory checks."""
    assert engine_mod.REQUIRED_CHECK_MODULES == {
        "cove",
        "verdict",
        "verdict_votes",
        "qa_traceability",
        "qa_test_presence",
    }
    for module in ("product_fit", "docstring_audit", "a11y_audit", "suggestions"):
        assert module not in engine_mod.REQUIRED_CHECK_MODULES


def test_an_advisory_crash_is_named_in_the_client_report(pipe):
    """The run continues, but the report says the check did not run - a missing
    artifact must never look like a clean result."""
    check = _boom_in("product_fit")
    engine_mod.POST_GATES.setdefault("delivery", []).append(check)
    try:
        run = pipe.start("فكرة")
    finally:
        engine_mod.POST_GATES["delivery"].remove(check)
    assert run.status == "done"
    report = (run.dir / "09-client-report-ar.md").read_text(encoding="utf-8")
    from wk_runs.gates.report_gaps import KNOWN_GAPS_HEADING

    assert KNOWN_GAPS_HEADING in report
    assert "فحص product_fit وقع واتخطى" in report


def test_a_review_with_no_parseable_verdict_is_not_a_pass(runs_dir):
    """The other half of fail-closed: a reviewer answer that says neither
    APPROVED nor CHANGES REQUESTED must not read as an approval, so the build
    is never accepted unreviewed."""
    from wk_core.config import load_config
    from wk_core.llm import MockLLM

    def mumbling_reviewer(system, messages):
        if "Role key: reviewer" in system:
            return "I looked at the code and it seems fine, probably."
        return MockLLM._default_response(system, messages)

    cfg = load_config(Path(runs_dir).parent / "missing.json")
    run = engine_mod.Pipeline(cfg, MockLLM(mumbling_reviewer), runs_root=runs_dir).start("فكرة")
    assert run.status == "failed"  # never "done" on an unreadable review
    log = (run.dir / "00-activity.log").read_text(encoding="utf-8")
    assert "المراجعة طلبت تعديلات" in log or "فشلت التشغيلة" in log


def test_a_run_stopped_by_a_required_check_can_be_resumed(runs_dir):
    """The failed row must be resumable: before batch 59 it stayed "running"
    after an exception, and a resume was refused as already executing."""
    from wk_core.config import load_config
    from wk_core.llm import MockLLM
    from wk_runs.models import Run

    cfg = load_config(Path(runs_dir).parent / "missing.json")
    check = _boom_in("verdict")
    engine_mod.GATES.setdefault("review", []).append(check)
    try:
        with pytest.raises(RuntimeError):
            engine_mod.Pipeline(cfg, MockLLM(), runs_root=runs_dir).start("فكرة")
    finally:
        engine_mod.GATES["review"].remove(check)
    run = Run.objects.latest("id")
    assert run.status == "failed"

    # the same run, with the broken check gone, finishes on resume
    resumed = engine_mod.Pipeline(cfg, MockLLM(), runs_root=runs_dir).resume(run.run_id)
    assert resumed.status == "done"
