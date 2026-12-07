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


def ensure_schema() -> bool:
    """Migrate when the schema is missing. Returns True when it migrated."""
    if schema_ready():
        return False
    from django.core.management import call_command

    call_command("migrate", verbosity=0, interactive=False)
    return True
