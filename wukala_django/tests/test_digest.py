"""The period digest, read from the run rows. Ported from the original
`tests/test_digest.py`; the web-API tests there drove the old dev server, so
the Django side needs its own view test once the JSON API is ported."""
import time
from datetime import timedelta

import pytest
from django.utils import timezone

from wk_runs.digest import build_digest
from wk_runs.models import Run, Stage

NOW = time.time()
DAY = 86400


def _make_run(
    run_id,
    idea,
    status="done",
    age_days=1.0,
    client_name="",
    tokens=100,
    duration=60.0,
    note="",
):
    created = NOW - age_days * DAY
    run = Run.objects.create(
        run_id=run_id,
        idea=idea,
        status=status,
        client_name=client_name,
        created_at=timezone.now() - timedelta(seconds=age_days * DAY),
    )
    Stage.objects.create(
        run=run,
        key="product",
        role="pm",
        model="mock",
        status="done",
        started_at=timezone.now() - timedelta(seconds=age_days * DAY),
        finished_at=timezone.now() - timedelta(seconds=age_days * DAY) + timedelta(seconds=duration),
        tokens_prompt=tokens // 2,
        tokens_completion=tokens - tokens // 2,
    )
    run.dir.mkdir(parents=True, exist_ok=True)
    if note:
        (run.dir / "note.txt").write_text(note, encoding="utf-8")
    return run


def test_empty_window(db):
    md = build_digest(days=7, now=NOW)
    assert "تقرير وكالة" in md
    assert "مفيش تشغيلات" in md


def test_counts_and_totals(db):
    _make_run("r1", "فكرة أولى", status="done", tokens=200, duration=120)
    _make_run("r2", "فكرة تانية", status="failed", age_days=2, tokens=50)
    _make_run("r3", "فكرة تالته", status="running", age_days=3)
    md = build_digest(days=7, now=NOW)
    assert "إجمالي التشغيلات: 3" in md
    assert "ناجحة: 1" in md
    assert "فاشلة: 1" in md
    assert "شغالة دلوقتي: 1" in md
    assert "نسبة النجاح: 50%" in md
    assert "إجمالي التوكنز: 350" in md
    assert "2د 0ث" in md


def test_window_excludes_old_runs(db):
    _make_run("r1", "جديدة", age_days=1)
    _make_run("r2", "قديمة", age_days=10)
    md = build_digest(days=7, now=NOW)
    assert "جديدة" in md
    assert "قديمة" not in md
    assert "إجمالي التشغيلات: 1" in md


def test_per_client_table(db):
    _make_run("r1", "شغل عند كافيه النور", client_name="كافيه النور")
    _make_run("r2", "شغل تاني لنفس العميل", client_name="كافيه النور")
    _make_run("r3", "شغل عيادة", client_name="عيادة سمايل")
    md = build_digest(days=7, now=NOW)
    assert "## حسب العميل" in md
    assert "كافيه النور" in md
    assert "عيادة سمايل" in md
    row = next(l for l in md.splitlines() if l.startswith("| كافيه النور"))
    assert "| 2 |" in row


def test_no_client_table_when_only_unset(db):
    _make_run("r1", "من غير عميل")
    md = build_digest(days=7, now=NOW)
    assert "## حسب العميل" not in md


def test_notes_and_failed_section(db):
    _make_run("r1", "بومبو", status="failed", note="العميل عايز نسخة موبايل")
    md = build_digest(days=7, now=NOW)
    assert "ملاحظة: العميل عايز نسخة موبايل" in md
    assert "## الفاشل — محتاج عين" in md
    assert "r1" in md


def test_days_must_be_positive(db):
    with pytest.raises(ValueError):
        build_digest(days=0, now=NOW)


def test_client_filter(db):
    _make_run("r1", "شغل كافيه", client_name="كافيه النور")
    _make_run("r2", "شغل عيادة", client_name="عيادة سمايل")
    _make_run("r3", "شغل من غير عميل")
    md = build_digest(days=7, now=NOW, client="كافيه النور")
    assert "عميل: كافيه النور" in md
    assert "شغل كافيه" in md
    assert "شغل عيادة" not in md
    assert "شغل من غير عميل" not in md
    assert "إجمالي التشغيلات: 1" in md
    assert "## حسب العميل" not in md


def test_client_filter_case_insensitive(db):
    _make_run("r1", "شغل", client_name="Cafe Noor")
    md = build_digest(days=7, now=NOW, client="cafe noor")
    assert "إجمالي التشغيلات: 1" in md


def test_digest_survives_null_and_wrong_typed_fields(db):
    # the original guarded against a state.json with null idea / created_at /
    # token counts killing the whole report; the DB now enforces most of it,
    # so this pins the tolerant rendering that remains
    _make_run("20261206-100000-aaa111", "فكرة")
    Run.objects.create(run_id="20261206-120000-ccc333", idea="5", status="done")
    Run.objects.create(run_id="20261206-130000-ddd444", idea="", status="done")
    text = build_digest(days=7, now=NOW)
    assert "تقرير وكالة" in text
    assert "20261206-130000-ddd444" in text  # a blank idea renders the run id
    assert "— 5 (" in text
