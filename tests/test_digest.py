"""Tests for the period digest (wukala digest / GET /api/digest)."""

import time
from pathlib import Path

import pytest

from wukala.digest import build_digest
from wukala.state import RunState, StageRecord

NOW = time.time()
DAY = 86400


def _make_run(
    root: Path,
    run_id: str,
    idea: str,
    status: str = "done",
    age_days: float = 1.0,
    client_name: str = "",
    tokens: int = 100,
    duration: float = 60.0,
    note: str = "",
) -> RunState:
    created = NOW - age_days * DAY
    state = RunState.new(idea, runs_root=root, client_name=client_name)
    state.run_id = run_id
    state.created_at = created
    state.status = status
    state.stages["plan"] = StageRecord(
        stage="plan",
        role="pm",
        model="mock",
        status="done",
        started_at=created,
        finished_at=created + duration,
        tokens_prompt=tokens // 2,
        tokens_completion=tokens - tokens // 2,
    )
    state.save()
    if note:
        (state.dir / "note.txt").write_text(note, encoding="utf-8")
    return state


def test_empty_window(tmp_path):
    md = build_digest(tmp_path, days=7, now=NOW)
    assert "تقرير وكالة" in md
    assert "مفيش تشغيلات" in md


def test_counts_and_totals(tmp_path):
    _make_run(tmp_path, "r1", "فكرة أولى", status="done", tokens=200, duration=120)
    _make_run(tmp_path, "r2", "فكرة تانية", status="failed", age_days=2, tokens=50)
    _make_run(tmp_path, "r3", "فكرة تالته", status="running", age_days=3)
    md = build_digest(tmp_path, days=7, now=NOW)
    assert "إجمالي التشغيلات: 3" in md
    assert "ناجحة: 1" in md
    assert "فاشلة: 1" in md
    assert "شغالة دلوقتي: 1" in md
    assert "نسبة النجاح: 50%" in md
    assert "إجمالي التوكنز: 350" in md
    assert "2د 0ث" in md  # avg duration of the one finished run


def test_window_excludes_old_runs(tmp_path):
    _make_run(tmp_path, "r1", "جديدة", age_days=1)
    _make_run(tmp_path, "r2", "قديمة", age_days=10)
    md = build_digest(tmp_path, days=7, now=NOW)
    assert "جديدة" in md
    assert "قديمة" not in md
    assert "إجمالي التشغيلات: 1" in md


def test_per_client_table(tmp_path):
    _make_run(tmp_path, "r1", "شغل عند كافيه النور", client_name="كافيه النور")
    _make_run(tmp_path, "r2", "شغل تاني لنفس العميل", client_name="كافيه النور")
    _make_run(tmp_path, "r3", "شغل عيادة", client_name="عيادة سمايل")
    md = build_digest(tmp_path, days=7, now=NOW)
    assert "## حسب العميل" in md
    assert "كافيه النور" in md
    assert "عيادة سمايل" in md
    # the two-run client shows a count of 2
    row = next(l for l in md.splitlines() if l.startswith("| كافيه النور"))
    assert "| 2 |" in row


def test_no_client_table_when_only_unset(tmp_path):
    _make_run(tmp_path, "r1", "من غير عميل")
    md = build_digest(tmp_path, days=7, now=NOW)
    assert "## حسب العميل" not in md


def test_notes_and_failed_section(tmp_path):
    _make_run(tmp_path, "r1", "بومبو", status="failed", note="العميل عايز نسخة موبايل")
    md = build_digest(tmp_path, days=7, now=NOW)
    assert "ملاحظة: العميل عايز نسخة موبايل" in md
    assert "## الفاشل — محتاج عين" in md
    assert "r1" in md


def test_days_must_be_positive(tmp_path):
    with pytest.raises(ValueError):
        build_digest(tmp_path, days=0, now=NOW)


# --- web API route ---

import json
import threading
import urllib.request
import urllib.error

from wukala.config import load_config
from wukala.web import CompanyServer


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


