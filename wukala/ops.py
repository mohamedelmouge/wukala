"""Company operations: the service layer shared by every wukala interface.

Extracted from web.py during the Django port (D2). Pure refactor: no
behavior change. The legacy CompanyServer subclasses this; the Django
views hold one instance in their context.
"""
from __future__ import annotations

import json
import shutil
import threading
import time
from pathlib import Path

from .config import Config
from .direct import make_client
from .llm import MockLLM, OpenAICompatibleClient
from .pipeline import STAGES, STAGE_TITLES_AR, Pipeline
from .roles import ROLE_BY_KEY
from .state import RunState, list_runs



def _atomic_write(path, text: str) -> None:
    """M142: write-then-rename so a crash mid-save never leaves a truncated
    pins/archives/queue/ideas/clients/schedules/config file."""
    path = Path(path)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


class CompanyOps:
    """All company behavior, independent of the HTTP layer.

    Both backends (the legacy stdlib server and the Django app) drive this
    same object, so the CLI, the old UI, and the Django UI can never
    disagree about state. State lives in JSON files next to runs_root.
    """

    def __init__(self, config: Config, provider: str, runs_root: Path):
        self.config = config
        self.provider = provider
        self.runs_root = runs_root
        self.threads: list = []
        self.active: dict = {}  # run_id -> thread currently executing it
        self.clients_path = runs_root.parent / "wukala.clients.json"
        self.clients_lock = threading.Lock()
        self.ideas_path = runs_root.parent / "wukala.ideas.json"
        self.ideas_lock = threading.RLock()
        self.queue_path = runs_root.parent / "wukala.queue.json"
        self.queue_lock = threading.RLock()
        self.pump_lock = threading.Lock()
        self.schedules_path = runs_root.parent / "wukala.schedules.json"
        self.schedules_lock = threading.RLock()
        self.pins_path = runs_root.parent / "wukala.pins.json"
        self.pins_lock = threading.RLock()
        self.archives_path = runs_root.parent / "wukala.archives.json"
        self.archives_lock = threading.RLock()

    def make_pipeline(self) -> Pipeline:
        llm = (
            MockLLM()
            if self.provider == "mock"
            else make_client(self.config)
        )
        return Pipeline(self.config, llm, runs_root=self.runs_root)

    def _launch(self, target) -> threading.Thread:
        thread = threading.Thread(target=target, daemon=True)
        thread.start()
        self.threads.append(thread)
        return thread

    # -- client profiles ----------------------------------------------------

    def list_clients(self) -> list:
        with self.clients_lock:
            return self._read_clients()

    def _read_clients(self) -> list:
        try:
            return json.loads(self.clients_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []

    def _write_clients(self, clients: list) -> None:
        _atomic_write(self.clients_path, json.dumps(clients, ensure_ascii=False, indent=2))

    def save_client(self, data: dict) -> dict:
        """Create or update a client profile. Returns the saved client."""
        with self.clients_lock:
            clients = self._read_clients()
            cid = str(data.get("id", "")).strip()
            existing = next((c for c in clients if c["id"] == cid), None) if cid else None
            if existing is None:
                import uuid

                existing = {
                    "id": uuid.uuid4().hex[:8],
                    "created_at": time.time(),
                }
                clients.append(existing)
            existing["name"] = str(data.get("name", "")).strip()[:120]
            existing["company"] = str(data.get("company", "")).strip()[:120]
            existing["notes"] = str(data.get("notes", "")).strip()[:4000]
            if "templates" in data:
                raw_templates = data.get("templates")
                if isinstance(raw_templates, list):
                    existing["templates"] = [
                        str(t).strip()[:300] for t in raw_templates if str(t).strip()
                    ][:12]
                else:
                    existing["templates"] = []
            self._write_clients(clients)
            return existing

    def delete_client(self, cid: str) -> bool:
        with self.clients_lock:
            clients = self._read_clients()
            remaining = [c for c in clients if c["id"] != cid]
            if len(remaining) == len(clients):
                return False
            self._write_clients(remaining)
            return True

    def client_brief(self, cid: str):
        """(client_name, brief) for a run, or ("", "") when unknown."""
        for c in self.list_clients():
            if c["id"] == cid:
                brief = f"Name: {c['name']}"
                if c.get("company"):
                    brief += f"\nCompany: {c['company']}"
                if c.get("notes"):
                    brief += f"\nNotes: {c['notes']}"
                return c["name"], brief
        return "", ""

    # -- ideas inbox ----------------------------------------------------------

    def list_ideas(self) -> list:
        with self.ideas_lock:
            try:
                return json.loads(self.ideas_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return []

    def _write_ideas(self, ideas: list) -> None:
        _atomic_write(self.ideas_path, json.dumps(ideas, ensure_ascii=False, indent=2))

    def add_idea(self, data: dict) -> dict:
        import uuid

        text = str(data.get("text", "")).strip()[:2000]
        if not text:
            return {}
        with self.ideas_lock:
            ideas = self.list_ideas()
            item = {
                "id": uuid.uuid4().hex[:8],
                "text": text,
                "client_id": str(data.get("client_id", "")).strip(),
                "created_at": time.time(),
                "status": "inbox",
                "run_id": "",
            }
            ideas.insert(0, item)
            self._write_ideas(ideas)
            return item

    def delete_idea(self, idea_id: str) -> bool:
        with self.ideas_lock:
            ideas = self.list_ideas()
            remaining = [i for i in ideas if i["id"] != idea_id]
            if len(remaining) == len(ideas):
                return False
            self._write_ideas(remaining)
            return True

    def start_idea(self, idea_id: str, owner: str = ""):
        """Start a run from an inbox idea. Returns run_id or ""."""
        with self.ideas_lock:
            ideas = self.list_ideas()
            item = next((i for i in ideas if i["id"] == idea_id), None)
            if item is None or item["status"] != "inbox":
                return ""
        client_name, brief = self.client_brief(item.get("client_id", ""))
        run_id = self.start_run(
            item["text"], client_name=client_name, client=brief, owner=owner
        )
        if run_id:
            with self.ideas_lock:
                ideas = self.list_ideas()
                for i in ideas:
                    if i["id"] == idea_id:
                        i["status"] = "started"
                        i["run_id"] = run_id
                self._write_ideas(ideas)
        return run_id

    def _launch_run(
        self,
        idea: str,
        client_name: str = "",
        client: str = "",
        on_done=None,
        stack: str = "",
        owner: str = "",
    ) -> str:
        pipe = self.make_pipeline()
        holder: dict = {}

        def work():
            try:
                holder["state"] = pipe.start(
                    idea, client_name=client_name, client=client, stack=stack,
                    owner=owner,
                )
            finally:
                st = holder.get("state")
                if st is not None:
                    self.active.pop(st.run_id, None)
                    self._notify_finished(st)
                if on_done is not None:
                    try:
                        on_done(st)
                    except Exception:
                        pass

        thread = self._launch(work)
        thread.join(timeout=0.5)
        state = holder.get("state")
        run_id = state.run_id if state is not None else (list_runs(self.runs_root) or [""])[0]
        if run_id and thread.is_alive():
            self.active[run_id] = thread
        return run_id

    def _notify_finished(self, state) -> None:
        """Fire the configured webhook for a finished run (M37). Never raises."""
        try:
            from .notify import notify_run_finished

            notify_run_finished(self.config, state)
        except Exception:
            pass

    def _active_prune(self) -> None:
        """Drop finished threads from the active map (registration races)."""
        for key in [k for k, t in self.active.items() if not t.is_alive()]:
            self.active.pop(key, None)

    def start_run(
        self, idea: str, client_name: str = "", client: str = "", stack: str = "",
        owner: str = "",
    ) -> str:
        if stack:
            from .stacks import valid_stack

            if not valid_stack(stack):
                from .stacks import STACKS

                raise ValueError(
                    "unknown stack "
                    + repr(stack)
                    + "; known: "
                    + ", ".join(sorted(STACKS))
                )
        run_id = self._launch_run(
            idea,
            client_name=client_name,
            client=client,
            on_done=lambda st: self._pump_queue(),
            stack=stack,
            owner=owner,
        )
        return run_id

    # -- pinned runs ----------------------------------------------------------

    def list_pins(self) -> list:
        with self.pins_lock:
            try:
                return json.loads(self.pins_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return []

    def toggle_pin(self, run_id: str) -> bool:
        """Pin/unpin a run. Returns the new pinned state."""
        with self.pins_lock:
            pins = self.list_pins()
            if run_id in pins:
                pins = [p for p in pins if p != run_id]
                pinned = False
            else:
                pins.append(run_id)
                pinned = True
            _atomic_write(self.pins_path, json.dumps(pins, ensure_ascii=False))
            return pinned

    def list_archives(self) -> list:
        with self.archives_lock:
            try:
                return json.loads(self.archives_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return []

    def toggle_archive(self, run_id: str) -> bool:
        """Archive/unarchive a run. Returns the new archived state."""
        with self.archives_lock:
            archives = self.list_archives()
            if run_id in archives:
                archives = [a for a in archives if a != run_id]
                archived = False
            else:
                archives.append(run_id)
                archived = True
            _atomic_write(self.archives_path, json.dumps(archives, ensure_ascii=False))
            return archived

    # -- scheduled runs ------------------------------------------------------

    def list_schedules(self) -> list:
        with self.schedules_lock:
            try:
                return json.loads(self.schedules_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return []

    def _write_schedules(self, items: list) -> None:
        _atomic_write(self.schedules_path, json.dumps(items, ensure_ascii=False, indent=2))

    def save_schedule(self, data: dict) -> dict:
        """Schedule an idea to fire once (in_minutes) or recur (every_minutes)."""
        import uuid

        idea = str(data.get("idea", "")).strip()[:2000]
        if not idea:
            return {}
        try:
            in_minutes = max(0.0, float(data.get("in_minutes") or 0))
        except (TypeError, ValueError):
            in_minutes = 0.0
        try:
            every_minutes = float(data.get("every_minutes") or 0)
        except (TypeError, ValueError):
            every_minutes = 0.0
        if every_minutes and not (1 <= every_minutes <= 10080):
            return {}
        now = time.time()
        item = {
            "id": uuid.uuid4().hex[:8],
            "idea": idea,
            "client_id": str(data.get("client_id", "")).strip(),
            "owner": str(data.get("owner", ""))[:150],
            "every_minutes": every_minutes or 0,
            "next_fire": now + in_minutes * 60,
            "enabled": True,
            "last_fired": 0,
            "created_at": now,
        }
        with self.schedules_lock:
            items = self.list_schedules()
            items.append(item)
            self._write_schedules(items)
        return item

    def delete_schedule(self, sid: str) -> bool:
        with self.schedules_lock:
            items = self.list_schedules()
            kept = [i for i in items if i["id"] != sid]
            if len(kept) == len(items):
                return False
            self._write_schedules(kept)
            return True

    def start_scheduler(self) -> None:
        """Background loop firing due schedules into the run queue."""

        def loop():
            while True:
                try:
                    self._fire_due_schedules()
                except Exception:
                    pass
                time.sleep(15)

        self._launch(loop)

    def _fire_due_schedules(self, now: float = None) -> None:
        now = time.time() if now is None else now
        due = []
        with self.schedules_lock:
            items = self.list_schedules()
            changed = False
            for item in items:
                if not item.get("enabled") or item.get("next_fire", 0) > now:
                    continue
                due.append({
                    "idea": item["idea"],
                    "client_id": item.get("client_id", ""),
                    "owner": item.get("owner", ""),
                })
                item["last_fired"] = now
                if item.get("every_minutes"):
                    item["next_fire"] = now + item["every_minutes"] * 60
                else:
                    item["enabled"] = False
                changed = True
            if changed:
                self._write_schedules(items)
        for payload in due:
            self.enqueue(payload)

    # -- run queue ------------------------------------------------------------

    def list_queue(self) -> list:
        with self.queue_lock:
            try:
                return json.loads(self.queue_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return []

    def _write_queue(self, items: list) -> None:
        _atomic_write(self.queue_path, json.dumps(items, ensure_ascii=False, indent=2))

    def enqueue(self, data: dict) -> dict:
        import uuid

        idea = str(data.get("idea", "")).strip()[:2000]
        if not idea:
            return {}
        stack = str(data.get("stack", "")).strip()
        if stack:
            # M146: validate at enqueue like start_run does; a bad stack used
            # to be accepted, then die in the background thread with a raw
            # traceback and a silently "failed" queue item.
            from .stacks import STACKS, valid_stack

            if not valid_stack(stack):
                raise ValueError(
                    "unknown stack " + repr(stack) + "; known: " + ", ".join(sorted(STACKS))
                )
        with self.queue_lock:
            items = self.list_queue()
            item = {
                "id": uuid.uuid4().hex[:8],
                "idea": idea,
            "stack": str(data.get("stack", "")).strip(),
                "owner": str(data.get("owner", ""))[:150],
                "client_id": str(data.get("client_id", "")).strip(),
                "added_at": time.time(),
                "status": "queued",  # queued | running | done | failed
                "run_id": "",
            }
            items.append(item)
            self._write_queue(items)
        self._pump_queue()
        return item

    def dequeue(self, qid: str) -> bool:
        """Cancel a still-queued item. Running/finished items stay."""
        with self.queue_lock:
            items = self.list_queue()
            item = next((i for i in items if i["id"] == qid), None)
            if item is None or item["status"] != "queued":
                return False
            items = [i for i in items if i["id"] != qid]
            self._write_queue(items)
            return True

    def _queue_update(self, qid: str, **fields) -> None:
        with self.queue_lock:
            items = self.list_queue()
            for i in items:
                if i["id"] == qid:
                    i.update(fields)
            self._write_queue(items)

    def _pump_queue(self) -> None:
        """Start the next queued idea when nothing is running."""
        with self.pump_lock:
            self._active_prune()
            if self.active:
                return
            item = next((i for i in self.list_queue() if i["status"] == "queued"), None)
            if item is None:
                return
            client_name, brief = self.client_brief(item.get("client_id", ""))
            qid = item["id"]

            def done(state):
                self._queue_update(
                    qid,
                    status=getattr(state, "status", "failed"),
                    run_id=getattr(state, "run_id", ""),
                )
                self._pump_queue()

            run_id = self._launch_run(
                item["idea"],
                client_name=client_name,
                client=brief,
                on_done=done,
                stack=item.get("stack", ""),
                owner=str(item.get("owner", "")),
            )
            # a fast run may have completed inline and already been marked done
            current = next((i for i in self.list_queue() if i["id"] == qid), None)
            if current is None or current["status"] != "queued":
                return
            if run_id:
                self._queue_update(qid, status="running", run_id=run_id)
            else:
                self._queue_update(qid, status="failed")

    def resume_run(self, run_id: str) -> bool:
        """Resume a failed run in the background. False if it cannot resume."""
        self._active_prune()
        if run_id in self.active:
            return False
        state = RunState.load(self.runs_root / run_id)
        if state.status != "failed":
            return False
        pipe = self.make_pipeline()

        def work():
            try:
                pipe.resume(run_id)
            finally:
                self.active.pop(run_id, None)
                try:
                    self._notify_finished(RunState.load(self.runs_root / run_id))
                except Exception:
                    pass
                self._pump_queue()

        self.active[run_id] = self._launch(work)
        return True

    def cancel_run(self, run_id: str) -> bool:
        """Ask a running run to stop at the next stage boundary."""
        self._active_prune()
        if run_id not in self.active:
            return False
        run_dir = self.runs_root / run_id
        if not (run_dir / "state.json").exists():
            return False
        try:
            (run_dir / "CANCEL").touch()
        except OSError:
            return False
        return True

    def delete_run(self, run_id: str) -> bool:
        """Delete a finished/failed run's directory. False if still active."""
        self._active_prune()
        if run_id in self.active:
            return False
        run_dir = self.runs_root / run_id
        if not (run_dir / "state.json").exists():
            return False
        shutil.rmtree(run_dir)
        return True

    def update_config(self, patch: dict) -> dict:
        """Merge models/roles/endpoint.base_url into the config file.

        The pipeline section (test execution, security flags) is deliberately
        NOT writable through the API: those stay manual, reviewed edits.
        """
        from .config import DEFAULT_CONFIG_PATH

        cfg_path = Path(self.config.path or DEFAULT_CONFIG_PATH)
        raw = {}
        if cfg_path.exists():
            raw = json.loads(cfg_path.read_text(encoding="utf-8"))
        from .remote import PREFIX as _REMOTE

        # M126: sending prompts to a third party is a manual, reviewed edit
        # of the config file, never something the UI API can switch on.
        for _v in list((patch.get("models") or {}).values()) + [
            (rp or {}).get("model", "") for rp in (patch.get("roles") or {}).values()
            if isinstance(rp, dict)
        ]:
            if str(_v).startswith(_REMOTE):
                raise ValueError("remote: models can only be set by editing the config file by hand")
        if isinstance(patch.get("models"), dict):
            raw.setdefault("models", {}).update(
                {str(k): str(v) for k, v in patch["models"].items()}
            )
        if isinstance(patch.get("roles"), dict):
            roles = raw.setdefault("roles", {})
            for role_key, role_patch in patch["roles"].items():
                if isinstance(role_patch, dict) and "model" in role_patch:
                    roles.setdefault(role_key, {})["model"] = str(role_patch["model"])
        endpoint = patch.get("endpoint")
        if isinstance(endpoint, dict) and endpoint.get("base_url"):
            raw.setdefault("endpoint", {})["base_url"] = str(endpoint["base_url"])
        notifications = patch.get("notifications")
        if isinstance(notifications, dict):
            from .notify import VALID_EVENTS, valid_webhook_url

            target = raw.setdefault("notifications", {})
            url = notifications.get("webhook_url")
            if url is not None:
                url = str(url).strip()
                if url and not valid_webhook_url(url):
                    raise ValueError("webhook_url must be a plain http(s) URL")
                target["webhook_url"] = url
            events = notifications.get("webhook_events")
            if events is not None:
                if not isinstance(events, list) or not all(
                    e in VALID_EVENTS for e in events
                ):
                    raise ValueError(
                        "webhook_events must be a list of: " + ", ".join(VALID_EVENTS)
                    )
                target["webhook_events"] = list(events)
        cfg_path.parent.mkdir(parents=True, exist_ok=True)
        _atomic_write(cfg_path, json.dumps(raw, ensure_ascii=False, indent=2) + "\n")
        # apply to the live config
        for key, value in raw.items():
            if isinstance(value, dict) and isinstance(self.config.raw.get(key), dict):
                self.config.raw[key].update(value)
            else:
                self.config.raw[key] = value
        self.config.path = cfg_path
        return raw
