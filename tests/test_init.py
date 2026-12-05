"""First-run setup wizard (wukala init)."""

import io
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from wukala.config import load_config
from wukala.initwiz import (
    build_config,
    normalize_base,
    probe_ollama,
    run_init,
    write_config,
)


class _OllamaStub(BaseHTTPRequestHandler):
    models = ["qwen2.5-coder:1.5b", "llama3.2:3b"]

    def do_GET(self):
        if self.path == "/api/tags":
            body = json.dumps(
                {"models": [{"name": n} for n in self.models]}
            ).encode()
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
    rc = run_init(
        path, base_url=ollama, model="qwen2.5-coder:1.5b", out=out
    )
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
        assert json.loads((tmp_path / "c.json").read_text())["models"]["default"] == "only-model:1b"
    finally:
        srv.shutdown()


class _Tty(io.StringIO):
    """A stdin stand-in that claims to be a terminal."""

    def isatty(self):
        return True


def test_run_init_bad_menu_choice_is_a_clear_error(ollama, tmp_path, monkeypatch):
    # M150: typing letters at the model menu used to kill the wizard with a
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
    # M150: the config is written to a temp file and renamed, so a failure
    # while --force overwrites it leaves the old working config in place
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
