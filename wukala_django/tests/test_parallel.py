import json
import re
import threading

from wk_core.config import load_config
from wk_core.llm import MockLLM
from wk_runs.engine import Pipeline, _parse_file_plan


def team_responder(system, messages):
    user_text = "\n".join(m["content"] for m in messages if m["role"] == "user")
    if "FILE PLAN REQUEST" in user_text:
        return json.dumps(
            [
                {"path": "main.py", "description": "entry point"},
                {"path": "store.py", "description": "data layer"},
                {"path": "utils.py", "description": "helpers"},
            ]
        )
    if "Role key: dev" in system and "YOUR ASSIGNED FILES" in user_text:
        assigned = re.findall(r"^- ([\w./]+):", user_text.split("YOUR ASSIGNED FILES:")[1], re.M)
        return "\n".join(
            f"```path:{path}\n# {path} by a parallel dev\nVALUE = '{path}'\n```" for path in assigned
        )
    return MockLLM._default_response(system, messages)


def make_pipeline(tmp_path, monkeypatch, db, dev_count, responder=team_responder):
    monkeypatch.delenv("WUKALA_MODEL", raising=False)
    monkeypatch.delenv("WUKALA_BASE_URL", raising=False)
    monkeypatch.chdir(tmp_path)
    cfg_file = tmp_path / "c.json"
    cfg_file.write_text(json.dumps({"pipeline": {"dev_count": dev_count, "self_refine": False}}))
    return Pipeline(load_config(cfg_file), MockLLM(responder), runs_root=tmp_path / "runs")


def test_parse_file_plan_tolerant():
    assert _parse_file_plan('sure! [{"path": "a.py"}, {"path": "b.py", "description": "x"}] ok') == [
        {"path": "a.py", "description": ""},
        {"path": "b.py", "description": "x"},
    ]
    assert _parse_file_plan("no json here") == []
    assert _parse_file_plan('[{"bad": true}]') == []


def test_parallel_devs_split_and_merge(tmp_path, monkeypatch, db):
    pipe = make_pipeline(tmp_path, monkeypatch, db, dev_count=2)
    run = pipe.start("idea")
    assert run.status == "done"
    deliv = run.dir / "deliverable"
    assert (deliv / "main.py").exists()
    assert (deliv / "store.py").exists()
    assert (deliv / "utils.py").exists()
    log = (run.dir / "05-build-log.md").read_text()
    assert "Parallel build by 2 developers over 3 planned files." in log


def test_unusable_plan_falls_back_to_single_dev(tmp_path, monkeypatch, db):
    def bad_plan(system, messages):
        user_text = "\n".join(m["content"] for m in messages if m["role"] == "user")
        if "FILE PLAN REQUEST" in user_text:
            return "I cannot make a plan, sorry."
        return MockLLM._default_response(system, messages)

    pipe = make_pipeline(tmp_path, monkeypatch, db, dev_count=3, responder=bad_plan)
    run = pipe.start("idea")
    assert run.status == "done"
    assert (run.dir / "deliverable" / "main.py").exists()  # single-dev default output


def test_dev_error_fails_run_and_allows_resume(tmp_path, monkeypatch, db):
    calls = {"n": 0}
    lock = threading.Lock()

    def flaky(system, messages):
        user_text = "\n".join(m["content"] for m in messages if m["role"] == "user")
        if "YOUR ASSIGNED FILES" in user_text:
            with lock:
                calls["n"] += 1
            raise RuntimeError("dev crashed")
        return team_responder(system, messages)

    pipe = make_pipeline(tmp_path, monkeypatch, db, dev_count=2, responder=flaky)
    try:
        pipe.start("idea")
        assert False, "should raise"
    except RuntimeError:
        pass
    run_id = next((tmp_path / "runs").iterdir()).name
    run = make_pipeline(tmp_path, monkeypatch, db, dev_count=2).resume(run_id)
    assert run.status == "done"
    assert (run.dir / "deliverable" / "store.py").exists()


def test_dev_count_one_keeps_single_dev(tmp_path, monkeypatch, db):
    pipe = make_pipeline(tmp_path, monkeypatch, db, dev_count=1)
    run = pipe.start("idea")
    assert run.status == "done"
    assert (run.dir / "deliverable" / "main.py").exists()
