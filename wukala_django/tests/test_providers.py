"""Hosted providers (NVIDIA NIM) alongside the local endpoint."""
from __future__ import annotations

import json
import threading
import urllib.error
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from wk_core import providers
from wk_core.config import load_config
from wk_core.llm import LLMError, MockLLM, OpenAICompatibleClient
from wk_core.providers import (
    BUILTIN,
    ProviderClient,
    ProviderRouter,
    RateLimiter,
    build_router,
    provider_lines,
    provider_table,
    split_model,
)


def make_config(tmp_path, data=None):
    path = tmp_path / "cfg.json"
    if data is not None:
        path.write_text(json.dumps(data), encoding="utf-8")
    return load_config(path)


class _Resp:
    def __init__(self, obj):
        self._body = json.dumps(obj).encode("utf-8")

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


# -- model naming ----------------------------------------------------------

def test_ollama_colon_names_stay_local(tmp_path):
    table = provider_table(make_config(tmp_path))
    assert split_model("qwen2.5-coder:1.5b", table) == ("", "qwen2.5-coder:1.5b")
    assert split_model("nvidia:nvidia/nemotron-3-ultra-550b-a55b", table) == (
        "nvidia",
        "nvidia/nemotron-3-ultra-550b-a55b",
    )
    # an unknown prefix is not a provider, it is a local name
    assert split_model("acme:big", table) == ("", "acme:big")
    assert split_model("qwen3.5:4b", table) == ("", "qwen3.5:4b")


def test_config_can_override_and_add_providers(tmp_path):
    cfg = make_config(
        tmp_path,
        {
            "providers": {
                "nvidia": {"rpm": 5},
                "local-vllm": {"base_url": "http://127.0.0.1:8000/v1", "api_key_env": "VLLM_KEY"},
            }
        },
    )
    table = provider_table(cfg)
    assert table["nvidia"]["rpm"] == 5
    assert table["nvidia"]["base_url"] == BUILTIN["nvidia"]["base_url"]
    assert table["local-vllm"]["api_key_env"] == "VLLM_KEY"


# -- routing ---------------------------------------------------------------

class RecordingClient:
    def __init__(self, reply="ok"):
        self.calls = []
        self.usage_log = []
        self.reply = reply

    def chat(self, model, messages, *a, **kw):
        self.calls.append(model)
        return self.reply


def test_router_sends_only_provider_models_out(tmp_path):
    cfg = make_config(tmp_path, {"remote": {"consent": True}})
    local = RecordingClient()
    nvidia = RecordingClient("from-nim")
    router = ProviderRouter(cfg, local, factories={"nvidia": lambda: nvidia})
    assert router.chat("qwen3.5:4b", [{"role": "user", "content": "hi"}]) == "ok"
    assert local.calls == ["qwen3.5:4b"]
    assert nvidia.calls == []
    out = router.chat(
        "nvidia:nvidia/nemotron-3-ultra-550b-a55b", [{"role": "user", "content": "hi"}]
    )
    assert out == "from-nim"
    assert nvidia.calls == ["nvidia/nemotron-3-ultra-550b-a55b"]
    assert local.calls == ["qwen3.5:4b"]


def test_provider_use_needs_consent(tmp_path):
    cfg = make_config(tmp_path, {})
    router = ProviderRouter(
        cfg, RecordingClient(), factories={"nvidia": lambda: RecordingClient()}
    )
    with pytest.raises(LLMError) as err:
        router.chat("nvidia:nvidia/nemotron-3-ultra-550b-a55b", [{"role": "user", "content": "x"}])
    assert "wukala_provider enable" in str(err.value)


def test_plain_config_gets_the_plain_local_client(tmp_path):
    cfg = make_config(tmp_path, {"models": {"default": "qwen3.5:4b"}})
    local = OpenAICompatibleClient("http://localhost:11434/v1", api_key="ollama")
    assert build_router(cfg, local) is local


def test_router_wraps_when_a_provider_is_configured(tmp_path):
    cfg = make_config(tmp_path, {"providers": {"nvidia": {}}})
    local = OpenAICompatibleClient("http://localhost:11434/v1", api_key="ollama")
    assert isinstance(build_router(cfg, local), ProviderRouter)


def test_per_role_selection_leaves_cheap_roles_local(tmp_path):
    cfg = make_config(
        tmp_path,
        {
            "providers": {"nvidia": {}},
            "models": {
                "default": "qwen3.5:4b",
                "nemotron": "nvidia:nvidia/nemotron-3-ultra-550b-a55b",
            },
            "roles": {"architect": {"model": "nemotron"}},
            "remote": {"consent": True},
        },
    )
    assert cfg.model_for("architect") == "nvidia:nvidia/nemotron-3-ultra-550b-a55b"
    assert cfg.model_for("po") == "qwen3.5:4b"
    local, nvidia = RecordingClient(), RecordingClient("nim")
    router = ProviderRouter(cfg, local, factories={"nvidia": lambda: nvidia})
    router.chat(cfg.model_for("architect"), [{"role": "user", "content": "x"}])
    router.chat(cfg.model_for("po"), [{"role": "user", "content": "x"}])
    assert nvidia.calls == ["nvidia/nemotron-3-ultra-550b-a55b"]
    assert local.calls == ["qwen3.5:4b"]


