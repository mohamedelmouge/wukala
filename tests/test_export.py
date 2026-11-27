"""Full-run export: the whole run folder as a zip (CLI + GET .../export)."""

import io
import json
import threading
import urllib.request
import urllib.error
import zipfile
from pathlib import Path

import pytest

from wukala.config import load_config
from wukala.state import RunState
from wukala.web import CompanyServer


def _make_run(root: Path, run_id: str, files: dict) -> Path:
    state = RunState.new("تجربة التصدير", runs_root=root)
    state.run_id = run_id
    state.status = "done"
    state.save()
    for rel, content in files.items():
        path = state.dir / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    return state.dir


FILES = {
    "01-research.md": "بحث السوق",
    "deliverable/main.py": "print('اهلا')",
    "deliverable/tests/test_main.py": "def test_x(): pass",
    "note.txt": "ملاحظة مهمة",
}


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


def test_api_export_zip_contents(server):
    base, tmp_path = server
    _make_run(tmp_path / "runs", "r1", FILES)
    with urllib.request.urlopen(base + "/api/runs/r1/export", timeout=10) as resp:
        assert resp.headers["Content-Type"] == "application/zip"
        assert "wukala-r1-export.zip" in resp.headers["Content-Disposition"]
        body = resp.read()
    zf = zipfile.ZipFile(io.BytesIO(body))
    names = set(zf.namelist())
    assert "r1/01-research.md" in names
    assert "r1/deliverable/main.py" in names
    assert "r1/deliverable/tests/test_main.py" in names
    assert "r1/note.txt" in names
    assert "r1/state.json" in names
    assert zf.read("r1/01-research.md").decode() == "بحث السوق"


def test_api_export_unknown_run_404(server):
    base, _ = server
    with pytest.raises(urllib.error.HTTPError) as exc:
        urllib.request.urlopen(base + "/api/runs/nope/export", timeout=10)
    assert exc.value.code == 404


def test_cli_export(server, monkeypatch, capsys):
    _, tmp_path = server
    _make_run(tmp_path / "runs", "r1", FILES)
    monkeypatch.chdir(tmp_path)

    from wukala.cli import main

    assert main(["export", "r1"]) == 0
    out = capsys.readouterr().out.strip()
    assert out == "wrote wukala-export-r1.zip"
    zf = zipfile.ZipFile(tmp_path / "wukala-export-r1.zip")
    assert "r1/deliverable/main.py" in zf.namelist()
    assert "r1/note.txt" in zf.namelist()

    # --out flag
    assert main(["export", "r1", "--out", "custom.zip"]) == 0
    assert (tmp_path / "custom.zip").exists()

    # unknown run
    assert main(["export", "ghost"]) == 1
    assert "no run named ghost" in capsys.readouterr().err


def test_cli_export_skips_caches(server, monkeypatch, capsys):
    _, tmp_path = server
    run_dir = _make_run(tmp_path / "runs", "r1", FILES)
    cache = run_dir / "deliverable" / "__pycache__"
    cache.mkdir()
    (cache / "main.cpython-310.pyc").write_bytes(b"\x00\x01")
    monkeypatch.chdir(tmp_path)

    from wukala.cli import main

    assert main(["export", "r1", "--out", "clean.zip"]) == 0
    zf = zipfile.ZipFile(tmp_path / "clean.zip")
    assert not any("__pycache__" in n for n in zf.namelist())
