"""The entry point and the small commands (ported from the original's
test_cli.py, test_serve_default.py, test_speed.py, test_packaging.py and
test_budget_doc.py).

The original drove `python3 -m wukala <command>`. This build's entry point is
`python3 manage.py wukala <command>`, which forwards to the management command
behind each name, so these tests call the commands the same way a person would
and read their output.

Two translations are marked where they happen: the original's `serve` picked
between two servers and this build ships one (the stdlib server is the
reference), and the original's packaging test read pyproject.toml for a console
script where this build ships manage.py.
"""
import json
import subprocess
import sys
from io import StringIO
from pathlib import Path

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from wk_core.config import load_config
from wk_core.llm import LLMError, MockLLM
from wk_core.speed import advice_ar, classify
from wk_runs.engine import Pipeline

ROOT = Path(__file__).resolve().parent.parent


def _seed_run(tmp_path, idea, note=""):
    cfg = load_config(tmp_path / "missing.json")
    run = Pipeline(cfg, MockLLM(), runs_root=tmp_path / "runs").start(idea)
    if note:
        (run.dir / "note.txt").write_text(note, encoding="utf-8")
    return run


def _out(command, *args):
    buf = StringIO()
    call_command(command, *args, stdout=buf)
    return buf.getvalue()


# -- list ------------------------------------------------------------------


def test_list_with_status_and_text_filters(tmp_path, db):
    first = _seed_run(tmp_path, "متجر إلكتروني")
    second = _seed_run(tmp_path, "حجز مواعيد", note="نسخة العرض")
    # break the second one to have two statuses
    second.status = "failed"
    second.save()

    out = _out("wukala_runs")
    assert first.run_id in out and second.run_id in out

    out = _out("wukala_runs", "--status", "failed")
    assert second.run_id in out and first.run_id not in out

    # --q searches the note as well as the idea, like the original
    out = _out("wukala_runs", "--q", "العرض")
    assert second.run_id in out and first.run_id not in out


# -- stats -----------------------------------------------------------------


def test_stats_command(tmp_path, db):
    _seed_run(tmp_path, "فكرة واحدة")
    out = _out("wukala_stats")
    assert "total runs: 1 (done 1" in out
    assert "success rate: 100%" in out
    assert "total tokens:" in out
    assert "avg run duration:" in out


def test_stats_is_reachable_through_the_entry_point(tmp_path, db):
    _seed_run(tmp_path, "فكرة")
    out = _out("wukala", "stats")
    assert "total runs: 1 (done 1" in out


# -- doctor ----------------------------------------------------------------


class _FakeClient:
    def __init__(self, *a, **k):
        pass

    def list_models(self):
        return ["qwen3.5:4b"]


def _ollama_config(tmp_path, monkeypatch):
    """A config whose endpoint is the Ollama server, not the direct backend -
    the GPU advice and the reachability check belong to that branch."""
    path = tmp_path / "c.json"
    path.write_text(
        json.dumps({"endpoint": {"base_url": "http://127.0.0.1:11434/v1", "backend": "ollama"}}),
        encoding="utf-8",
    )
    return str(path)


def test_doctor_states_the_python_it_runs_on(monkeypatch, db, tmp_path):
    """He is on 3.15 on Windows, where Django's own metadata stops at 3.14.
    doctor says which Python is running and which range was actually tested,
    so nobody has to guess from a traceback."""
    monkeypatch.setattr(
        "wk_runs.management.commands.wukala_doctor.OpenAICompatibleClient", _FakeClient
    )
    out = _out("wukala_doctor", "--config", _ollama_config(tmp_path, monkeypatch))
    assert "بايثون:" in out
    assert "3.10 - 3.15" in out


def test_python_line_warns_only_above_the_tested_range():
    from wk_runs.management.commands.wukala_doctor import (
        MAX_PYTHON,
        MIN_PYTHON,
        python_line,
    )

    inside = python_line((MAX_PYTHON[0], MAX_PYTHON[1], 0))
    assert "بايثون: 3.15.0" in inside and "أحدث" not in inside
    above = python_line((MAX_PYTHON[0], MAX_PYTHON[1] + 1, 0))
    assert "أحدث" in above and "pytest" in above
    older = python_line((MIN_PYTHON[0], MIN_PYTHON[1] - 1, 0))
    assert "أحدث" not in older


def test_doctor_prints_gpu_advice(monkeypatch, db, tmp_path):
    monkeypatch.setattr(
        "wk_runs.management.commands.wukala_doctor.OpenAICompatibleClient", _FakeClient
    )
    monkeypatch.setattr(
        "wk_core.speed.fetch_ps",
        lambda base_url, timeout=3.0: [
            {"name": "qwen3.5:4b", "size": 4000, "size_vram": 0}
        ],
    )
    out = _out("wukala_doctor", "--config", _ollama_config(tmp_path, monkeypatch))
    assert "GPU:" in out
    assert "CPU" in out