def test_api_digest(server):
    base, tmp_path = server
    _make_run(tmp_path / "runs", "r1", "تطبيق كافيه", client_name="كافيه النور")
    data = _get(base, "/api/digest?days=7")
    assert data["days"] == 7
    assert "تطبيق كافيه" in data["markdown"]
    assert "كافيه النور" in data["markdown"]


def test_api_digest_default_days(server):
    base, tmp_path = server
    _make_run(tmp_path / "runs", "r1", "حاجة حديثة", age_days=3)
    _make_run(tmp_path / "runs", "r2", "حاجة قديمة أوي", age_days=30)
    data = _get(base, "/api/digest")
    assert "حاجة حديثة" in data["markdown"]
    assert "حاجة قديمة" not in data["markdown"]


def test_api_digest_bad_days(server):
    base, _ = server
    with pytest.raises(urllib.error.HTTPError) as exc:
        _get(base, "/api/digest?days=0")
    assert exc.value.code == 400


def test_client_filter(tmp_path):
    _make_run(tmp_path, "r1", "شغل كافيه", client_name="كافيه النور")
    _make_run(tmp_path, "r2", "شغل عيادة", client_name="عيادة سمايل")
    _make_run(tmp_path, "r3", "شغل من غير عميل")
    md = build_digest(tmp_path, days=7, now=NOW, client="كافيه النور")
    assert "عميل: كافيه النور" in md
    assert "شغل كافيه" in md
    assert "شغل عيادة" not in md
    assert "شغل من غير عميل" not in md
    assert "إجمالي التشغيلات: 1" in md
    # no per-client table when already filtered to one client
    assert "## حسب العميل" not in md


def test_client_filter_case_insensitive(tmp_path):
    _make_run(tmp_path, "r1", "شغل", client_name="Cafe Noor")
    md = build_digest(tmp_path, days=7, now=NOW, client="cafe noor")
    assert "إجمالي التشغيلات: 1" in md


def test_api_digest_client(server):
    base, tmp_path = server
    _make_run(tmp_path / "runs", "r1", "شغل كافيه", client_name="كافيه النور")
    _make_run(tmp_path / "runs", "r2", "شغل عيادة", client_name="عيادة سمايل")
    data = _get(base, "/api/digest?days=7&client=" + urllib.parse.quote("كافيه النور"))
    assert "شغل كافيه" in data["markdown"]
    assert "شغل عيادة" not in data["markdown"]


def test_digest_survives_null_and_wrong_typed_state_fields(tmp_path):
    # M158: one state.json with a null idea, a null created_at or null stage
    # token counts killed the whole report with AttributeError/TypeError
    import json
    import time

    from wukala.digest import build_digest

    root = tmp_path / "runs"

    def write(name, **over):
        d = root / name
        d.mkdir(parents=True)
        data = {
            "run_id": name,
            "idea": "فكرة",
            "created_at": time.time(),
            "runs_root": str(root),
            "status": "done",
            "stages": {},
            "client_name": "",
        }
        data.update(over)
        (d / "state.json").write_text(json.dumps(data), encoding="utf-8")

    write("20261206-100000-aaa111", idea=None)
    write("20261206-110000-bbb222", created_at=None)
    write("20261206-120000-ccc333", idea=5)
    write(
        "20261206-130000-ddd444",
        stages={
            "build": {
                "stage": "build",
                "role": "dev",
                "model": "m",
                "status": "done",
                "attempts": 1,
                "tokens_prompt": None,
                "tokens_completion": None,
                "started_at": 1.0,
                "finished_at": "later",
            }
        },
    )
    text = build_digest(root, days=7)
    assert "تقرير وكالة" in text
    # the three datable runs are reported; the undated one is skipped
    assert "إجمالي التشغيلات: 3" in text
    assert "20261206-100000-aaa111" in text  # null idea -> the run id
    assert "— 5 (" in text  # a numeric idea still renders
    assert "فكرة" in text

