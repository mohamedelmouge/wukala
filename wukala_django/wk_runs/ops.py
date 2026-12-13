"""Company operations on top of the models: clients, ideas, queue, schedules,
pins and archives.

Ported from `wukala/ops.py`. The original kept six JSON files next to the runs
root and guarded each with a lock; here the database holds the rows, so a
transaction replaces the lock and a crash cannot leave a half-written file.
The shapes the API returns are unchanged - epoch floats for the times, the
same keys - because the pages read them.
"""
from __future__ import annotations

import threading
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from .models import Client, Idea, QueueItem, Run, Schedule
from .services import start_run_background

MAX_IDEA_CHARS = 2000
# A run's idea goes into every stage's prompt, so it has a ceiling of its own -
# generous enough for a real brief, small enough that a pasted document cannot
# fill the model's context on every call.
MAX_RUN_IDEA_CHARS = 20000
# one company, one process: the same single lock the original held around its
# pump. Two callers (a finishing run's callback and the tick) must never pick
# the same queued item and start two runs for it.
# Reentrant on purpose: a run that finishes instantly calls back into
# _settle_item -> pump_queue from inside the pump, and a plain Lock deadlocks
# there (the queue then stops for the life of the process).
_pump_lock = threading.RLock()
MAX_EVERY_MINUTES = 10080


# -- serialisers (the original payload shapes) ------------------------------


def _ts(value):
    return value.timestamp() if value else 0


def client_dict(client: Client) -> dict:
    return {
        "id": client.public_id,
        "name": client.name,
        "company": client.company,
        "notes": client.notes,
        "templates": list(client.templates or []),
        "created_at": _ts(client.created_at),
    }


def idea_dict(idea: Idea) -> dict:
    return {
        "id": idea.public_id,
        "text": idea.text,
        "client_id": idea.client.public_id if idea.client else "",
        "created_at": _ts(idea.created_at),
        "status": idea.status,
        "run_id": idea.run.run_id if idea.run else "",
    }


def queue_dict(item: QueueItem) -> dict:
    return {
        "id": item.public_id,
        "idea": item.idea,
        "stack": item.stack,
        "client_id": item.client.public_id if item.client else "",
        "added_at": _ts(item.added_at),
        "status": item.status,
        "run_id": item.run.run_id if item.run else "",
    }


def schedule_dict(schedule: Schedule) -> dict:
    return {
        "id": schedule.public_id,
        "idea": schedule.idea,
        "client_id": schedule.client.public_id if schedule.client else "",
        "every_minutes": schedule.every_minutes or 0,
        "next_fire": _ts(schedule.next_fire),
        "enabled": bool(schedule.enabled),
        "last_fired": _ts(schedule.last_fired),
        "created_at": _ts(schedule.created_at),
    }


# -- clients ----------------------------------------------------------------


def list_clients() -> list[Client]:
    return list(Client.objects.all())


def _client_from(data: dict):
    cid = str(data.get("client_id") or data.get("id") or "").strip()
    if not cid:
        return None
    return Client.objects.filter(public_id=cid).first()


def save_client(data: dict) -> Client:
    """Create or update a client profile. Raises ValueError without a name."""
    name = str(data.get("name", "")).strip()[:120]
    if not name:
        raise ValueError("name is required")
    cid = str(data.get("id", "")).strip()
    client = Client.objects.filter(public_id=cid).first() if cid else None
    if client is None:
        client = Client()
    client.name = name
    client.company = str(data.get("company", "")).strip()[:120]
    client.notes = str(data.get("notes", "")).strip()[:4000]
    if "templates" in data:
        raw = data.get("templates")
        if isinstance(raw, list):
            client.templates = [str(t).strip()[:300] for t in raw if str(t).strip()][:12]
        else:
            client.templates = []
    client.save()
    return client


def clean_run_idea(text) -> tuple[str, str]:
    """(idea, error). Empty idea is an error; an over-long one is refused
    rather than silently cut, so the client sees what happened."""
    idea = str(text or "").strip()
    if not idea:
        return "", "idea is required"
    if len(idea) > MAX_RUN_IDEA_CHARS:
        return "", (
            f"الفكرة طويلة أكتر من {MAX_RUN_IDEA_CHARS} حرف - اختصرها لفقرة، "
            "وحط التفاصيل في ملف العميل."
        )
    return idea, ""


