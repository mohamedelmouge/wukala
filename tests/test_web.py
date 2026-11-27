import threading
import time
import urllib.error
import urllib.parse
import urllib.request

import pytest

from wukala.config import load_config
from wukala.llm import MockLLM
from wukala.pipeline import Pipeline
from wukala.web import CompanyServer


@pytest.fixture
def server(tmp_path, monkeypatch):
    monkeypatch.delenv("WUKALA_MODEL", raising=False)
    monkeypatch.delenv("WUKALA_BASE_URL", raising=False)
    cfg = load_config(tmp_path / "missing.json")
    # one finished run to look at
    Pipeline(cfg, MockLLM(), runs_root=tmp_path / "runs").start("فكرة تجريبية")
    srv = CompanyServer(("127.0.0.1", 0), cfg, "mock", tmp_path / "runs")
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{srv.server_port}", tmp_path
    srv.shutdown()


def get(base, path):
    with urllib.request.urlopen(base + path, timeout=10) as resp:
        return resp.status, resp.read().decode("utf-8")


def test_index_lists_runs(server):
    base, _ = server
    status, body = get(base, "/")
    assert status == 200
    assert "فكرة تجريبية" in body
    assert "وكالة" in body


def test_run_page_shows_stages_and_deliverable(server):
    base, tmp_path = server
    run_id = next((tmp_path / "runs").iterdir()).name
    status, body = get(base, f"/run/{run_id}")
    assert status == 200
    assert "البحث" in body and "الاختبار" in body
    assert "تقرير العميل" in body  # client report card
    assert "main.py" in body
    assert "refresh" not in body  # finished runs do not auto-refresh


def test_file_view_and_traversal_blocked(server):
    base, tmp_path = server
    run_id = next((tmp_path / "runs").iterdir()).name
    status, body = get(base, f"/run/{run_id}/file?p=deliverable/main.py")
    assert status == 200
    assert "hello from wukala" in body
    for bad in ("../../etc/passwd", "..%2F..%2Fetc%2Fpasswd", "/etc/passwd"):
        with pytest.raises(urllib.error.HTTPError) as exc:
            get(base, f"/run/{run_id}/file?p={bad}")
        assert exc.value.code == 404


def test_unknown_run_is_404(server):
    base, _ = server
    with pytest.raises(urllib.error.HTTPError) as exc:
        get(base, "/run/nope")
    assert exc.value.code == 404


def test_post_starts_a_run(server):
    base, tmp_path = server
    data = urllib.parse.urlencode({"idea": "مشروع جديد"}).encode()
    req = urllib.request.Request(base + "/run", data=data, method="POST")
    opener = urllib.request.build_opener(NoRedirect())
    try:
        opener.open(req, timeout=10)
        raise AssertionError("expected a 303 redirect")
    except urllib.error.HTTPError as exc:
        assert exc.code == 303
        location = exc.headers["Location"]
    assert location.startswith("/run/")
    run_id = location.rsplit("/", 1)[-1]
    # wait for the background run to finish (mock is instant)
    for _ in range(50):
        _, body = get(base, f"/run/{run_id}")
        if "خلصت" in body:
            break
        time.sleep(0.1)
    else:
        raise AssertionError("run did not finish in time")


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None
