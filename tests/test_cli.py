import pytest

from wukala.cli import main
from wukala.config import load_config
from wukala.llm import MockLLM
from wukala.pipeline import Pipeline


def _seed_run(tmp_path, monkeypatch, idea, note=""):
    monkeypatch.delenv("WUKALA_MODEL", raising=False)
    monkeypatch.delenv("WUKALA_BASE_URL", raising=False)
    cfg = load_config(tmp_path / "missing.json")
    pipe = Pipeline(cfg, MockLLM(), runs_root=tmp_path / "runs")
    state = pipe.start(idea)
    if note:
        (state.dir / "note.txt").write_text(note, encoding="utf-8")
    return state


def test_list_with_status_and_text_filters(tmp_path, monkeypatch, capsys):
    first = _seed_run(tmp_path, monkeypatch, "متجر إلكتروني")
    second = _seed_run(tmp_path, monkeypatch, "حجز مواعيد", note="نسخة العرض")
    # break the second one to have two statuses
    from wukala.state import RunState

    broken = RunState.load(second.dir)
    broken.status = "failed"
    broken.save()

    monkeypatch.chdir(tmp_path)
    assert main(["list"]) == 0
    out = capsys.readouterr().out
    assert first.run_id in out and second.run_id in out

    assert main(["list", "--status", "failed"]) == 0
    out = capsys.readouterr().out
    assert second.run_id in out and first.run_id not in out

    assert main(["list", "--q", "العرض"]) == 0
    out = capsys.readouterr().out
    assert second.run_id in out and first.run_id not in out


def test_stats_command(tmp_path, monkeypatch, capsys):
    _seed_run(tmp_path, monkeypatch, "فكرة واحدة")
    monkeypatch.chdir(tmp_path)
    assert main(["stats"]) == 0
    out = capsys.readouterr().out
    assert "total runs: 1 (done 1" in out
    assert "success rate: 100%" in out
    assert "total tokens:" in out
    assert "avg run duration:" in out


def test_doctor_survives_a_blocked_llama_dll(monkeypatch, capsys):
    # Windows App Control blocks llama.dll with OSError: doctor must print
    # the Arabic hint and exit 0, not die with a traceback (M137)
    real_import = __builtins__["__import__"] if isinstance(__builtins__, dict) else __builtins__.__import__

    def fake_import(name, *args, **kwargs):
        if name == "llama_cpp" or name.startswith("llama_cpp."):
            raise OSError(4551, "blocked by policy")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr("builtins.__import__", fake_import)
    monkeypatch.delenv("WUKALA_BACKEND", raising=False)
    assert main(["doctor"]) == 0
    out = capsys.readouterr().out
    assert "Ollama" in out and "llama-cpp-python مش شغال" in out