def delete_client(cid: str) -> bool:
    deleted, _ = Client.objects.filter(public_id=cid).delete()
    return bool(deleted)


def client_brief(client) -> tuple:
    """(client_name, brief) for a run, or ("", "") when there is no client."""
    if client is None:
        return "", ""
    return client.name, client.brief


# -- ideas inbox ------------------------------------------------------------


def list_ideas() -> list[Idea]:
    return list(Idea.objects.select_related("client", "run"))


def add_idea(data: dict, owner=None) -> Idea:
    """Add an idea to the inbox. Raises ValueError without text."""
    text = str(data.get("text", "")).strip()[:MAX_IDEA_CHARS]
    if not text:
        raise ValueError("text is required")
    idea = Idea(text=text, client=_client_from(data), owner=owner)
    idea.save()
    return idea


def delete_idea(idea_id: str) -> bool:
    deleted, _ = Idea.objects.filter(public_id=idea_id).delete()
    return bool(deleted)


def start_idea(idea_id: str, owner=None):
    """Start a run from an inbox idea. Returns the Run, or None when the idea
    is unknown or was already started."""
    idea = Idea.objects.select_related("client").filter(public_id=idea_id).first()
    if idea is None or idea.status != "inbox":
        return None
    client_name, brief = client_brief(idea.client)
    run = start_run_background(
        idea.text, client_name=client_name, client=brief, owner=owner or idea.owner
    )
    idea.status = "started"
    idea.run = run
    idea.save(update_fields=["status", "run"])
    return run


# -- run queue --------------------------------------------------------------


def list_queue() -> list[QueueItem]:
    return list(QueueItem.objects.select_related("client", "run"))


def enqueue(data: dict, owner=None) -> QueueItem:
    """Put an idea in the queue and start it if nothing is running."""
    idea = str(data.get("idea", "")).strip()[:MAX_IDEA_CHARS]
    if not idea:
        raise ValueError("idea is required")
    stack = str(data.get("stack", "")).strip()
    if stack:
        # M146: validate at enqueue, not in the background thread where a bad
        # stack used to die with a raw traceback and a silently failed item.
        from wk_teams.stacks import STACKS, valid_stack

        if not valid_stack(stack):
            raise ValueError(
                "unknown stack " + repr(stack) + "; known: " + ", ".join(sorted(STACKS))
            )
    item = QueueItem(idea=idea, stack=stack, client=_client_from(data), owner=owner)
    item.save()
    pump_queue()
    # pump_queue works on its own copy of the row, so read back what it did:
    # an item that started immediately comes back as running with its run id
    item.refresh_from_db()
    return item


def dequeue(qid: str) -> bool:
    """Cancel a still-queued item. A running or finished item stays."""
    deleted, _ = QueueItem.objects.filter(public_id=qid, status="queued").delete()
    return bool(deleted)


def _retry_db(call, attempts: int = 20):
    """Run a small write, waiting out sqlite's "database is locked".

    The queue advances from the run's own thread, which is the same moment
    another run may be writing; on sqlite that can collide. Losing the retry
    would leave an item stuck on "running" forever, so it is worth the loop.
    """
    import time

    from django.db import OperationalError

    for attempt in range(attempts):
        try:
            return call()
        except OperationalError:
            if attempt == attempts - 1:
                raise
            time.sleep(0.05 * (attempt + 1))
    return None


def _settle_item(item_id: int, run) -> None:
    """A finished run tells its queue item, then the next idea starts."""

    def write():
        item = QueueItem.objects.filter(pk=item_id).first()
        if item is None:
            return False
        status = getattr(run, "status", "failed") if run is not None else "failed"
        item.status = "done" if status == "done" else "failed"
        item.save(update_fields=["status"])
        return True

    if _retry_db(write):
        _retry_db(pump_queue)


def pump_queue():
    """Start the next queued idea when nothing is running."""
    with _pump_lock:
        return _pump_queue_locked()


