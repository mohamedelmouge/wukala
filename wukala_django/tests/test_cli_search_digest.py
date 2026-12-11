"""The two terminal commands the original had and this build did not.

`wukala search` and `wukala digest` existed only as modules and API routes
here; the user works from the terminal, so a feature with no command in front
of it is not parity. Both are ported from the original CLI's own branches:
same lines on stdout, same `no matches`, same `wrote <path>`, same non-zero
exit on a bad argument.
"""
import json
from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from wk_runs.models import Run


def _make_run(tmp_path, run_id, idea, files, archived=False, status="done", client="كافيه النور"):
    run_dir = tmp_path / "runs" / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    Run.objects.create(
        run_id=run_id,
        idea=idea,
        status=status,
        run_dir=str(run_dir),
        archived=archived,
        client_name=client,
    )
    for rel, content in files.items():
        path = run_dir / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    return run_dir


def _out(command, *args):
    buf = StringIO()
    call_command(command, *args, stdout=buf)
    return buf.getvalue()


def test_search_prints_the_original_line_format(tmp_path, db):
    _make_run(tmp_path, "r1", "عيادة", {"01-research.md": "الحجز أونلاين منتشر"})
    out = _out("wukala_search", "الحجز")
    assert "r1" in out and "01-research.md:1" in out and "الحجز أونلاين منتشر" in out


def test_search_no_matches(tmp_path, db):
    _make_run(tmp_path, "r1", "عيادة", {"01-research.md": "سطر"})
    assert _out("wukala_search", "مش موجود").strip() == "no matches"


def test_search_empty_query_is_an_error(tmp_path, db):
    with pytest.raises(SystemExit) as exc:
        call_command("wukala_search", "   ", stdout=StringIO(), stderr=StringIO())
    assert exc.value.code == 1


def test_search_limit_and_archived(tmp_path, db):
    _make_run(tmp_path, "r1", "قديمة", {"01-research.md": "كنز\n" * 50}, archived=True)
    assert _out("wukala_search", "كنز").strip() == "no matches"
    out = _out("wukala_search", "كنز", "--archived")
    assert out.count("01-research.md") == 50
    out = _out("wukala_search", "كنز", "--archived", "--limit", "3")
    assert out.count("01-research.md") == 3


def test_digest_prints_markdown(tmp_path, db):
    _make_run(tmp_path, "r1", "تطبيق كافيه", {"01-research.md": "بحث"})
    out = _out("wukala_digest")
    assert "تقرير وكالة" in out
    assert "تطبيق كافيه" in out


def test_digest_out_writes_the_file(tmp_path, db):
    _make_run(tmp_path, "r1", "تطبيق كافيه", {"01-research.md": "بحث"})
    target = tmp_path / "week.md"
    out = _out("wukala_digest", "--out", str(target))
    assert out.strip() == f"wrote {target}"
    assert "تقرير وكالة" in target.read_text(encoding="utf-8")


def test_digest_client_filter(tmp_path, db):
    _make_run(tmp_path, "r1", "تطبيق كافيه", {"01-research.md": "بحث"})
    _make_run(tmp_path, "r2", "تطبيق تاني", {"01-research.md": "بحث"}, client="عميل تاني")
    out = _out("wukala_digest", "--client", "كافيه النور")
    assert "تطبيق كافيه" in out
    assert "تطبيق تاني" not in out


def test_digest_bad_days_is_an_error(tmp_path, db):
    with pytest.raises(SystemExit) as exc:
        call_command("wukala_digest", "--days", "0", stdout=StringIO(), stderr=StringIO())
    assert exc.value.code == 1


def test_both_are_reachable_through_the_entry_point(tmp_path, db):
    _make_run(tmp_path, "r1", "عيادة", {"01-research.md": "الحجز أونلاين"})
    out = _out("wukala", "search", "الحجز")
    assert "r1" in out
    out = _out("wukala", "digest")
    assert "تقرير وكالة" in out


def test_roles_and_remote_enable_are_reachable_too(tmp_path, db):
    # the original's last two words: `roles` lists the roster, `remote-enable`
    # is the third-party consent prompt behind `wukala provider enable` (which
    # asks on stdin, so this test only proves the word reaches it)
    out = _out("wukala", "roles")
    assert "researcher" in out and "model=" in out
    listed = _out("wukala", "help")
    assert "remote-enable" in listed and "roles" in listed
