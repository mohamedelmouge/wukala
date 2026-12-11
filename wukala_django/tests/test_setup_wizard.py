"""First-run setup (ported from tests/test_init.py and tests/test_setupenv.py).

`wukala init` probes Ollama, picks a model and writes the config with the safe
defaults; `wukala setup` installs the Python libs and pulls the models. Both
are exercised against a stub Ollama server, so nothing here needs a real one.

The direct-GGUF step lives in its own file (tests/test_setup_direct.py); here
it is pinned out of the way so these tests never shell out to pip.
"""
import io
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from wk_core.config import load_config
from wk_core.initwiz import (
    build_config,
    normalize_base,
    probe_ollama,
    run_init,
    write_config,
)
from wk_core.setupenv import (
    DEFAULT_MODELS,
    REQUIREMENTS,
    configured_models,
    pip_command,
    run_setup,
)


class _OllamaStub(BaseHTTPRequestHandler):
    models = ["qwen2.5-coder:1.5b", "llama3.2:3b"]

    def do_GET(self):
        if self.path == "/api/tags":
            body = json.dumps({"models": [{"name": n} for n in self.models]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_response(404)
            self.end_headers()

    def log_message(self, *args):
        pass


@pytest.fixture
def ollama():
    srv = HTTPServer(("127.0.0.1", 0), _OllamaStub)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{srv.server_port}"
    srv.shutdown()


# -- init ------------------------------------------------------------------


def test_normalize_base():
    assert normalize_base("http://127.0.0.1:11434") == "http://127.0.0.1:11434"
    assert normalize_base("http://127.0.0.1:11434/") == "http://127.0.0.1:11434"
    assert normalize_base("http://127.0.0.1:11434/v1") == "http://127.0.0.1:11434"


def test_probe_lists_models(ollama):
    assert probe_ollama(ollama) == ["qwen2.5-coder:1.5b", "llama3.2:3b"]


def test_probe_unreachable():
    with pytest.raises(Exception):
        probe_ollama("http://127.0.0.1:1", timeout=0.5)


def test_build_config_loopback_and_secure_defaults():
    cfg = build_config("http://127.0.0.1:11434", "qwen2.5-coder:1.5b")
    assert cfg["endpoint"]["base_url"] == "http://127.0.0.1:11434/v1"
    assert cfg["models"]["default"] == "qwen2.5-coder:1.5b"
    # security posture: generated code never executes out of the box
    assert cfg["pipeline"]["run_tests"] is False
    assert cfg["pipeline"]["test_runner"] == "none"
    assert cfg["pipeline"]["allow_host_execution"] is False


def test_write_config_refuses_overwrite(tmp_path):
    path = tmp_path / "wukala.config.json"
    assert write_config(path, "http://127.0.0.1:11434", "m1") is True
    assert write_config(path, "http://127.0.0.1:11434", "m2") is False
    assert json.loads(path.read_text())["models"]["default"] == "m1"
    assert write_config(path, "http://127.0.0.1:11434", "m2", force=True) is True
    assert json.loads(path.read_text())["models"]["default"] == "m2"


def test_written_config_loads(tmp_path):
    path = tmp_path / "wukala.config.json"
    write_config(path, "http://127.0.0.1:11434", "qwen2.5-coder:1.5b")
    cfg = load_config(path)
    assert cfg.base_url == "http://127.0.0.1:11434/v1"
    assert cfg.model_for("dev") == "qwen2.5-coder:1.5b"
    assert cfg.model_for("qa") == "qwen2.5-coder:1.5b"


def test_run_init_end_to_end(ollama, tmp_path):
    path = tmp_path / "wukala.config.json"
    out = io.StringIO()
    rc = run_init(path, base_url=ollama, model="qwen2.5-coder:1.5b", out=out)
    assert rc == 0
    text = out.getvalue()
    assert "لقيت 2 موديل" in text
    assert "qwen2.5-coder:1.5b" in text
    assert path.exists()
    # second run without --force refuses
    out2 = io.StringIO()
    assert run_init(path, base_url=ollama, model="x", out=out2) == 1
    assert "--force" in out2.getvalue()


def test_run_init_single_model_autopicks(tmp_path):
    class OneModel(_OllamaStub):
        models = ["only-model:1b"]

    srv = HTTPServer(("127.0.0.1", 0), OneModel)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        out = io.StringIO()
        rc = run_init(
            tmp_path / "c.json",
            base_url=f"http://127.0.0.1:{srv.server_port}",
            out=out,
        )
        assert rc == 0
        assert "الموديل الوحيد" in out.getvalue()
        assert (
            json.loads((tmp_path / "c.json").read_text())["models"]["default"]
            == "only-model:1b"
        )
    finally:
        srv.shutdown()


class _Tty(io.StringIO):
    """A stdin stand-in that claims to be a terminal."""

    def isatty(self):
        return True


def test_run_init_bad_menu_choice_is_a_clear_error(ollama, tmp_path, monkeypatch):
    # typing letters at the model menu must not kill the wizard with a
    # ValueError traceback before it ever wrote a config
    path = tmp_path / "c.json"
    out = io.StringIO()
    monkeypatch.setattr(sys, "stdin", _Tty())
    rc = run_init(path, base_url=ollama, input_func=lambda prompt: "abc", out=out)
    assert rc == 1
    assert "مش رقم" in out.getvalue()
    assert not path.exists()


def test_run_init_menu_choice_picks_that_model(ollama, tmp_path, monkeypatch):
    path = tmp_path / "c.json"
    out = io.StringIO()
    monkeypatch.setattr(sys, "stdin", _Tty())
    rc = run_init(path, base_url=ollama, input_func=lambda prompt: "2", out=out)
    assert rc == 0
    assert json.loads(path.read_text())["models"]["default"] == "llama3.2:3b"


def test_write_config_failed_force_overwrite_keeps_old_file(tmp_path, monkeypatch):
    # the config is written to a temp file and renamed, so a failure while
    # --force overwrites it leaves the old working config in place
    path = tmp_path / "wukala.config.json"
    write_config(path, "http://127.0.0.1:11434", "m1")
    before = path.read_text()
    real = Path.write_text

    def boom(self, *a, **k):
        if self.name.endswith(".tmp"):
            raise OSError("disk full")
        return real(self, *a, **k)

    monkeypatch.setattr(Path, "write_text", boom)
    with pytest.raises(OSError):
        write_config(path, "http://127.0.0.1:11434", "m2", force=True)
    assert path.read_text() == before


def test_run_init_server_down(tmp_path):
    out = io.StringIO()
    rc = run_init(tmp_path / "c.json", base_url="http://127.0.0.1:1", out=out)
    assert rc == 1
    assert "مقدرتش أوصل" in out.getvalue()
    assert not (tmp_path / "c.json").exists()


# -- setup -----------------------------------------------------------------


class FakeProc:
    def __init__(self, returncode=0, stderr=""):
        self.returncode = returncode
        self.stderr = stderr


class FakeRunner:
    def __init__(self, fail_on=None):
        self.commands = []
        self.fail_on = fail_on or set()

    def __call__(self, cmd, capture_output=True, text=True):
        self.commands.append(cmd)
        key = cmd[0] if cmd[0] != "ollama" else f"ollama {cmd[1]}"
        if key in self.fail_on or " ".join(cmd) in self.fail_on:
            return FakeProc(1, "boom\nsome error tail")
        return FakeProc(0)


def test_requirements_file_lists_django():
    assert REQUIREMENTS.exists()
    text = REQUIREMENTS.read_text(encoding="utf-8")
    assert "Django==5.2.19" in text
    assert pip_command()[-2:] == ["-r", str(REQUIREMENTS)]


def test_configured_models_collects_default_roles_and_fallbacks():
    cfg = {
        "models": {"default": "qwen2.5-coder:1.5b", "dev": "deepseek-coder:1.3b"},
        "fallbacks": {"dev": ["qwen2.5-coder:1.5b", "llama3.2:1b"]},
    }
    names = configured_models(cfg)
    assert set(names) == {"qwen2.5-coder:1.5b", "deepseek-coder:1.3b", "llama3.2:1b"}
    assert configured_models(None) == DEFAULT_MODELS


def test_run_setup_pip_then_pulls(tmp_path, monkeypatch):
    monkeypatch.setattr("wk_core.setupenv.ollama_available", lambda: True)
    lines = []
    runner = FakeRunner()
    results = run_setup(
        models=["qwen2.5-coder:1.5b"],
        install_direct=False,
        runner=runner,
        out=lines.append,
    )
    assert results["python-libs"] == "اتثبتت"
    assert results["model:qwen2.5-coder:1.5b"] == "اتحمّل"
    assert runner.commands[0][1:4] == ["-m", "pip", "install"]
    assert runner.commands[1] == ["ollama", "pull", "qwen2.5-coder:1.5b"]


def test_run_setup_never_fails_over_the_direct_step(monkeypatch):
    # the direct step is optional: when its wheel will not install, setup says
    # so and carries on with Ollama instead of failing
    monkeypatch.setattr("wk_core.setupenv.ollama_available", lambda: True)
    monkeypatch.setattr("wk_core.setupenv.llama_cpp_installed", lambda: False)
    monkeypatch.setattr("wk_core.setupenv.detect_cuda_tag", lambda runner=None: "cpu")
    class PipFails(FakeRunner):
        def __call__(self, cmd, capture_output=True, text=True):
            self.commands.append(cmd)
            if "install" in cmd:  # the wheel will not install on this machine
                return FakeProc(1, "no matching distribution")
            return FakeProc(0)

    lines = []
    runner = PipFails()
    results = run_setup(
        models=["m"], install_python_libs=False, runner=runner, out=lines.append
    )
    assert results["direct"] == "اتخطّى (هيرجع لـ Ollama)"
    assert any("Ollama" in line for line in lines)
    assert results["model:m"] == "اتحمّل"


def test_run_setup_guides_when_ollama_missing(monkeypatch):
    monkeypatch.setattr("wk_core.setupenv.ollama_available", lambda: False)
    lines = []
    results = run_setup(
        models=["m"],
        install_python_libs=False,
        install_direct=False,
        runner=FakeRunner(),
        out=lines.append,
    )
    assert results["ollama"] == "مش متسطب"
    assert any("ollama.com/download" in l for l in lines)
    assert any("ollama pull m" in l for l in lines)


def test_run_setup_reports_failure_without_raising(monkeypatch):
    monkeypatch.setattr("wk_core.setupenv.ollama_available", lambda: True)
    lines = []
    runner = FakeRunner(fail_on={"ollama pull"})
    results = run_setup(
        models=["m"], install_direct=False, runner=runner, out=lines.append
    )
    assert results["model:m"] == "فشل التحميل"
    assert any("❌" in l for l in lines)


def test_run_setup_declined_confirm_skips_the_pull(monkeypatch):
    # setup asks before downloading models: an unannounced multi-GB pull is a
    # nasty surprise
    monkeypatch.setattr("wk_core.setupenv.ollama_available", lambda: True)
    lines = []
    runner = FakeRunner()
    results = run_setup(
        models=["m"],
        install_python_libs=False,
        install_direct=False,
        runner=runner,
        out=lines.append,
        confirm=lambda wanted: False,
    )
    assert results["models"] == "اتخطّى باختيارك"
    assert not any("pull" in " ".join(c) for c in runner.commands)
    assert any("wukala init" in l for l in lines)


def test_run_setup_accepted_confirm_pulls(monkeypatch):
    monkeypatch.setattr("wk_core.setupenv.ollama_available", lambda: True)
    runner = FakeRunner()
    results = run_setup(
        models=["m"],
        install_python_libs=False,
        install_direct=False,
        runner=runner,
        out=lambda l: None,
        confirm=lambda wanted: True,
    )
    assert results["model:m"] == "اتحمّل"
    assert runner.commands[0] == ["ollama", "pull", "m"]


def test_run_setup_no_confirm_keeps_old_behavior(monkeypatch):
    monkeypatch.setattr("wk_core.setupenv.ollama_available", lambda: True)
    runner = FakeRunner()
    results = run_setup(
        models=["m"],
        install_python_libs=False,
        install_direct=False,
        runner=runner,
        out=lambda l: None,
    )
    assert results["model:m"] == "اتحمّل"


# -- both through the entry point -----------------------------------------


def test_init_is_reachable_through_the_entry_point(ollama, tmp_path):
    from io import StringIO

    from django.core.management import call_command

    path = tmp_path / "c.json"
    call_command(
        "wukala", "init", "--base-url", ollama, "--model", "qwen2.5-coder:1.5b",
        "--config", str(path), stdout=StringIO(),
    )
    assert json.loads(path.read_text())["models"]["default"] == "qwen2.5-coder:1.5b"


def test_setup_is_reachable_through_the_entry_point(monkeypatch):
    from io import StringIO

    from django.core.management import call_command

    # already installed and loadable: no pip runs in a test
    monkeypatch.setattr("wk_core.setupenv.llama_cpp_installed", lambda: True)
    monkeypatch.setattr("wk_core.setupenv.llama_cpp_loadable", lambda: True)
    out = StringIO()
    call_command("wukala", "setup", "--no-libs", "--no-models", stdout=out)
    text = out.getvalue()
    assert "الموديل المباشر جاهز" in text
    assert "البيئة جاهزة" in text