def _pump_queue_locked():
    if Run.objects.filter(status="running").exists():
        return None
    item = QueueItem.objects.filter(status="queued").order_by("added_at", "id").first()
    if item is None:
        return None
    client_name, brief = client_brief(item.client)
    item_pk = item.pk
    # mark it running BEFORE the run starts: a fast run can finish (and tell
    # its item) before this function gets its row back, and the old order then
    # wrote "running" over the "done" the callback had just set
    item.status = "running"
    item.save(update_fields=["status"])
    run = start_run_background(
        item.idea,
        client_name=client_name,
        client=brief,
        stack=item.stack,
        owner=item.owner,
        on_done=lambda finished: _settle_item(item_pk, finished),
    )
    item.run = run
    item.save(update_fields=["run"])
    return item


def settle_queue():
    """Mark queue items whose run has finished, and start the next one.

    The original updated its item from a callback inside the run thread. In
    Django the thread writes the run row, so the queue reconciles from it -
    the same end state, and it survives a restart mid-run.
    """
    running = {r.run_id: r for r in Run.objects.filter(status__in=("running", "done", "failed", "canceled"))}
    changed = False
    for item in QueueItem.objects.filter(status="running").select_related("run"):
        if item.run is None:
            item.status = "failed"
            item.save(update_fields=["status"])
            changed = True
            continue
        run = running.get(item.run.run_id)
        if run is None:
            continue
        if run.status in ("done", "failed", "canceled"):
            item.status = "done" if run.status == "done" else "failed"
            item.save(update_fields=["status"])
            changed = True
    started = pump_queue()
    return changed or started is not None


# -- schedules --------------------------------------------------------------


def list_schedules() -> list[Schedule]:
    return list(Schedule.objects.select_related("client"))


def save_schedule(data: dict, owner=None) -> Schedule:
    """Schedule an idea to fire once (in_minutes) or repeat (every_minutes)."""
    idea = str(data.get("idea", "")).strip()[:MAX_IDEA_CHARS]
    if not idea:
        raise ValueError("idea is required and every_minutes must be 1-10080")
    try:
        in_minutes = max(0.0, float(data.get("in_minutes") or 0))
    except (TypeError, ValueError):
        in_minutes = 0.0
    try:
        every_minutes = float(data.get("every_minutes") or 0)
    except (TypeError, ValueError):
        every_minutes = 0.0
    if every_minutes and not (1 <= every_minutes <= MAX_EVERY_MINUTES):
        raise ValueError("idea is required and every_minutes must be 1-10080")
    schedule = Schedule(
        idea=idea,
        client=_client_from(data),
        owner=owner,
        every_minutes=every_minutes or 0,
        next_fire=timezone.now() + timedelta(minutes=in_minutes),
    )
    schedule.save()
    return schedule


def delete_schedule(sid: str) -> bool:
    deleted, _ = Schedule.objects.filter(public_id=sid).delete()
    return bool(deleted)


def fire_due_schedules(now=None) -> list[QueueItem]:
    """Fire every due schedule into the queue; returns the items it queued."""
    now = now or timezone.now()
    queued = []
    with transaction.atomic():
        due = list(Schedule.objects.select_for_update().filter(enabled=True, next_fire__lte=now))
        for schedule in due:
            schedule.last_fired = now
            if schedule.every_minutes:
                schedule.next_fire = now + timedelta(minutes=schedule.every_minutes)
            else:
                schedule.enabled = False
            schedule.save(update_fields=["last_fired", "next_fire", "enabled"])
    for schedule in due:
        try:
            queued.append(
                enqueue(
                    {
                        "idea": schedule.idea,
                        "client_id": schedule.client.public_id if schedule.client else "",
                    },
                    owner=schedule.owner,
                )
            )
        except ValueError:
            continue
    return queued


# -- pins and archives ------------------------------------------------------


def toggle_pin(run: Run) -> bool:
    run.pinned = not run.pinned
    run.save(update_fields=["pinned"])
    return run.pinned


def toggle_archive(run: Run) -> bool:
    run.archived = not run.archived
    run.save(update_fields=["archived"])
    return run.archived
