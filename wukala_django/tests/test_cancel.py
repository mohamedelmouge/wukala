"""Cancelling a run: the CANCEL marker stops it at a stage boundary. Ported
from the original; its second test drove the old dev server's cancel
endpoint, so the Django side needs its own view test once the JSON API is
ported."""
from wk_core.config import load_config
from wk_core.llm import MockLLM
from wk_runs.engine import Pipeline


def make_pipeline(tmp_path, llm=None):
    return Pipeline(load_config(tmp_path / "missing.json"), llm or MockLLM(), runs_root=tmp_path / "runs")


def test_cancel_marker_stops_run_at_stage_boundary(tmp_path, db):
    calls = {"n": 0}

    def responder(system, messages):
        calls["n"] += 1
        if calls["n"] == 1:
            # after the first stage's LLM call, request cancellation
            runs = sorted(tmp_path.glob("runs/*/"))
            assert runs, "run dir should exist by the first stage"
            (runs[0] / "CANCEL").touch()
        return MockLLM._default_response(system, messages)

    pipe = make_pipeline(tmp_path, llm=MockLLM(responder))
    run = pipe.start("فكرة هتتلغي")
    assert run.status == "canceled"
    assert run.stage_map["research"].status == "done"
    # the next stage never started
    second = run.stage_map.get("product")
    assert second is None or second.status in ("pending", "failed")
    log = (run.dir / "00-activity.log").read_text(encoding="utf-8")
    assert "ألغيت التشغيلة" in log
