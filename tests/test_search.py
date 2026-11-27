"""Artifact content search (wukala search / GET /api/search)."""

import json
import threading
import urllib.request
import urllib.error
import urllib.parse
from pathlib import Path

import pytest

from wukala.config import load_config
from wukala.search import search_artifacts
from wukala.state import RunState
from wukala.web import CompanyServer


def _make_run(root: Path, run_id: str, idea: str, files: dict) -> Path:
    state = RunState.new(idea, runs_root=root)
    state.run_id = run_id
    state.status = "done"
    state.save()
    for rel, content in files.items():
        path = state.dir / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    return state.dir


def test_finds_across_runs(tmp_path):
    _make_run(tmp_path, "r2", "جديدة", {"01-research.md": "السوق كبير\nالمنافسين قليل"})
    _make_run(tmp_path, "r1", "قديمة", {"02-product.md": "ليه المنافسين مهمين"})
    matches = search_artifacts(tmp_path, "المنافسين")
    assert len(matches) == 2
    # newest run first (list_runs order)
    assert matches[0]["run_id"] == "r2"
    assert matches[0]["file"] == "01-research.md"
    assert matches[0]["line_no"] == 2
    assert matches[1]["run_id"] == "r1"


def test_case_insensitive_and_code(tmp_path):
    _make_run(tmp_path, "r1", "كود", {"deliverable/main.py": "def FastAPI_App():\n    pass"})
    matches = search_artifacts(tmp_path, "fastapi_app")
    assert len(matches) == 1
    assert matches[0]["file"] == "deliverable/main.py"


def test_skips_state_snapshots_and_binary(tmp_path):
    run_dir = _make_run(
        tmp_path,
        "r1",
        "كلمة سرية في العنوان",  # appears in state.json - must not match
        {
            "01-research.md": "سطر عادي",
            "snapshots/attempt-1/main.py": "كلمة_مخفية",
            "blob.bin": "ignored",
        },
    )
    (run_dir / "blob.bin").write_bytes(b"\x00\x01\x02data")
    assert search_artifacts(tmp_path, "سرية") == []
    assert search_artifacts(tmp_path, "كلمة_مخفية") == []


def test_archived_runs_excluded_unless_asked(tmp_path):
    runs_root = tmp_path / "runs"
    _make_run(runs_root, "r1", "في الأرشيف", {"01-research.md": "كنز مدفون"})
    (tmp_path / "wukala.archives.json").write_text(
        json.dumps(["r1"]), encoding="utf-8"
    )
    assert search_artifacts(runs_root, "كنز") == []
    matches = search_artifacts(runs_root, "كنز", include_archived=True)
    assert len(matches) == 1


def test_limit_and_validation(tmp_path):
    _make_run(tmp_path, "r1", "كتير", {"01-research.md": "تكرار\n" * 100})
    assert len(search_artifacts(tmp_path, "تكرار", limit=5)) == 5
    with pytest.raises(ValueError):
        search_artifacts(tmp_path, "   ")
    with pytest.raises(ValueError):
        search_artifacts(tmp_path, "x", limit=0)


# --- web API route ---


@pytest.fixture
def server(tmp_path, monkeypatch):
    monkeypatch.delenv("WUKALA_MODEL", raising=False)
    monkeypatch.delenv("WUKALA_BASE_URL", raising=False)
    cfg = load_config(tmp_path / "missing.json")
    srv = CompanyServer(("127.0.0.1", 0), cfg, "mock", tmp_path / "runs")
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{srv.server_port}", tmp_path
    srv.shutdown()


def _get(base, path):
    with urllib.request.urlopen(base + path, timeout=10) as resp:
        return json.loads(resp.read().decode("utf-8"))


def test_api_search(server):
    base, tmp_path = server
    _make_run(tmp_path / "runs", "r1", "عيادة", {"01-research.md": "الحجز أونلاين منتشر"})
    data = _get(base, "/api/search?q=" + urllib.parse.quote("الحجز"))
    assert data["query"] == "الحجز"
    assert len(data["matches"]) == 1
    assert data["matches"][0]["run_id"] == "r1"


def test_api_search_empty_query_400(server):
    base, _ = server
    with pytest.raises(urllib.error.HTTPError) as exc:
        _get(base, "/api/search?q=")
    assert exc.value.code == 400
