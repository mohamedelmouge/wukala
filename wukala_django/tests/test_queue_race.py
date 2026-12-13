"""Two ordering bugs in the run plumbing, found by reading it.

1. `pump_queue` marked its queue item "running" *after* starting the run. A
   run that finishes quickly calls back into `_settle_item`, which writes
   "done"; the pump then wrote "running" over it, so the item looked stuck
   until something else reconciled the queue.
2. `services._threads` appended every worker and never pruned, so a server
   that runs for weeks accumulated one dead Thread object per run.
"""
import pytest
from django.contrib.auth import get_user_model

from wk_runs import ops, services
from wk_runs.models import QueueItem, Run


@pytest.fixture
def user(db):
    return get_user_model().objects.create_user("mona", password="x", is_staff=True)


def _queued(user, idea="فكرة"):
    return QueueItem.objects.create(idea=idea, owner=user, status="queued")


def test_a_run_that_finishes_immediately_leaves_its_item_done(monkeypatch, tmp_path, user):
    """The fake worker calls back before `start_run_background` returns - the
    worst case for the old ordering."""
    calls = []

    def fake_start(idea="", client_name="", client="", stack="", owner=None,
                   resume_run_id="", provider="", on_done=None):
        run = Run.objects.create(idea=idea, status="done", owner=owner, run_dir=str(tmp_path / "r"))
        calls.append(run.run_id)
        if on_done is not None:
            on_done(run)  # finished before we hand it back
        return run

    monkeypatch.setattr(ops, "start_run_background", fake_start)
    item = _queued(user)
    started = ops.pump_queue()
    assert started is not None
    item.refresh_from_db()
    assert item.status == "done"  # not overwritten back to "running"
    assert item.run is not None and item.run.run_id == calls[0]


def test_an_instant_run_does_not_deadlock_the_pump(monkeypatch, tmp_path, user):
    """The callback re-enters pump_queue while the pump holds its lock. With a
    plain Lock that deadlocks and the queue stops for good."""
    import threading

    def fake_start(idea="", client_name="", client="", stack="", owner=None,
                   resume_run_id="", provider="", on_done=None):
        run = Run.objects.create(idea=idea, status="done", owner=owner, run_dir=str(tmp_path / "r"))
        if on_done is not None:
            on_done(run)
        return run

    monkeypatch.setattr(ops, "start_run_background", fake_start)
    _queued(user, "أول فكرة")
    _queued(user, "تاني فكرة")

    done = threading.Event()

    def pump():
        ops.pump_queue()
        done.set()

    worker = threading.Thread(target=pump, daemon=True)
    worker.start()
    assert done.wait(10), "pump_queue deadlocked"
    assert QueueItem.objects.filter(status="done").count() == 2


def test_finished_threads_are_dropped_from_the_registry():
    class _T:
        def __init__(self, alive):
            self._alive = alive

        def is_alive(self):
            return self._alive

    live = _T(True)
    services._threads[:] = [_T(False), _T(False)]
    services._remember(live)
    assert services._threads == [live]
    services._threads[:] = []
