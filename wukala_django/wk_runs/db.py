"""Make a fresh checkout usable: create the schema before a command needs it.

The management commands are the user's entry points (`manage.py wukala_run`,
`parity`, ...). On a brand-new database they used to die with "no such table:
wk_runs_run", which is a Django fact but not a useful message. `ensure_schema`
runs the migrations once when the run table is missing and says what it did.
"""
from __future__ import annotations

from django.db import OperationalError, connection


def schema_ready() -> bool:
    """True when the wukala tables exist."""
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1 FROM wk_runs_run LIMIT 1")
        return True
    except OperationalError:
        return False


def pending_migrations() -> int:
    """How many migrations this database has not applied yet."""
    from django.db.migrations.executor import MigrationExecutor

    executor = MigrationExecutor(connection)
    return len(executor.migration_plan(executor.loader.graph.leaf_nodes()))


def ensure_schema() -> bool:
    """Migrate when the schema is missing or behind. Returns True when it did.

    The first version only looked for the run table, which was enough while
    the schema never changed. It changes now (the ops tables, pins, archives),
    so a database created by an earlier batch would keep the old columns and
    every command touching a new field would die on "no such column".
    """
    from django.core.management import call_command

    if not pending_migrations():
        return False
    call_command("migrate", verbosity=0, interactive=False)
    return True
