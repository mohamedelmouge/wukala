"""The test runner (ported from tests/test_testrunner.py).

Executing generated tests is executing generated code, so the stock config
executes nothing and says SKIPPED in the log. Docker is the isolated path: the
isolation flags live in code and a custom test_command can only replace what
runs inside the container. Host execution needs its own second opt-in, and a
timed-out container is force-removed because killing the docker CLI does not
stop it.
"""
import json
import shutil

import pytest

from wk_core.config import load_config
from wk_core.llm import MockLLM
from wk_runs import engine as engine_mod
from wk_runs.engine import Pipeline

pytestmark = pytest.mark.skipif(shutil.which("python3") is None, reason="no python")


DEV_CODE = "```path:main.py\ndef add(a, b):\n    return a + b\n```\n"

HOST_EXEC = {"run_tests": True, "test_runner": "host", "allow_host_execution": True}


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
            # evolve cosmetically per rebuild: the round cap, not the
            # fix-loop stabilizer, decides the failing loops
            state["dev"] = state.get("dev", 0) + 1
            return DEV_CODE.replace(
                "def add(a, b):", f"# attempt {state['dev']}\ndef add(a, b):"
            )
        return MockLLM._default_response(system, messages)

    return responder


def make_pipeline(tmp_path, monkeypatch, responder=None, pipeline_cfg=None):
    monkeypatch.delenv("WUKALA_MODEL", raising=False)
    monkeypatch.delenv("WUKALA_BASE_URL", raising=False)
    monkeypatch.chdir(tmp_path)
    cfg_file = tmp_path / "c.json"
    cfg_file.write_text(
        json.dumps({"pipeline": HOST_EXEC if pipeline_cfg is None else pipeline_cfg})
    )
    return Pipeline(
        load_config(cfg_file),
        MockLLM(responder or qa_responder(0)),
        runs_root=tmp_path / "runs",
    )


def test_failing_tests_loop_back_to_dev_then_pass(tmp_path, monkeypatch):
    pipe = make_pipeline(tmp_path, monkeypatch, qa_responder(fail_times=1))
    run = pipe.start("calculator")
    assert run.status == "done"
    assert run.stage_map["build"].attempts == 2
    assert run.stage_map["qa"].attempts == 2
    log = (run.dir / "08-test-results.txt").read_text()
    assert "test_add" in log


def test_run_fails_after_max_fix_rounds(tmp_path, monkeypatch):
    pipe = make_pipeline(tmp_path, monkeypatch, qa_responder(fail_times=99))
    run = pipe.start("calculator")
    assert run.status == "failed"
    assert run.stage_map["build"].attempts == 4  # initial + 3 fix rounds


def test_green_tests_recorded(tmp_path, monkeypatch):
    pipe = make_pipeline(tmp_path, monkeypatch, qa_responder(fail_times=0))
    run = pipe.start("calculator")
    assert run.status == "done"
    assert run.stage_map["build"].attempts == 1
    assert (run.dir / "08-test-results.txt").exists()


# -- security defaults -------------------------------------------------------


def test_execution_skipped_by_default(tmp_path, monkeypatch):
    """With a stock config nothing is executed; the run completes and the log
    says SKIPPED, never passed."""
    pipe = make_pipeline(tmp_path, monkeypatch, pipeline_cfg={})
    run = pipe.start("calculator")
    assert run.status == "done"
    assert run.stage_map["build"].attempts == 1  # no fix loop without execution
    log = (run.dir / "08-test-results.txt").read_text()
    assert "SKIPPED" in log
    assert "passed" not in log.lower()


def test_host_runner_requires_explicit_flag(tmp_path, monkeypatch):
    pipe = make_pipeline(
        tmp_path,
        monkeypatch,
        pipeline_cfg={"run_tests": True, "test_runner": "host"},  # no allow_host_execution
    )
    run = pipe.start("calculator")
    assert run.status == "done"
    log = (run.dir / "08-test-results.txt").read_text()
    assert "SKIPPED" in log
    assert "allow_host_execution" in log


def test_docker_runner_missing_docker_skips(tmp_path, monkeypatch):
    monkeypatch.setattr(engine_mod.shutil, "which", lambda name: None)
    pipe = make_pipeline(
        tmp_path, monkeypatch, pipeline_cfg={"run_tests": True, "test_runner": "docker"}
    )
    run = pipe.start("calculator")
    assert run.status == "done"
    log = (run.dir / "08-test-results.txt").read_text()
    assert "SKIPPED" in log
    assert "docker" in log