# -- key handling ----------------------------------------------------------

def test_missing_key_names_the_env_var(monkeypatch):
    monkeypatch.delenv("NVIDIA_API_KEY", raising=False)
    client = ProviderClient("nvidia", "https://integrate.api.nvidia.com/v1", "NVIDIA_API_KEY")
    with pytest.raises(LLMError) as err:
        client.api_key
    assert "NVIDIA_API_KEY" in str(err.value)
    assert "ملف الإعدادات" in str(err.value)


def test_key_is_never_stored_on_the_client(monkeypatch):
    monkeypatch.setenv("NVIDIA_API_KEY", "secret-value")
    client = ProviderClient("nvidia", "https://integrate.api.nvidia.com/v1", "NVIDIA_API_KEY")
    assert client.api_key == "secret-value"
    assert "secret-value" not in repr(client.__dict__)
    assert not any(value == "secret-value" for value in client.__dict__.values())


def test_http_provider_is_refused():
    with pytest.raises(LLMError) as err:
        ProviderClient("acme", "http://api.acme.example/v1", "ACME_KEY")
    assert "https" in str(err.value)


# -- rate limiting ---------------------------------------------------------

def test_rate_limiter_spaces_requests():
    slept = []
    limiter = RateLimiter(2, clock=lambda: 0.0, sleep=lambda s: slept.append(s))
    assert limiter.wait() == 0.0
    assert limiter.wait() == 0.0
    limiter.wait()  # third request inside the same minute waits out the window
    assert slept and slept[0] > 0


def test_client_waits_before_the_third_call(monkeypatch):
    monkeypatch.setenv("NVIDIA_API_KEY", "k")
    slept = []
    client = ProviderClient(
        "nvidia",
        "https://integrate.api.nvidia.com/v1",
        "NVIDIA_API_KEY",
        rpm=2,
        sleep=lambda s: slept.append(s),
    )
    monkeypatch.setattr(
        providers.urllib.request,
        "urlopen",
        lambda req, timeout=None: _Resp({"choices": [{"message": {"content": "pong"}}]}),
    )
    for _ in range(3):
        assert client.chat("nvidia/x", [{"role": "user", "content": "hi"}]) == "pong"
    assert len(slept) == 1 and slept[0] > 0


# -- limits, retries, errors ----------------------------------------------

def _client(monkeypatch, **kw):
    monkeypatch.setenv("NVIDIA_API_KEY", "k")
    return ProviderClient(
        "nvidia", "https://integrate.api.nvidia.com/v1", "NVIDIA_API_KEY", **kw
    )


def test_429_honours_retry_after_then_succeeds(monkeypatch):
    slept = []
    calls = []

    def fake_urlopen(req, timeout=None):
        calls.append(1)
        if len(calls) == 1:
            raise urllib.error.HTTPError(req.full_url, 429, "too many", {"Retry-After": "2"}, None)
        return _Resp({"choices": [{"message": {"content": "pong"}}]})

    monkeypatch.setattr(providers.urllib.request, "urlopen", fake_urlopen)
    client = _client(monkeypatch, max_retries=3, sleep=lambda s: slept.append(s))
    assert client.chat("nvidia/x", [{"role": "user", "content": "hi"}]) == "pong"
    assert len(calls) == 2
    assert 2.0 in slept


def test_quota_exhausted_says_so(monkeypatch):
    def fake_urlopen(req, timeout=None):
        raise urllib.error.HTTPError(req.full_url, 429, "too many", {}, None)

    monkeypatch.setattr(providers.urllib.request, "urlopen", fake_urlopen)
    client = _client(monkeypatch, max_retries=2, sleep=lambda s: None)
    with pytest.raises(LLMError) as err:
        client.chat("nvidia/x", [{"role": "user", "content": "hi"}])
    text = str(err.value)
    assert "429" in text and ("الحصة" in text or "حد الطلبات" in text)


def test_rejected_key_is_not_retried(monkeypatch):
    calls = []

    def fake_urlopen(req, timeout=None):
        calls.append(1)
        raise urllib.error.HTTPError(req.full_url, 401, "unauthorized", {}, None)

    monkeypatch.setattr(providers.urllib.request, "urlopen", fake_urlopen)
    client = _client(monkeypatch, max_retries=3, sleep=lambda s: None)
    with pytest.raises(LLMError) as err:
        client.chat("nvidia/x", [{"role": "user", "content": "hi"}])
    assert len(calls) == 1
    assert "NVIDIA_API_KEY" in str(err.value)


