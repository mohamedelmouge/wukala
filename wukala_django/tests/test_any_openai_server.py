"""The setup wizard works with any OpenAI-compatible local server, not just Ollama.

Mohamed sent a reel about Magnitude (magnitudedev/magnitude, Apache-2.0), a local
inference engine that spreads a model across GPU, RAM and SSD, and whose own docs
say "anything else works through the OpenAI-compatible API". Wukala's pipeline
already talks that API - its wizard was the part that assumed Ollama, probing
only `/api/tags` and telling a Magnitude user to "run ollama serve".

These tests pin the fallback: Ollama first (unchanged), then `/v1/models`.
"""
import json
from pathlib import Path

import pytest

from wk_core import initwiz


class _Resp:
    def __init__(self, payload):
        self._body = payload if isinstance(payload, bytes) else json.dumps(payload).encode()

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_probe_openai_reads_a_model_list(monkeypatch):
    seen = {}

    def fake_urlopen(req, timeout=3.0):
        seen["url"] = req.full_url
        return _Resp({"object": "list", "data": [{"id": "qwen3.8-flash"}, {"id": "inkling-2-mini"}]})

    monkeypatch.setattr(initwiz.urllib.request, "urlopen", fake_urlopen)
    assert initwiz.probe_openai("http://127.0.0.1:8080/v1") == ["qwen3.8-flash", "inkling-2-mini"]
    assert seen["url"] == "http://127.0.0.1:8080/v1/models"


def test_probe_openai_is_tolerant_of_junk(monkeypatch):
    monkeypatch.setattr(initwiz.urllib.request, "urlopen", lambda req, timeout=3.0: _Resp(b"not json"))
    with pytest.raises(Exception):
        initwiz.probe_openai("http://x")
    monkeypatch.setattr(
        initwiz.urllib.request, "urlopen", lambda req, timeout=3.0: _Resp({"data": "nope"})
    )
    with pytest.raises(ValueError):
        initwiz.probe_openai("http://x")
    monkeypatch.setattr(
        initwiz.urllib.request,
        "urlopen",
        lambda req, timeout=3.0: _Resp({"data": [{"id": ""}, {}, "x", {"id": "ok"}]}),
    )
    assert initwiz.probe_openai("http://x") == ["ok"]


def test_the_wizard_falls_back_to_an_openai_server(monkeypatch, tmp_path):
    def no_ollama(base_url, timeout=3.0):
        raise OSError("connection refused")

    monkeypatch.setattr(initwiz, "probe_ollama", no_ollama)
    monkeypatch.setattr(initwiz, "probe_openai", lambda base_url, timeout=3.0: ["qwen3.8-flash"])
    target = tmp_path / "wukala.config.json"
    from io import StringIO

    out = StringIO()
    rc = initwiz.run_init(target, base_url="http://127.0.0.1:8080", out=out)
    assert rc == 0
    written = json.loads(target.read_text(encoding="utf-8"))
    assert written["endpoint"]["base_url"] == "http://127.0.0.1:8080/v1"
    assert written["models"]["default"] == "qwen3.8-flash"
    text = out.getvalue()
    assert "متوافق مع OpenAI" in text


def test_the_wizard_still_prefers_ollama_when_it_answers(monkeypatch, tmp_path):
    monkeypatch.setattr(initwiz, "probe_ollama", lambda base_url, timeout=3.0: ["qwen2.5-coder:1.5b"])
    monkeypatch.setattr(
        initwiz, "probe_openai", lambda base_url, timeout=3.0: pytest.fail("should not be asked")
    )
    target = tmp_path / "c.json"
    from io import StringIO

    assert initwiz.run_init(target, out=StringIO()) == 0
    written = json.loads(target.read_text(encoding="utf-8"))
    assert written["models"]["default"] == "qwen2.5-coder:1.5b"
    assert written["endpoint"]["base_url"] == "http://127.0.0.1:11434/v1"


def test_nothing_listening_is_still_a_clear_failure(monkeypatch, tmp_path):
    def refused(*a, **k):
        raise OSError("connection refused")

    monkeypatch.setattr(initwiz, "probe_ollama", refused)
    monkeypatch.setattr(initwiz, "probe_openai", refused)
    from io import StringIO

    out = StringIO()
    assert initwiz.run_init(tmp_path / "c.json", out=out) == 1
    assert "مقدرتش أوصل لسيرفر موديلات" in out.getvalue()
    assert not (tmp_path / "c.json").exists()


def test_a_server_config_is_not_read_as_load_a_gguf_yourself(monkeypatch, tmp_path):
    """The load-bearing part: a loopback base_url means "direct GGUF" by
    default, so the wizard has to spell out the backend or the run never
    reaches the server it was just pointed at."""
    from wk_core import direct
    from wk_core.config import Config
    from wk_core.llm import OpenAICompatibleClient

    def no_ollama(base_url, timeout=3.0):
        raise OSError("connection refused")

    monkeypatch.setattr(initwiz, "probe_ollama", no_ollama)
    monkeypatch.setattr(initwiz, "probe_openai", lambda base_url, timeout=3.0: ["qwen3.8-flash"])
    monkeypatch.delenv("WUKALA_BACKEND", raising=False)
    target = tmp_path / "wukala.config.json"
    from io import StringIO

    assert initwiz.run_init(target, base_url="http://127.0.0.1:8080", out=StringIO()) == 0

    cfg = Config(raw=json.loads(target.read_text(encoding="utf-8")))
    assert cfg.raw["endpoint"]["backend"] == "openai"
    assert not direct.wants_direct(cfg)
    monkeypatch.setitem(__import__("sys").modules, "llama_cpp", None)
    assert isinstance(direct.make_client(cfg, warn=lambda *_: None), OpenAICompatibleClient)


def test_an_ollama_config_stays_exactly_as_it_was(monkeypatch, tmp_path):
    """Ollama keeps the old shape: no backend key, so the default stands."""
    monkeypatch.setattr(initwiz, "probe_ollama", lambda base_url, timeout=3.0: ["qwen3.5:4b"])
    target = tmp_path / "c.json"
    from io import StringIO

    assert initwiz.run_init(target, out=StringIO()) == 0
    endpoint = json.loads(target.read_text(encoding="utf-8"))["endpoint"]
    assert endpoint == {"base_url": "http://127.0.0.1:11434/v1", "api_key": "ollama"}