def _fake_docker_run(monkeypatch):
    """Capture the exact argv the docker runner would execute."""
    calls = []

    class Proc:
        returncode = 0
        stdout = "Ran 1 test\nOK\n"
        stderr = ""

    monkeypatch.setattr(engine_mod.shutil, "which", lambda name: "/usr/bin/docker")

    def _run(cmd, **kw):
        # the security checklist's optional scanners also see "installed"
        # tools under this fake; only record the docker runner's own argv
        if "docker" in str(cmd[0]):
            calls.append(cmd)
        return Proc()

    monkeypatch.setattr(engine_mod.subprocess, "run", _run)
    return calls


DOCKER_EXEC = {"run_tests": True, "test_runner": "docker"}


def test_docker_cmd_flags_fixed_in_code(tmp_path, monkeypatch):
    """A custom test_command must not be able to drop the isolation flags."""
    calls = _fake_docker_run(monkeypatch)
    cfg = dict(DOCKER_EXEC)
    cfg["test_command"] = ["--privileged", "python", "-m", "pytest"]
    pipe = make_pipeline(tmp_path, monkeypatch, pipeline_cfg=cfg)
    run = pipe.start("calculator")
    assert run.status == "done"
    assert len(calls) == 1
    cmd = calls[0]
    image_i = cmd.index("python:3.11-slim")
    prefix = cmd[:image_i]
    for flag in ("--network", "none", "--read-only", "--tmpfs", "/tmp:rw,noexec"):
        assert flag in prefix
    for flag in ("--memory", "512m", "--cpus", "2", "--pids-limit", "256",
                 "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
                 "--user", "65534:65534"):
        assert flag in prefix
    assert f"{(run.dir / 'deliverable').resolve()}:/work:ro" in prefix
    # the custom command lands only AFTER the image name
    assert cmd[image_i + 1:] == ["--privileged", "python", "-m", "pytest"]


def test_docker_default_cmd_when_unset(tmp_path, monkeypatch):
    calls = _fake_docker_run(monkeypatch)
    pipe = make_pipeline(tmp_path, monkeypatch, pipeline_cfg=dict(DOCKER_EXEC))
    pipe.start("calculator")
    cmd = calls[0]
    image_i = cmd.index("python:3.11-slim")
    assert cmd[image_i + 1:] == [
        "python", "-m", "unittest", "discover", "-s", ".", "-p", "test_*.py"
    ]


def test_docker_test_command_accepts_string(tmp_path, monkeypatch):
    calls = _fake_docker_run(monkeypatch)
    cfg = dict(DOCKER_EXEC)
    cfg["test_command"] = "python -m pytest -q"
    pipe = make_pipeline(tmp_path, monkeypatch, pipeline_cfg=cfg)
    pipe.start("calculator")
    cmd = calls[0]
    image_i = cmd.index("python:3.11-slim")
    assert cmd[image_i + 1:] == ["python", "-m", "pytest", "-q"]


def test_docker_timeout_force_removes_container(tmp_path, monkeypatch):
    """Killing the docker CLI on timeout does NOT stop the container - the
    runner names it and force-removes it."""
    monkeypatch.setattr(engine_mod.shutil, "which", lambda name: "/usr/bin/docker")
    calls = []

    def _run(cmd, **kw):
        calls.append(cmd)
        if cmd[1] == "run":
            raise engine_mod.subprocess.TimeoutExpired(cmd, 300)

        class P:
            returncode = 0
            stdout = ""
            stderr = ""

        return P()

    monkeypatch.setattr(engine_mod.subprocess, "run", _run)
    pipe = make_pipeline(tmp_path, monkeypatch, qa_responder(0), dict(DOCKER_EXEC))
    run = pipe.start("calculator")
    # every attempt times out, so the fix loop exhausts and the run fails
    assert run.status == "failed"
    rm_calls = [c for c in calls if c[1:3] == ["rm", "-f"]]
    assert len(rm_calls) >= 1
    for c in rm_calls:
        assert c[3].startswith("wukala-test-")
    run_calls = [c for c in calls if c[1] == "run"]
    assert all("--name" in c for c in run_calls)
