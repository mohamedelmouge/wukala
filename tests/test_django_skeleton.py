"""Django backend skeleton (D1): app boots on a threading WSGI server and
serves the dashboard, static assets, and the health endpoint."""
import json
import threading
import urllib.request

import pytest

from wukala.config import load_config
from wukala.dj.runner import make_dj_server


@pytest.fixture
def dserver(tmp_path, monkeypatch):
    monkeypatch.delenv("WUKALA_MODEL", raising=False)
    monkeypatch.delenv("WUKALA_BASE_URL", raising=False)
    cfg = load_config(tmp_path / "missing.json")
    httpd = make_dj_server(cfg, "mock", "127.0.0.1", 0, tmp_path / "runs")
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{httpd.server_port}"
    httpd.shutdown()


def test_django_serves_health(dserver):
    with urllib.request.urlopen(dserver + "/api/health", timeout=10) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    assert data == {"provider": "mock", "endpoint": None, "reachable": True, "models": []}
    assert resp.headers["Content-Type"].startswith("application/json")


def test_django_serves_dashboard_and_static(dserver):
    with urllib.request.urlopen(dserver + "/", timeout=10) as resp:
        html = resp.read().decode("utf-8")
        assert resp.status == 200
        assert "text/html" in resp.headers["Content-Type"]
    assert "وكالة" in html or "wukala" in html.lower()
    with urllib.request.urlopen(dserver + "/static/app.js", timeout=10) as resp:
        assert resp.status == 200
        body = resp.read()
        assert len(body) > 10000  # the real pre-built React bundle
    with urllib.request.urlopen(dserver + "/static/style.css", timeout=10) as resp:
        assert resp.status == 200


def test_django_static_traversal_blocked(dserver):
    for bad in ("../web.py", "..%2Fweb.py", ".hidden", "a/b"):
        req = urllib.request.Request(dserver + "/static/" + bad)
        try:
            urllib.request.urlopen(req, timeout=10)
            assert False, f"expected 404 for {bad}"
        except urllib.error.HTTPError as exc:
            assert exc.code == 404
