import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from wk_core.llm import LLMError, MockLLM, OpenAICompatibleClient


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _send(self, obj, code=200):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path.endswith("/models"):
            self._send({"data": [{"id": "qwen2.5-coder:1.5b"}]})
        else:
            self._send({"error": "not found"}, 404)

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        payload = json.loads(self.rfile.read(length) or b"{}")
        assert payload["model"] == "test-model"
        assert payload["messages"][0]["role"] == "system"
        self._send(
            {
                "choices": [
                    {"message": {"role": "assistant", "content": "pong"}}
                ]
            }
        )


@pytest.fixture
def server():
    srv = HTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{srv.server_port}/v1"
    srv.shutdown()


def test_chat_roundtrip(server):
    client = OpenAICompatibleClient(server)
    out = client.chat("test-model", [{"role": "system", "content": "hi"}])
    assert out == "pong"


def test_list_models(server):
    client = OpenAICompatibleClient(server)
    assert client.list_models() == ["qwen2.5-coder:1.5b"]


def test_unreachable_server_raises_llm_error():
    client = OpenAICompatibleClient("http://127.0.0.1:1/v1", timeout=2)
    with pytest.raises(LLMError) as exc:
        client.chat("m", [{"role": "user", "content": "hi"}])
    assert "cannot reach model server" in str(exc.value)


def test_mock_llm_records_calls_and_is_deterministic():
    mock = MockLLM()
    a = mock.chat("m", [{"role": "system", "content": "Role key: po ..."}])
    b = mock.chat("m", [{"role": "system", "content": "Role key: po ..."}])
    assert a == b
    assert len(mock.calls) == 2
