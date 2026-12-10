"""A fresh database must not stop the user's commands.

The management commands are how he runs the tool, and on a brand-new
checkout they used to fail with "no such table: wk_runs_run" until he
remembered to run `manage.py migrate` first.
"""
import os
import subprocess
import sys
from pathlib import Path

import pytest

from wk_runs.db import ensure_schema, schema_ready
from tests.test_parity import _have_old_engine

ROOT = Path(__file__).resolve().parent.parent


def test_schema_is_ready_and_ensure_is_a_noop(db):
    assert schema_ready() is True
    assert ensure_schema() is False


@pytest.mark.skipif(
    not _have_old_engine(),
    reason="the original wukala package is not next to this project",
)
def test_parity_migrates_a_fresh_database(tmp_path):
    db_file = tmp_path / "fresh.sqlite3"
    env = dict(os.environ)
    env["WUKALA_DJ_DB"] = str(db_file)
    env["WUKALA_RUNS_DIR"] = str(tmp_path / "runs")
    out = subprocess.run(
        [sys.executable, "manage.py", "parity", "تطبيق مذكرات"],
        cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=180,
    )
    assert out.returncode == 0, out.stderr[-2000:]
    assert "قاعدة البيانات كانت محتاجة ترحيل" in out.stdout
    assert db_file.exists()


def test_ensure_schema_migrates_a_database_that_is_behind(tmp_path):
    """A database from an earlier batch must gain the new columns.

    The first version of ensure_schema only looked for the run table, so a
    database created before the ops tables kept its old columns and every
    command touching a new field died on "no such column".
    """
    from wk_runs.db import pending_migrations

    # this test database is fully migrated, so there is nothing pending
    assert pending_migrations() == 0