def test_doctor_survives_a_speed_probe_that_fails(monkeypatch, db, tmp_path):
    """The original guarded a blocked llama.dll here: doctor must say what is
    wrong in Arabic and keep going instead of dying with a traceback. This
    build has no direct-GGUF branch (nothing imports llama_cpp), so the probe
    that can fail is /api/ps - same rule, the failure has to be graceful."""
    monkeypatch.setattr(
        "wk_runs.management.commands.wukala_doctor.OpenAICompatibleClient", _FakeClient
    )

    def boom(base_url, timeout=3.0):
        raise OSError(4551, "blocked by policy")

    monkeypatch.setattr("wk_core.speed.fetch_ps", boom)
    out = _out("wukala_doctor", "--config", _ollama_config(tmp_path, monkeypatch))
    assert "Ollama" in out or "OK:" in out
    assert "مقدرتش أقرا /api/ps" in out


def test_doctor_survives_a_blocked_llama_dll(monkeypatch, db, tmp_path):
    """The original's own test, restored now that the direct backend is here: a
    Windows App Control policy blocks llama.dll with OSError, and doctor must
    print the Arabic hint and exit 0 instead of dying with a traceback."""
    real_import = __builtins__["__import__"] if isinstance(__builtins__, dict) else __builtins__.__import__

    def fake_import(name, *args, **kwargs):
        if name == "llama_cpp" or name.startswith("llama_cpp."):
            raise OSError(4551, "blocked by policy")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr("builtins.__import__", fake_import)
    monkeypatch.delenv("WUKALA_BACKEND", raising=False)
    out = _out("wukala_doctor", "--config", str(tmp_path / "missing.json"))
    assert "Ollama" in out and "llama-cpp-python مش شغال" in out


# -- bench -----------------------------------------------------------------


def test_bench_reports_a_dead_model_server_without_a_traceback(tmp_path, db, monkeypatch):
    run = _seed_run(tmp_path, "فكرة")

    def boom(*args, **kwargs):
        raise LLMError("cannot reach model server at http://127.0.0.1:9/v1")

    monkeypatch.setattr("wk_runs.bench.run_bench", boom)
    with pytest.raises(CommandError) as exc:
        call_command("wukala_bench", run.run_id, "--provider", "mock", stdout=StringIO())
    text = str(exc.value)
    assert "الاتصال فشل" in text
    assert "python3 manage.py wukala_doctor" in text


# -- serve -----------------------------------------------------------------


def _dispatch(monkeypatch, argv):
    called = {}
    monkeypatch.setattr(
        "wk_runs.management.commands.wukala.call_command",
        lambda target, *a, **k: called.setdefault("target", target),
    )
    call_command("wukala", *argv, stdout=StringIO())
    return called


def test_serve_defaults_to_the_django_server(monkeypatch, db, tmp_path):
    assert _dispatch(monkeypatch, ["serve"]) == {"target": "wukala_serve"}


def test_serve_django_alias_still_accepted(monkeypatch, db, tmp_path):
    # the original's --django flag is what this build does by default
    called = {}
    monkeypatch.setattr(
        "wk_runs.management.commands.wukala.call_command",
        lambda target, *a, **k: called.setdefault("args", (target, tuple(a))),
    )
    call_command("wukala", "serve", "--django", stdout=StringIO())
    assert called["args"][0] == "wukala_serve"
    assert "--django" in called["args"][1]


def test_serve_legacy_is_named_as_missing(db):
    # translation: the original had a second server to fall back to; here the
    # stdlib server is only the reference, so --legacy has to say so instead
    # of silently serving something else
    with pytest.raises(CommandError) as exc:
        call_command("wukala_serve", "--legacy", stdout=StringIO())
    assert "serve --legacy" in str(exc.value)


# -- speed -----------------------------------------------------------------


def test_cpu_partial_gpu():
    rows = classify([
        {"name": "a", "size": 4000, "size_vram": 0},
        {"name": "b", "size": 4000, "size_vram": 2000},
        {"name": "c", "size": 4000, "size_vram": 4000},
    ])
    assert [r["verdict"] for r in rows] == ["cpu", "partial", "gpu"]
    assert rows[1]["gpu_pct"] == 50
    text = " ".join(advice_ar(rows))
    assert "CPU" in text and "smoke --fast" in text


def test_empty_list_says_nothing_loaded():
    assert "مفيش موديل" in advice_ar([])[0]


# -- packaging -------------------------------------------------------------


def test_manage_py_is_the_entry_point():
    # translation of the original's console-script check: the thing a person
    # types is manage.py, and it has to reach the same commands
    assert (ROOT / "manage.py").exists()
    out = subprocess.run(
        [sys.executable, "manage.py", "wukala", "help"],
        capture_output=True, text=True, timeout=60, cwd=ROOT,
    )
    assert out.returncode == 0
    for word in ("run", "serve", "doctor", "stats"):
        assert word in out.stdout


def test_runs_folder_is_cwd_relative_not_install_relative():
    # same source check the original made on its cli: the default has to be
    # "runs" under whatever folder the command was started from, never a path
    # buried next to the installed package
    src = (ROOT / "config" / "settings.py").read_text(encoding="utf-8")
    assert 'os.environ.get("WUKALA_RUNS_DIR", "runs")' in src


# -- the fast profile's budget doc ----------------------------------------


def test_budget_doc_lists_every_fast_flag():
    from wk_runs.smoke import FAST_FLAGS

    text = (ROOT / "README.md").read_text(encoding="utf-8")
    for key in FAST_FLAGS:
        assert key in text, f"fast-profile flag {key} missing from README.md"


def test_budget_doc_has_fast_profile_block():
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    assert '"pipeline"' in text
    assert "design_debate" in text