def test_unknown_model_on_provider_names_the_model(monkeypatch):
    def fake_urlopen(req, timeout=None):
        raise urllib.error.HTTPError(req.full_url, 404, "not found", {}, None)

    monkeypatch.setattr(providers.urllib.request, "urlopen", fake_urlopen)
    client = _client(monkeypatch, max_retries=1, sleep=lambda s: None)
    with pytest.raises(LLMError) as err:
        client.chat("nvidia/nope", [{"role": "user", "content": "hi"}])
    assert "nvidia/nope" in str(err.value)


def test_timeout_is_retried_then_reported(monkeypatch):
    calls = []

    def fake_urlopen(req, timeout=None):
        calls.append(1)
        raise TimeoutError("timed out")

    monkeypatch.setattr(providers.urllib.request, "urlopen", fake_urlopen)
    client = _client(monkeypatch, max_retries=2, timeout=180, sleep=lambda s: None)
    with pytest.raises(LLMError) as err:
        client.chat("nvidia/x", [{"role": "user", "content": "hi"}])
    assert len(calls) == 2
    assert "180" in str(err.value)


# -- real loopback round trip ---------------------------------------------

class _NimHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _send(self, obj):
        body = json.dumps(obj).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        assert self.headers["Authorization"] == "Bearer test-key"
        self._send({"data": [{"id": "nvidia/nemotron-3-ultra-550b-a55b"}]})

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        payload = json.loads(self.rfile.read(length) or b"{}")
        assert payload["model"] == "nvidia/nemotron-3-ultra-550b-a55b"
        self._send({"choices": [{"message": {"role": "assistant", "content": "pong"}}]})


def test_round_trip_against_a_real_server(monkeypatch):
    srv = HTTPServer(("127.0.0.1", 0), _NimHandler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        monkeypatch.setenv("NVIDIA_API_KEY", "test-key")
        client = ProviderClient(
            "nvidia", f"http://127.0.0.1:{srv.server_port}/v1", "NVIDIA_API_KEY", rpm=0
        )
        assert (
            client.chat("nvidia/nemotron-3-ultra-550b-a55b", [{"role": "user", "content": "hi"}])
            == "pong"
        )
        assert client.list_models() == ["nvidia/nemotron-3-ultra-550b-a55b"]
        assert client.usage_log  # token accounting still recorded
    finally:
        srv.shutdown()


# -- doctor ----------------------------------------------------------------

def test_doctor_lines_report_provider_state(tmp_path, monkeypatch):
    cfg = make_config(
        tmp_path,
        {
            "providers": {"nvidia": {}},
            "models": {"nemotron": "nvidia:nvidia/nemotron-3-ultra-550b-a55b"},
            "roles": {"architect": {"model": "nemotron"}},
        },
    )
    monkeypatch.delenv("NVIDIA_API_KEY", raising=False)

    class Role:
        key = "architect"

    lines = "\n".join(provider_lines(cfg, [Role]))
    assert "nvidia" in lines
    assert "NVIDIA_API_KEY: مش موجود" in lines
    assert "architect" in lines
    assert "مفيش موافقة" in lines


# -- the engine keeps logging a fallback ----------------------------------

def _write(tmp_path, data):
    path = tmp_path / "cfg.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def _failing_factory():
    class Failing:
        usage_log = []

        def chat(self, *a, **kw):
            raise LLMError("nvidia: حد الطلبات خلص (HTTP 429)")

    return Failing()


def test_engine_logs_when_the_provider_fails(tmp_path, settings, db):
    from tests.test_engine import make_pipeline

    cfg = {
        "providers": {"nvidia": {}},
        "models": {
            "default": "qwen3.5:4b",
            "nemotron": "nvidia:nvidia/nemotron-3-ultra-550b-a55b",
        },
        "roles": {"architect": {"model": "nemotron"}},
        "fallbacks": ["qwen3.5:4b"],
        "remote": {"consent": True},
    }
    cfg_obj = load_config(_write(tmp_path, cfg))
    router = ProviderRouter(cfg_obj, MockLLM(), factories={"nvidia": _failing_factory})
    pipe = make_pipeline(tmp_path, settings, llm=router, cfg_data=cfg)
    run = pipe.start("موقع حجز مواعيد لعيادة أسنان")
    log = (run.dir / "00-activity.log").read_text(encoding="utf-8")
    assert "بجرب البديل" in log


def test_build_llm_wires_the_router_only_when_configured(tmp_path, settings):
    """The engine's client comes from build_llm: a provider config must reach it."""
    from wk_runs.services import build_llm

    plain = tmp_path / "plain.json"
    plain.write_text(json.dumps({"models": {"default": "qwen3.5:4b"}}), encoding="utf-8")
    settings.WUKALA_CONFIG = str(plain)
    assert isinstance(build_llm("openai"), OpenAICompatibleClient)
    assert not isinstance(build_llm("openai"), ProviderRouter)

    hosted = tmp_path / "hosted.json"
    hosted.write_text(json.dumps({"providers": {"nvidia": {}}}), encoding="utf-8")
    settings.WUKALA_CONFIG = str(hosted)
    assert isinstance(build_llm("openai"), ProviderRouter)
