"""The retry wrapper around the engine's writes."""
import pytest
from django.db import IntegrityError, OperationalError

from wk_runs.dbsafe import is_lock_error, write


def test_is_lock_error_markers():
    assert is_lock_error(OperationalError("database is locked"))
    assert is_lock_error(OperationalError("database table is locked: wk_runs_run"))
    assert is_lock_error(OperationalError("database is busy"))
    assert is_lock_error(OperationalError("no such table: wk_runs_run")) is False


def test_write_retries_a_locked_database_then_succeeds():
    calls = []

    def flaky():
        calls.append(1)
        if len(calls) < 3:
            raise OperationalError("database is locked")
        return "ok"

    assert write(flaky, base_delay=0.001) == "ok"
    assert len(calls) == 3


def test_write_lets_other_errors_through():
    calls = []

    def broken():
        calls.append(1)
        raise OperationalError("no such table: wk_runs_run")

    with pytest.raises(OperationalError):
        write(broken, base_delay=0.001)
    assert len(calls) == 1  # not retried


def test_write_raises_after_the_last_attempt():
    calls = []

    def always_locked():
        calls.append(1)
        raise OperationalError("database is locked")

    with pytest.raises(OperationalError):
        write(always_locked, attempts=3, base_delay=0.001)
    assert len(calls) == 3


def test_write_does_not_swallow_a_constraint_error():
    def duplicate():
        raise IntegrityError("UNIQUE constraint failed: wk_runs_run.run_id")

    with pytest.raises(IntegrityError):
        write(duplicate, base_delay=0.001)
