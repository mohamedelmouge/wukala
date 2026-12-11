"""The direct GGUF backend (ported from tests/test_direct.py).

Ollama keeps each model as a plain GGUF blob; this client runs that blob
in-process through llama-cpp-python, with the same chat() surface as the
OpenAI-compatible client. Direct is the default for a local endpoint.

llama-cpp-python is optional. The import is lazy, and a missing package or a
native library the OS refuses to load (Windows App Control answers with
OSError) both fall back to the Ollama server with one Arabic warning - never a
traceback, never a suggestion to weaken the policy.
"""
import json
import sys
import types

import pytest

from wk_core import direct
from wk_core.config import Config
from wk_core.llm import LLMError, OpenAICompatibleClient


def _fake_ollama(tmp_path):
    blobs = tmp_path / "blobs"
    blobs.mkdir()
    (blobs / "sha256-abc").write_bytes(b"GGUF")
    mf = tmp_path / "manifests" / "registry.ollama.ai" / "library" / "qwen2.5-coder" / "1.5b"
    mf.parent.mkdir(parents=True)
    mf.write_text(json.dumps({"layers": [
        {"mediaType": "application/vnd.ollama.image.model", "digest": "sha256:abc"},
        {"mediaType": "application/vnd.ollama.image.template", "digest": "sha256:zzz"},
    ]}))
    return tmp_path


def test_finds_blob_and_resolves_names(tmp_path):
    d = _fake_ollama(tmp_path)
    found = direct.list_ollama_models(d)
    assert list(found) == ["qwen2.5-coder:1.5b"]
    assert direct.resolve_model("qwen2.5-coder:1.5b", d).name == "sha256-abc"
    with pytest.raises(LLMError):
        direct.resolve_model("nope:1b", d)


def test_chat_uses_in_process_model_and_caches(tmp_path, monkeypatch):
    d = _fake_ollama(tmp_path)
    made = []

    class FakeLlama:
        def __init__(self, model_path, n_gpu_layers, n_ctx, verbose):
            made.append((model_path, n_gpu_layers))

        def create_chat_completion(self, messages, temperature, stream=False, **kw):
            if stream:
                return iter([{"choices": [{"delta": {"content": "he"}}]},
                             {"choices": [{"delta": {"content": "llo"}}]}])
            return {"choices": [{"message": {"content": "hi"}}],
                    "usage": {"prompt_tokens": 3, "completion_tokens": 1}}

    monkeypatch.setitem(sys.modules, "llama_cpp", types.SimpleNamespace(Llama=FakeLlama))
    monkeypatch.setitem(direct._loaded, "key", None)
    c = direct.DirectClient(models_dir=d)
    msgs = [{"role": "user", "content": "x"}]
    assert c.chat("qwen2.5-coder:1.5b", msgs) == "hi"
    seen = []
    assert c.chat("qwen2.5-coder:1.5b", msgs, on_chunk=seen.append) == "hello"
    assert seen[-1] == "hello" and len(made) == 1 and made[0][1] == -1
    assert c.usage_log[0]["prompt_tokens"] == 3


def test_falls_back_to_ollama_when_lib_missing(monkeypatch):
    monkeypatch.setitem(sys.modules, "llama_cpp", None)
    cfg = Config()
    cfg.raw["endpoint"]["backend"] = "direct"
    warned = []
    client = direct.make_client(cfg, warn=warned.append)
    assert isinstance(client, OpenAICompatibleClient) and warned


def test_default_is_direct_for_local_endpoint_and_ollama_for_remote(monkeypatch):
    monkeypatch.delenv("WUKALA_BACKEND", raising=False)
    monkeypatch.delenv("WUKALA_BASE_URL", raising=False)
    cfg = Config()
    assert direct.wants_direct(cfg)
    cfg.raw["endpoint"]["backend"] = "ollama"
    assert not direct.wants_direct(cfg)
    cfg.raw["endpoint"]["backend"] = ""
    cfg.raw["endpoint"]["base_url"] = "http://gpu-box.example:8000/v1"
    assert not direct.wants_direct(cfg)
    monkeypatch.setenv("WUKALA_BACKEND", "direct")
    assert direct.wants_direct(cfg)


def test_default_without_library_falls_back_quietly_once(monkeypatch):
    monkeypatch.delenv("WUKALA_BACKEND", raising=False)
    monkeypatch.setitem(sys.modules, "llama_cpp", None)
    direct._warned.clear()
    warned = []
    c1 = direct.make_client(Config(), warn=warned.append)
    c2 = direct.make_client(Config(), warn=warned.append)
    assert isinstance(c1, OpenAICompatibleClient) and isinstance(c2, OpenAICompatibleClient)
    assert len(warned) == 1


def _import_blocked(monkeypatch, exc):
    real_import = __builtins__["__import__"] if isinstance(__builtins__, dict) else __builtins__.__import__

    def fake_import(name, *args, **kwargs):
        if name == "llama_cpp" or name.startswith("llama_cpp."):
            raise exc
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr("builtins.__import__", fake_import)


def test_oserror_from_blocked_dll_falls_back_to_ollama(monkeypatch):
    # Windows App Control blocks llama.dll with OSError (WinError 4551): same
    # graceful fallback as a missing package, never a traceback
    _import_blocked(monkeypatch, OSError(4551, "blocked by policy"))
    direct._warned.clear()
    cfg = Config()
    cfg.raw["endpoint"]["backend"] = "direct"
    warned = []
    client = direct.make_client(cfg, warn=warned.append)
    assert isinstance(client, OpenAICompatibleClient)
    assert warned and "Ollama" in warned[0]
    assert "4551" not in warned[0]  # no raw winerror dump, just the class name


def test_direct_client_raises_llmerror_not_oserror(monkeypatch):
    _import_blocked(monkeypatch, OSError(4551, "blocked by policy"))
    with pytest.raises(LLMError):
        direct.DirectClient()


def test_bad_numeric_endpoint_values_do_not_kill_startup(monkeypatch):
    # n_gpu_layers/n_ctx used to go through a bare int(), so "auto", "8k" or
    # null raised out of make_client and a run died before the pipeline
    # started. Bad values now fall back to defaults.
    seen = {}

    class Stub:
        def __init__(self, models_dir=None, n_gpu_layers=-1, n_ctx=8192):
            seen.update(models_dir=models_dir, n_gpu_layers=n_gpu_layers, n_ctx=n_ctx)

    monkeypatch.setattr(direct, "DirectClient", Stub)
    for bad in (
        {"n_gpu_layers": None, "n_ctx": None},
        {"n_gpu_layers": "auto", "n_ctx": "8k"},
        {"n_gpu_layers": [], "n_ctx": {}},
    ):
        cfg = Config(raw={"endpoint": {"backend": "direct", **bad}})
        seen.clear()
        direct._make_local(cfg, timeout=5, warn=lambda m: None)
        assert seen["n_gpu_layers"] == -1, bad
        assert seen["n_ctx"] == 8192, bad
    # real numbers still pass through
    cfg = Config(raw={"endpoint": {"backend": "direct", "n_gpu_layers": 12, "n_ctx": 4096}})
    seen.clear()
    direct._make_local(cfg, timeout=5, warn=lambda m: None)
    assert seen["n_gpu_layers"] == 12 and seen["n_ctx"] == 4096
