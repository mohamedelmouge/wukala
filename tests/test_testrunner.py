import shutil

import pytest

from wukala.config import load_config
from wukala.llm import MockLLM
from wukala.pipeline import Pipeline

pytestmark = pytest.mark.skipif(shutil.which("python3") is None, reason="no python")


DEV_CODE = (
    "```path:main.py\n"
    "def add(a, b):\n"
    "    return a + b\n"
    "```\n"
)


def qa_responder(fail_times):
    state = {"qa": 0}

    def responder(system, messages):
        if "Role key: qa" in system:
            state["qa"] += 1
            if state["qa"] <= fail_times:
                return (
                    "```path:test_main.py\n"
                    "from main import add\n\n"
                    "def test_add():\n"
                    "    assert add(1, 1) == 3\n"
                    "```\n\nVerdict: FAIL: wrong sum"
                )
            return (
                "```path:test_main.py\n"
                "from main import add\n\n"
                "def test_add():\n"
                "    assert add(1, 1) == 2\n"
                "```\n\nVerdict: PASS"
            )
        if "Role key: dev" in system:
            return DEV_CODE
        return MockLLM._default_response(system, messages)

    return responder


def make_pipeline(tmp_path, monkeypatch, responder):
    monkeypatch.delenv("WUKALA_MODEL", raising=False)
    monkeypatch.delenv("WUKALA_BASE_URL", raising=False)
    monkeypatch.chdir(tmp_path)
    cfg = load_config(tmp_path / "missing.json")
    return Pipeline(cfg, MockLLM(responder), runs_root=tmp_path / "runs")


def test_failing_tests_loop_back_to_dev_then_pass(tmp_path, monkeypatch):
    pipe = make_pipeline(tmp_path, monkeypatch, qa_responder(fail_times=1))
    state = pipe.start("calculator")
    assert state.status == "done"
    assert state.stages["build"].attempts == 2
    assert state.stages["qa"].attempts == 2
    log = (state.dir / "08-test-results.txt").read_text()
    assert "test_add" in log


def test_run_fails_after_max_fix_rounds(tmp_path, monkeypatch):
    pipe = make_pipeline(tmp_path, monkeypatch, qa_responder(fail_times=99))
    state = pipe.start("calculator")
    assert state.status == "failed"
    assert state.stages["build"].attempts == 4  # initial + 3 fix rounds


def test_green_tests_recorded(tmp_path, monkeypatch):
    pipe = make_pipeline(tmp_path, monkeypatch, qa_responder(fail_times=0))
    state = pipe.start("calculator")
    assert state.status == "done"
    assert state.stages["build"].attempts == 1
    assert (state.dir / "08-test-results.txt").exists()
