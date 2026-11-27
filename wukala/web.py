"""Web UI + JSON API: watch the company work.

Stdlib server (http.server) that serves a pre-built React single-page app
from wukala/static/ (committed to the repo - no build step needed to run
the tool) and a small JSON API the app talks to.

  python3 -m wukala serve            # http://localhost:8000
  python3 -m wukala serve --port 9000 --provider mock

API:
  GET  /api/runs                      list runs, newest first (archived hidden; ?archived=only to see them)
  GET  /api/stats                     aggregate stats across all runs
  GET  /api/digest?days=N              markdown digest of the last N days
  GET  /api/search?q=...               search run artifact contents
  GET  /api/schedules                 scheduled idea runs
  POST /api/schedules {"idea", "client_id"?, "in_minutes"?, "every_minutes"?}
  POST /api/schedules/<id>/delete     remove a schedule
  POST /api/runs/<id>/archive          toggle archived (hidden from default list)
  POST /api/runs   {"idea": "..."}    start a run -> 201 {"id": ...}
  GET  /api/runs/<id>                 run state: stages, deliverable, report
  GET  /api/runs/<id>/file?p=<path>   one artifact or deliverable file
  GET  /api/runs/<id>/export           whole run folder as a zip
"""

from __future__ import annotations

import difflib
import io
import json
import shutil
import threading
import time
import urllib.parse
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .config import Config
from .llm import MockLLM, OpenAICompatibleClient
from .pipeline import STAGES, STAGE_TITLES_AR, Pipeline
from .roles import ROLE_BY_KEY
from .state import RunState, list_runs

STATIC_DIR = Path(__file__).resolve().parent / "static"

_CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
    ".webmanifest": "application/manifest+json",
}

_STATUS_ORDER = {"running": 0, "done": 1, "failed": 2, "pending": 3}


class CompanyServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, addr, config: Config, provider: str, runs_root: Path):
        super().__init__(addr, Handler)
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
            else OpenAICompatibleClient(
                self.config.base_url,
                api_key=self.config.api_key,
                timeout=self.config.request_timeout,
            )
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
        self.clients_path.write_text(
            json.dumps(clients, ensure_ascii=False, indent=2), encoding="utf-8"
        )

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
        self.ideas_path.write_text(
            json.dumps(ideas, ensure_ascii=False, indent=2), encoding="utf-8"
        )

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

    def start_idea(self, idea_id: str):
        """Start a run from an inbox idea. Returns run_id or ""."""
        with self.ideas_lock:
            ideas = self.list_ideas()
            item = next((i for i in ideas if i["id"] == idea_id), None)
            if item is None or item["status"] != "inbox":
                return ""
        client_name, brief = self.client_brief(item.get("client_id", ""))
        run_id = self.start_run(item["text"], client_name=client_name, client=brief)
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
        self, idea: str, client_name: str = "", client: str = "", on_done=None
    ) -> str:
        pipe = self.make_pipeline()
        holder: dict = {}

        def work():
            try:
                holder["state"] = pipe.start(idea, client_name=client_name, client=client)
            finally:
                st = holder.get("state")
                if st is not None:
                    self.active.pop(st.run_id, None)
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

    def _active_prune(self) -> None:
        """Drop finished threads from the active map (registration races)."""
        for key in [k for k, t in self.active.items() if not t.is_alive()]:
            self.active.pop(key, None)

    def start_run(self, idea: str, client_name: str = "", client: str = "") -> str:
        run_id = self._launch_run(
            idea, client_name=client_name, client=client, on_done=lambda st: self._pump_queue()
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
            self.pins_path.write_text(
                json.dumps(pins, ensure_ascii=False), encoding="utf-8"
            )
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
            self.archives_path.write_text(
                json.dumps(archives, ensure_ascii=False), encoding="utf-8"
            )
            return archived

    # -- scheduled runs ------------------------------------------------------

    def list_schedules(self) -> list:
        with self.schedules_lock:
            try:
                return json.loads(self.schedules_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return []

    def _write_schedules(self, items: list) -> None:
        self.schedules_path.write_text(
            json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8"
        )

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
                due.append({"idea": item["idea"], "client_id": item.get("client_id", "")})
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
        self.queue_path.write_text(
            json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    def enqueue(self, data: dict) -> dict:
        import uuid

        idea = str(data.get("idea", "")).strip()[:2000]
        if not idea:
            return {}
        with self.queue_lock:
            items = self.list_queue()
            item = {
                "id": uuid.uuid4().hex[:8],
                "idea": idea,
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
                item["idea"], client_name=client_name, client=brief, on_done=done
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
        cfg_path.parent.mkdir(parents=True, exist_ok=True)
        cfg_path.write_text(
            json.dumps(raw, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        # apply to the live config
        for key, value in raw.items():
            if isinstance(value, dict) and isinstance(self.config.raw.get(key), dict):
                self.config.raw[key].update(value)
            else:
                self.config.raw[key] = value
        self.config.path = cfg_path
        return raw


def _run_totals(state: RunState) -> dict:
    tokens = sum(
        rec.tokens_prompt + rec.tokens_completion
        for rec in state.stages.values()
    )
    finished = [rec.finished_at for rec in state.stages.values() if rec.finished_at]
    duration = (max(finished) - state.created_at) if finished else None
    return {"tokens": tokens, "duration": duration}


def _aggregate_stats(runs_root) -> dict:
    total = completed = failed = running = tokens = 0
    durations = []
    for run_id in list_runs(runs_root):
        run_dir = runs_root / run_id
        if not (run_dir / "state.json").exists():
            continue
        state = RunState.load(run_dir)
        total += 1
        if state.status == "done":
            completed += 1
        elif state.status == "failed":
            failed += 1
        elif state.status == "running":
            running += 1
        totals = _run_totals(state)
        tokens += totals["tokens"]
        if state.status == "done" and totals["duration"] is not None:
            durations.append(totals["duration"])
    decided = completed + failed
    return {
        "total_runs": total,
        "completed": completed,
        "failed": failed,
        "running": running,
        "success_rate": round(100 * completed / decided) if decided else None,
        "total_tokens": tokens,
        "avg_duration": round(sum(durations) / len(durations), 1) if durations else None,
    }


def _run_note(run_dir: Path) -> str:
    try:
        return (run_dir / "note.txt").read_text(encoding="utf-8").strip()[:2000]
    except OSError:
        return ""


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _run_summary(state: RunState) -> dict:
    done = sum(1 for key, _ in STAGES if (rec := state.stages.get(key)) and rec.status == "done")
    summary = {
        "id": state.run_id,
        "idea": state.idea,
        "status": state.status,
        "created_at": state.created_at,
        "stages_done": done,
        "stages_total": len(STAGES),
        "client_name": state.client_name,
        "note": _run_note(state.dir),
    }
    summary.update(_run_totals(state))
    return summary


def _run_detail(state: RunState) -> dict:
    stages = []
    for stage_key, role_key in STAGES:
        rec = state.stages.get(stage_key)
        role = ROLE_BY_KEY.get(role_key)
        stages.append(
            {
                "key": stage_key,
                "title_ar": STAGE_TITLES_AR[stage_key],
                "role_key": role_key,
                "role_title_ar": role.title_ar if role else role_key,
                "status": rec.status if rec else "pending",
                "summary": rec.summary if rec else "",
                "attempts": rec.attempts if rec else 0,
                "artifact": rec.artifact if rec else None,
                "model": rec.model if rec else "",
                "started_at": rec.started_at if rec else None,
                "finished_at": rec.finished_at if rec else None,
                "tokens_prompt": rec.tokens_prompt if rec else 0,
                "tokens_completion": rec.tokens_completion if rec else 0,
                "duration": (
                    round(rec.finished_at - rec.started_at, 1)
                    if rec and rec.started_at and rec.finished_at
                    else None
                ),
            }
        )
    files = []
    deliv = state.dir / "deliverable"
    if deliv.exists():
        for path in sorted(deliv.rglob("*")):
            if (
                path.is_file()
                and "__pycache__" not in path.parts
                and ".pytest_cache" not in path.parts
            ):
                files.append(path.relative_to(deliv).as_posix())
    detail = _run_summary(state)
    detail.update(
        {
            "stages": stages,
            "deliverable": files,
            "report": (state.dir / "09-client-report-ar.md").exists(),
        }
    )
    return detail


class Handler(BaseHTTPRequestHandler):
    server: CompanyServer

    def log_message(self, *args):
        pass

    # -- helpers ----------------------------------------------------------

    def _send(self, body: bytes, content_type: str, code: int = 200):
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _json(self, data, code: int = 200):
        self._send(
            json.dumps(data, ensure_ascii=False).encode("utf-8"),
            "application/json; charset=utf-8",
            code,
        )

    def _not_found(self):
        self._json({"error": "not found"}, code=404)

    def _load_state(self, run_id: str):
        if not run_id or "/" in run_id or ".." in run_id:
            return None
        run_dir = self.server.runs_root / run_id
        if not (run_dir / "state.json").exists():
            return None
        return RunState.load(run_dir)

    def _doctor(self):
        """Local pre-flight checks: endpoint, models, storage, workload."""
        srv = self.server
        health = {"provider": srv.provider, "endpoint": None, "reachable": True, "models": []}
        if srv.provider != "mock":
            client = OpenAICompatibleClient(
                srv.config.base_url, api_key=srv.config.api_key, timeout=5
            )
            try:
                models = client.list_models()
                health = {
                    "provider": "openai",
                    "endpoint": srv.config.base_url,
                    "reachable": True,
                    "models": models,
                }
            except Exception:
                health = {
                    "provider": "openai",
                    "endpoint": srv.config.base_url,
                    "reachable": False,
                    "models": [],
                }
        srv.runs_root.mkdir(parents=True, exist_ok=True)
        writable = False
        probe = srv.runs_root / ".doctor-probe"
        try:
            probe.write_text("ok", encoding="utf-8")
            probe.unlink()
            writable = True
        except OSError:
            pass
        try:
            free_mb = int(shutil.disk_usage(srv.runs_root).free / (1024 * 1024))
        except OSError:
            free_mb = -1
        queued = sum(1 for i in srv.list_queue() if i.get("status") == "queued")
        active_schedules = sum(1 for s in srv.list_schedules() if s.get("enabled"))
        return self._json(
            {
                "provider": health["provider"],
                "endpoint": health["endpoint"],
                "reachable": health["reachable"],
                "models_count": len(health["models"]),
                "runs_dir": str(srv.runs_root),
                "runs_dir_writable": writable,
                "disk_free_mb": free_mb,
                "queued": queued,
                "schedules_active": active_schedules,
            }
        )

    def _onboarding(self):
        """First-run checklist with live status. Purely informational."""
        srv = self.server
        from .config import DEFAULT_CONFIG_PATH

        cfg_path = Path(srv.config.path or DEFAULT_CONFIG_PATH)
        config_file = cfg_path.exists()

        demo = srv.provider == "mock"
        reachable = True
        served_models = []
        if not demo:
            client = OpenAICompatibleClient(
                srv.config.base_url, api_key=srv.config.api_key, timeout=5
            )
            try:
                served_models = client.list_models()
            except Exception:
                reachable = False

        default_model = str(srv.config.raw.get("models", {}).get("default", ""))
        if demo:
            endpoint_hint = "وضع تجريبي (mock) — وصّل Ollama من الإعدادات لما تجهز"
        elif reachable:
            endpoint_hint = "متصل بسيرفر الموديلات"
        else:
            endpoint_hint = "سيرفر الموديلات مش متوصل — شغّل Ollama، أو صحّح base_url من الإعدادات"

        if demo:
            model_ready = True
            model_hint = "الوضع التجريبي مش محتاج موديلات"
        elif not reachable:
            model_ready = False
            model_hint = "وصّل الاتصال الأول، وبعدها نزّل الموديل"
        elif default_model in served_models:
            model_ready = True
            model_hint = f"الموديل {default_model} جاهز"
        else:
            model_ready = False
            model_hint = f"نزّل الموديل: ollama pull {default_model or '<model>'}"

        first_run = False
        first_done = False
        for run_id in list_runs(srv.runs_root):
            state = self._load_state(run_id)
            if not state:
                continue
            first_run = True
            if state.status == "done":
                first_done = True

        steps = [
            {
                "key": "config",
                "label": "ملف الإعدادات",
                "done": config_file,
                "hint": "شغّل wukala init من الترمينال — بيكشف Ollama ويكتب الكونفيج بإعدادات آمنة",
            },
            {"key": "endpoint", "label": "الاتصال بالموديل", "done": reachable, "hint": endpoint_hint},
            {"key": "model", "label": "موديل متنزّل", "done": model_ready, "hint": model_hint},
            {
                "key": "first_run",
                "label": "أول تشغيلة",
                "done": first_run,
                "hint": "اكتب فكرة في اللوحة فوق وسيب الشركة تشتغل",
            },
            {
                "key": "first_done",
                "label": "أول تسليم ناجح",
                "done": first_done,
                "hint": "استنى السبرينت يكمّل — التقرير بيطلع في صفحة التشغيلة",
            },
            {
                "key": "first_client",
                "label": "أول عميل",
                "done": len(srv.list_clients()) > 0,
                "hint": "ضيف عميل من الإعدادات عشان التقارير تتوجه باسمه",
            },
        ]
        done_count = sum(1 for s in steps if s["done"])
        return self._json(
            {
                "steps": steps,
                "done_count": done_count,
                "total": len(steps),
                "all_done": done_count == len(steps),
                "demo": demo,
            }
        )

    # -- static -----------------------------------------------------------

    def _static(self, name: str):
        """Serve one file from wukala/static/. No slashes, no traversal."""
        if not name or "/" in name or "\\" in name or name.startswith("."):
            return self._not_found()
        target = STATIC_DIR / name
        if not target.is_file():
            return self._not_found()
        content_type = _CONTENT_TYPES.get(target.suffix.lower(), "application/octet-stream")
        self._send(target.read_bytes(), content_type)

    def _index(self):
        index = STATIC_DIR / "index.html"
        if not index.is_file():
            return self._send(
                b"wukala frontend missing: wukala/static/index.html not found",
                "text/plain; charset=utf-8",
                500,
            )
        self._send(index.read_bytes(), "text/html; charset=utf-8")

    # -- routes -----------------------------------------------------------

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        parts = [p for p in path.split("/") if p]
        if path == "/":
            return self._index()
        if len(parts) == 2 and parts[0] == "static":
            return self._static(parts[1])
        if parts[:1] == ["api"]:
            return self._api_get(parts, parsed)
        self._not_found()

    def _api_get(self, parts, parsed):
        if parts == ["api", "runs"]:
            query = urllib.parse.parse_qs(parsed.query)
            q = (query.get("q") or [""])[0].strip().lower()
            status_filter = (query.get("status") or [""])[0].strip().lower()
            archived_mode = (query.get("archived") or [""])[0].strip().lower()
            archived_ids = set(self.server.list_archives())
            runs = []
            for run_id in list_runs(self.server.runs_root):
                state = self._load_state(run_id)
                if not state:
                    continue
                is_archived = run_id in archived_ids
                if archived_mode in ("", "0", "no") and is_archived:
                    continue
                if archived_mode in ("1", "yes", "only") and not is_archived:
                    continue
                if status_filter and state.status != status_filter:
                    continue
                if q and q not in state.idea.lower() and q not in _run_note(state.dir).lower():
                    continue
                runs.append(_run_summary(state))
            pins = set(self.server.list_pins())
            for summary in runs:
                summary["pinned"] = summary["id"] in pins
                summary["archived"] = summary["id"] in archived_ids
            runs.sort(key=lambda r: (not r["pinned"]))
            return self._json({"runs": runs})
        if len(parts) == 3 and parts[:2] == ["api", "runs"]:
            state = self._load_state(parts[2])
            if not state:
                return self._not_found()
            return self._json(_run_detail(state))
        if parts == ["api", "health"]:
            return self._health()
        if parts == ["api", "stats"]:
            return self._json(_aggregate_stats(self.server.runs_root))
        if parts == ["api", "search"]:
            from .search import search_artifacts

            query = urllib.parse.parse_qs(parsed.query)
            q = (query.get("q") or [""])[0]
            try:
                limit = int((query.get("limit") or ["50"])[0])
                matches = search_artifacts(self.server.runs_root, q, limit=limit)
            except ValueError as exc:
                return self._json({"error": str(exc)}, code=400)
            return self._json({"query": q, "matches": matches})
        if parts == ["api", "digest"]:
            from .digest import build_digest

            query = urllib.parse.parse_qs(parsed.query)
            try:
                days = int((query.get("days") or ["7"])[0])
                md = build_digest(
                    self.server.runs_root,
                    days=days,
                    client=(query.get("client") or [""])[0],
                )
            except ValueError:
                return self._json({"error": "days must be an integer >= 1"}, code=400)
            return self._json({"markdown": md, "days": days})
        if parts == ["api", "doctor"]:
            return self._doctor()
        if parts == ["api", "onboarding"]:
            return self._onboarding()
        if parts == ["api", "queue"]:
            return self._json({"queue": self.server.list_queue()})
        if parts == ["api", "schedules"]:
            return self._json({"schedules": self.server.list_schedules()})
        if parts == ["api", "ideas"]:
            return self._json({"ideas": self.server.list_ideas()})
        if parts == ["api", "clients"]:
            return self._json({"clients": self.server.list_clients()})
        if parts == ["api", "config"]:
            return self._config_view()
        if len(parts) == 4 and parts[:2] == ["api", "runs"] and parts[3] == "live":
            state = self._load_state(parts[2])
            if not state:
                return self._not_found()
            live_file = state.dir / "10-live.json"
            if not live_file.exists():
                return self._json({"stage": None})
            try:
                data = json.loads(live_file.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return self._json({"stage": None})
            return self._json(data)
        if len(parts) == 4 and parts[:2] == ["api", "runs"] and parts[3] == "diff":
            state = self._load_state(parts[2])
            if not state:
                return self._not_found()
            build_rec = state.stages.get("build")
            attempts = build_rec.attempts if build_rec else 0
            query = urllib.parse.parse_qs(parsed.query)
            try:
                attempt = int((query.get("attempt") or [""])[0])
            except ValueError:
                attempt = 0
            if attempt < 2 or attempt > attempts:
                return self._json({"error": "invalid attempt"}, code=400)
            old_dir = state.dir / "snapshots" / f"attempt-{attempt - 1}"
            new_dir = (
                state.dir / "deliverable"
                if attempt == attempts
                else state.dir / "snapshots" / f"attempt-{attempt}"
            )
            if not old_dir.is_dir() or not new_dir.is_dir():
                return self._not_found()
            files = []
            paths = sorted(
                {str(f.relative_to(old_dir)) for f in old_dir.rglob("*") if f.is_file()}
                | {str(f.relative_to(new_dir)) for f in new_dir.rglob("*") if f.is_file()}
            )
            for rel in paths:
                old_text = _read_text(old_dir / rel)
                new_text = _read_text(new_dir / rel)
                if old_text == new_text:
                    continue
                diff = list(
                    difflib.unified_diff(
                        old_text.splitlines(),
                        new_text.splitlines(),
                        fromfile=f"a/{rel}",
                        tofile=f"b/{rel}",
                        lineterm="",
                        n=2,
                    )
                )
                joined = "\n".join(diff)
                if len(joined) > 40000:
                    joined = joined[:40000] + "\n... (مقصوص للعرض)"
                files.append({"path": rel, "diff": joined})
            return self._json(
                {"attempt": attempt, "previous": attempt - 1, "files": files}
            )
        if len(parts) == 4 and parts[:2] == ["api", "runs"] and parts[3] == "download":
            return self._download(parts[2])
        if len(parts) == 4 and parts[:2] == ["api", "runs"] and parts[3] == "export":
            return self._export(parts[2])
        if len(parts) == 4 and parts[:2] == ["api", "runs"] and parts[3] == "log":
            state = self._load_state(parts[2])
            if not state:
                return self._not_found()
            log_path = state.dir / "00-activity.log"
            text = log_path.read_text(encoding="utf-8") if log_path.exists() else ""
            return self._json({"log": text})
        if len(parts) == 4 and parts[:2] == ["api", "runs"] and parts[3] == "file":
            state = self._load_state(parts[2])
            query = urllib.parse.parse_qs(parsed.query)
            rel_path = query.get("p", [""])[0]
            if not state or not rel_path:
                return self._not_found()
            target = (state.dir / rel_path).resolve()
            if not str(target).startswith(str(state.dir.resolve())) or not target.is_file():
                return self._not_found()
            try:
                content = target.read_text(encoding="utf-8")
            except (UnicodeDecodeError, ValueError):
                content = "(ملف ثنائي مش بيتعرض هنا)"
            return self._json({"path": rel_path, "content": content})
        self._not_found()

    def _health(self):
        if self.server.provider == "mock":
            return self._json(
                {"provider": "mock", "endpoint": None, "reachable": True, "models": []}
            )
        client = OpenAICompatibleClient(
            self.server.config.base_url,
            api_key=self.server.config.api_key,
            timeout=5,
        )
        try:
            models = client.list_models()
        except Exception:
            return self._json(
                {
                    "provider": "openai",
                    "endpoint": self.server.config.base_url,
                    "reachable": False,
                    "models": [],
                }
            )
        return self._json(
            {
                "provider": "openai",
                "endpoint": self.server.config.base_url,
                "reachable": True,
                "models": models,
            }
        )

    def _config_view(self):
        raw = self.server.config.raw
        pipe = raw.get("pipeline", {})
        return self._json(
            {
                "models": raw.get("models", {}),
                "roles": {
                    key: {"model": (cfg or {}).get("model", "default")}
                    for key, cfg in raw.get("roles", {}).items()
                },
                "endpoint": {"base_url": self.server.config.base_url},
                "pipeline_readonly": {
                    "run_tests": bool(pipe.get("run_tests", False)),
                    "test_runner": pipe.get("test_runner", "none"),
                    "dev_count": int(pipe.get("dev_count", 1)),
                },
                "path": str(self.server.config.path or ""),
            }
        )

    def _export(self, run_id: str):
        """Zip the whole run folder: artifacts, deliverable, state, notes."""
        state = self._load_state(run_id)
        if not state:
            return self._not_found()
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            for path in sorted(state.dir.rglob("*")):
                if (
                    path.is_file()
                    and "__pycache__" not in path.parts
                    and ".pytest_cache" not in path.parts
                ):
                    zf.write(path, f"{run_id}/{path.relative_to(state.dir).as_posix()}")
        body = buf.getvalue()
        self.send_response(200)
        self.send_header("Content-Type", "application/zip")
        self.send_header(
            "Content-Disposition",
            f'attachment; filename="wukala-{run_id}-export.zip"',
        )
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _download(self, run_id: str):
        state = self._load_state(run_id)
        if not state:
            return self._not_found()
        deliv = state.dir / "deliverable"
        if not deliv.exists():
            return self._not_found()
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            for path in sorted(deliv.rglob("*")):
                if path.is_file() and "__pycache__" not in path.parts and ".pytest_cache" not in path.parts:
                    zf.write(path, f"deliverable/{path.relative_to(deliv).as_posix()}")
        body = buf.getvalue()
        self.send_response(200)
        self.send_header("Content-Type", "application/zip")
        self.send_header(
            "Content-Disposition",
            f'attachment; filename="wukala-{run_id}-deliverable.zip"',
        )
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_json_body(self):
        length = int(self.headers.get("Content-Length", 0))
        raw = self.rfile.read(length).decode("utf-8")
        try:
            return json.loads(raw) if raw.strip() else {}
        except json.JSONDecodeError:
            return None

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        parts = [p for p in parsed.path.split("/") if p]
        if parts == ["api", "config"]:
            data = self._read_json_body()
            if data is None:
                return self._json({"error": "invalid JSON"}, code=400)
            self.server.update_config(data)
            return self._json({"ok": True})
        if len(parts) == 4 and parts[:2] == ["api", "runs"] and parts[3] == "resume":
            state = self._load_state(parts[2])
            if not state:
                return self._not_found()
            if not self.server.resume_run(parts[2]):
                return self._json(
                    {"error": "only a failed, inactive run can be resumed"}, code=409
                )
            return self._json({"ok": True, "id": parts[2]})
        if len(parts) == 4 and parts[:2] == ["api", "runs"] and parts[3] == "note":
            state = self._load_state(parts[2])
            if not state:
                return self._not_found()
            data = self._read_json_body()
            if data is None:
                return self._json({"error": "invalid JSON"}, code=400)
            note = str(data.get("note", "")).strip()[:2000]
            try:
                if note:
                    (state.dir / "note.txt").write_text(note, encoding="utf-8")
                else:
                    (state.dir / "note.txt").unlink(missing_ok=True)
            except OSError:
                return self._json({"error": "could not save the note"}, code=500)
            return self._json({"ok": True, "note": note})
        if len(parts) == 4 and parts[:2] == ["api", "runs"] and parts[3] == "cancel":
            state = self._load_state(parts[2])
            if not state:
                return self._not_found()
            if not self.server.cancel_run(parts[2]):
                return self._json({"error": "run is not active"}, code=409)
            return self._json({"ok": True})
        if len(parts) == 4 and parts[:2] == ["api", "runs"] and parts[3] == "pin":
            state = self._load_state(parts[2])
            if not state:
                return self._not_found()
            return self._json({"pinned": self.server.toggle_pin(parts[2])})
        if len(parts) == 4 and parts[:2] == ["api", "runs"] and parts[3] == "archive":
            state = self._load_state(parts[2])
            if not state:
                return self._not_found()
            return self._json({"archived": self.server.toggle_archive(parts[2])})
        if len(parts) == 4 and parts[:2] == ["api", "runs"] and parts[3] == "delete":
            if not self.server.delete_run(parts[2]):
                return self._json({"error": "cannot delete this run"}, code=409)
            return self._json({"ok": True})
        if parts == ["api", "clients"]:
            data = self._read_json_body()
            if data is None:
                return self._json({"error": "invalid JSON"}, code=400)
            if not str(data.get("name", "")).strip():
                return self._json({"error": "name is required"}, code=400)
            client = self.server.save_client(data)
            return self._json(client, code=201)
        if parts == ["api", "queue"]:
            data = self._read_json_body()
            if data is None:
                return self._json({"error": "invalid JSON"}, code=400)
            item = self.server.enqueue(data)
            if not item:
                return self._json({"error": "idea is required"}, code=400)
            return self._json(item, code=201)
        if parts == ["api", "schedules"]:
            data = self._read_json_body()
            if data is None:
                return self._json({"error": "invalid JSON"}, code=400)
            item = self.server.save_schedule(data)
            if not item:
                return self._json(
                    {"error": "idea is required and every_minutes must be 1-10080"},
                    code=400,
                )
            return self._json(item, code=201)
        if len(parts) == 4 and parts[:2] == ["api", "schedules"] and parts[3] == "delete":
            if not self.server.delete_schedule(parts[2]):
                return self._json({"error": "not found"}, code=404)
            return self._json({"ok": True})
        if len(parts) == 4 and parts[:2] == ["api", "queue"] and parts[3] == "delete":
            if not self.server.dequeue(parts[2]):
                return self._json({"error": "not queued anymore"}, code=409)
            return self._json({"ok": True})
        if parts == ["api", "ideas"]:
            data = self._read_json_body()
            if data is None:
                return self._json({"error": "invalid JSON"}, code=400)
            item = self.server.add_idea(data)
            if not item:
                return self._json({"error": "text is required"}, code=400)
            return self._json(item, code=201)
        if len(parts) == 4 and parts[:2] == ["api", "ideas"] and parts[3] == "delete":
            if not self.server.delete_idea(parts[2]):
                return self._json({"error": "not found"}, code=404)
            return self._json({"ok": True})
        if len(parts) == 4 and parts[:2] == ["api", "ideas"] and parts[3] == "start":
            run_id = self.server.start_idea(parts[2])
            if not run_id:
                return self._json({"error": "idea not found or already started"}, code=409)
            return self._json({"ok": True, "id": run_id})
        if len(parts) == 4 and parts[:2] == ["api", "clients"] and parts[3] == "delete":
            if not self.server.delete_client(parts[2]):
                return self._json({"error": "not found"}, code=404)
            return self._json({"ok": True})
        if parsed.path != "/api/runs":
            return self._not_found()
        data = self._read_json_body()
        if data is None:
            return self._json({"error": "invalid JSON"}, code=400)
        idea = str(data.get("idea", "")).strip()
        if not idea:
            return self._json({"error": "idea is required"}, code=400)
        client_name, client_brief = "", ""
        client_id = str(data.get("client_id", "")).strip()
        if client_id:
            client_name, client_brief = self.server.client_brief(client_id)
        run_id = self.server.start_run(idea, client_name=client_name, client=client_brief)
        if not run_id:
            return self._json({"error": "could not start the run"}, code=500)
        self._json({"id": run_id}, code=201)


def serve(config: Config, provider: str, host: str, port: int, runs_root: Path) -> None:
    server = CompanyServer((host, port), config, provider, runs_root)
    server.start_scheduler()
    print(f"wukala UI on http://{host}:{port} (provider: {provider})")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
