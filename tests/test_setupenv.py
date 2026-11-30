"""M42: install-once packaging - requirements file + environment setup."""
import json
from pathlib import Path

import pytest

from wukala.setupenv import (
    DEFAULT_MODELS,
    REQUIREMENTS,
    configured_models,
    pip_command,
    run_setup,
)


class FakeProc:
    def __init__(self, returncode=0, stderr=""):
        self.returncode = returncode
        self.stderr = stderr


class FakeRunner:
    def __init__(self, fail_on=None):
        self.commands = []
        self.fail_on = fail_on or set()

    def __call__(self, cmd, capture_output=False, text=False):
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
    monkeypatch.setattr("wukala.setupenv.ollama_available", lambda: True)
    lines = []
    runner = FakeRunner()
    results = run_setup(models=["qwen2.5-coder:1.5b"], install_direct=False, runner=runner, out=lines.append)
    assert results["python-libs"] == "اتثبتت"
    assert results["model:qwen2.5-coder:1.5b"] == "اتحمّل"
    assert runner.commands[0][1:4] == ["-m", "pip", "install"]
    assert runner.commands[1] == ["ollama", "pull", "qwen2.5-coder:1.5b"]


def test_run_setup_guides_when_ollama_missing(monkeypatch):
    monkeypatch.setattr("wukala.setupenv.ollama_available", lambda: False)
    lines = []
    results = run_setup(models=["m"], install_python_libs=False,
                        runner=FakeRunner(), out=lines.append)
    assert results["ollama"] == "مش متسطب"
    assert any("ollama.com/download" in l for l in lines)
    assert any("ollama pull m" in l for l in lines)


def test_run_setup_reports_failure_without_raising(monkeypatch):
    monkeypatch.setattr("wukala.setupenv.ollama_available", lambda: True)
    lines = []
    runner = FakeRunner(fail_on={"ollama pull"})
    results = run_setup(models=["m"], install_direct=False, runner=runner, out=lines.append)
    assert results["model:m"] == "فشل التحميل"
    assert any("⚠️" in l for l in lines)


# ---------------------------------------------------------------------------
# M88: setup asks before downloading models (user feedback: the silent
# multi-GB pull was a nasty surprise)


def test_run_setup_declined_confirm_skips_the_pull(monkeypatch):
    monkeypatch.setattr("wukala.setupenv.ollama_available", lambda: True)
    lines = []
    runner = FakeRunner()
    results = run_setup(
        models=["m"],
        install_python_libs=False, install_direct=False,
        runner=runner,
        out=lines.append,
        confirm=lambda wanted: False,
    )
    assert results["models"] == "اتخطّى باختيارك"
    assert not any("pull" in " ".join(c) for c in runner.commands)
    assert any("wukala init" in l for l in lines)


def test_run_setup_accepted_confirm_pulls(monkeypatch):
    monkeypatch.setattr("wukala.setupenv.ollama_available", lambda: True)
    runner = FakeRunner()
    results = run_setup(
        models=["m"],
        install_python_libs=False, install_direct=False,
        runner=runner,
        out=lambda l: None,
        confirm=lambda wanted: True,
    )
    assert results["model:m"] == "اتحمّل"
    assert runner.commands[0] == ["ollama", "pull", "m"]


def test_run_setup_no_confirm_keeps_old_behavior(monkeypatch):
    monkeypatch.setattr("wukala.setupenv.ollama_available", lambda: True)
    runner = FakeRunner()
    results = run_setup(
        models=["m"], install_python_libs=False,
        runner=runner, out=lambda l: None,
    )
    assert results["model:m"] == "اتحمّل"
