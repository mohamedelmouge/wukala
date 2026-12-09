import io
import json
import urllib.error

import pytest

import wk_core.llm as llm_mod
from wk_core.llm import LLMError, OpenAICompatibleClient


def _ok_response(content="hello"):
    body = json.dumps(
        {
            "choices": [{"message": {"content": content}}],
            "usage": {"prompt_tokens": 3, "completion_tokens": 2},
        }
    ).encode()

    class Resp:
        def read(self):
            return body

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    return Resp()


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    monkeypatch.setattr(llm_mod.time, "sleep", lambda s: None)


def test_retries_transient_url_errors(monkeypatch):
    calls = {"n": 0}

    def flaky(req, timeout=None):
        calls["n"] += 1
        if calls["n"] < 3:
            raise urllib.error.URLError("connection reset")
        return _ok_response()

    monkeypatch.setattr(urllib.request, "urlopen", flaky)
    client = OpenAICompatibleClient("http://x:1")
    assert client.chat("m", [{"role": "user", "content": "hi"}]) == "hello"
    assert calls["n"] == 3
    assert len(client.usage_log) == 1


def test_gives_up_after_max_retries(monkeypatch):
    def always_down(req, timeout=None):
        raise urllib.error.URLError("refused")

    monkeypatch.setattr(urllib.request, "urlopen", always_down)
    client = OpenAICompatibleClient("http://x:1", max_retries=2)
    with pytest.raises(LLMError, match="attempt 2/2"):
        client.chat("m", [{"role": "user", "content": "hi"}])


def _http_error(code):
    return urllib.error.HTTPError("http://x", code, "err", hdrs=None, fp=io.BytesIO(b""))


def test_no_retry_on_client_error(monkeypatch):
    calls = {"n": 0}

    def bad_request(req, timeout=None):
        calls["n"] += 1
        raise _http_error(400)

    monkeypatch.setattr(urllib.request, "urlopen", bad_request)
    client = OpenAICompatibleClient("http://x:1")
    with pytest.raises(LLMError, match="refused the request"):
        client.chat("m", [{"role": "user", "content": "hi"}])
    assert calls["n"] == 1


def test_retries_429_and_5xx(monkeypatch):
    seq = [_http_error(429), _http_error(503)]

    def rate_limited(req, timeout=None):
        if seq:
            raise seq.pop(0)
        return _ok_response()

    monkeypatch.setattr(urllib.request, "urlopen", rate_limited)
    client = OpenAICompatibleClient("http://x:1")
    assert client.chat("m", [{"role": "user", "content": "hi"}]) == "hello"


def test_retries_timeout_errors(monkeypatch):
    calls = {"n": 0}

    def slow(req, timeout=None):
        calls["n"] += 1
        if calls["n"] < 3:
            raise TimeoutError("timed out")
        return _ok_response()

    monkeypatch.setattr(urllib.request, "urlopen", slow)
    client = OpenAICompatibleClient("http://x:1", timeout=5)
    assert client.chat("m", [{"role": "user", "content": "hi"}]) == "hello"
    assert calls["n"] == 3


def test_timeout_gives_up_with_config_hint(monkeypatch):
    def always_slow(req, timeout=None):
        raise TimeoutError("timed out")

    monkeypatch.setattr(urllib.request, "urlopen", always_slow)
    client = OpenAICompatibleClient("http://x:1", timeout=5, max_retries=2)
    with pytest.raises(LLMError, match="request_timeout"):
        client.chat("m", [{"role": "user", "content": "hi"}])


def test_retries_dropped_connection(monkeypatch):
    import http.client

    calls = {"n": 0}

    def dropped(req, timeout=None):
        calls["n"] += 1
        if calls["n"] < 2:
            raise http.client.RemoteDisconnected("gone")
        return _ok_response()

    monkeypatch.setattr(urllib.request, "urlopen", dropped)
    client = OpenAICompatibleClient("http://x:1")
    assert client.chat("m", [{"role": "user", "content": "hi"}]) == "hello"


def test_no_timeout_by_default():
    client = OpenAICompatibleClient("http://x:1")
    assert client.timeout is None


def test_404_names_the_model_and_the_fix(monkeypatch):
    def not_found(req, timeout=None):
        raise _http_error(404)

    monkeypatch.setattr(urllib.request, "urlopen", not_found)
    client = OpenAICompatibleClient("http://x:1")
    with pytest.raises(LLMError) as excinfo:
        client.chat("qwen2.5:3b", [{"role": "user", "content": "hi"}])
    msg = str(excinfo.value)
    assert "qwen2.5:3b" in msg
    assert "ollama pull qwen2.5:3b" in msg
    assert "wukala init --model" in msg
