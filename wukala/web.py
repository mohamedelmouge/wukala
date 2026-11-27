"""Web UI + JSON API: watch the company work.

Stdlib server (http.server) that serves a pre-built React single-page app
from wukala/static/ (committed to the repo - no build step needed to run
the tool) and a small JSON API the app talks to.

  python3 -m wukala serve            # http://localhost:8000
  python3 -m wukala serve --port 9000 --provider mock

API:
  GET  /api/runs                      list runs, newest first
  POST /api/runs   {"idea": "..."}    start a run -> 201 {"id": ...}
  GET  /api/runs/<id>                 run state: stages, deliverable, report
  GET  /api/runs/<id>/file?p=<path>   one artifact or deliverable file
"""

from __future__ import annotations

import json
import threading
import urllib.parse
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

    def start_run(self, idea: str) -> str:
        pipe = self.make_pipeline()
        holder: dict = {}

        def work():
            holder["state"] = pipe.start(idea)

        thread = threading.Thread(target=work, daemon=True)
        thread.start()
        self.threads.append(thread)
        # the run id is known synchronously only after start(); wait briefly
        thread.join(timeout=0.5)
        state = holder.get("state")
        if state is not None:
            return state.run_id
        # still in the first LLM call: find the newest run dir
        runs = list_runs(self.runs_root)
        return runs[0] if runs else ""


def _run_totals(state: RunState) -> dict:
    tokens = sum(
        rec.tokens_prompt + rec.tokens_completion
        for rec in state.stages.values()
    )
    finished = [rec.finished_at for rec in state.stages.values() if rec.finished_at]
    duration = (max(finished) - state.created_at) if finished else None
    return {"tokens": tokens, "duration": duration}


def _run_summary(state: RunState) -> dict:
    done = sum(1 for key, _ in STAGES if (rec := state.stages.get(key)) and rec.status == "done")
    summary = {
        "id": state.run_id,
        "idea": state.idea,
        "status": state.status,
        "created_at": state.created_at,
        "stages_done": done,
        "stages_total": len(STAGES),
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
            runs = []
            for run_id in list_runs(self.server.runs_root):
                state = self._load_state(run_id)
                if state:
                    runs.append(_run_summary(state))
            return self._json({"runs": runs})
        if len(parts) == 3 and parts[:2] == ["api", "runs"]:
            state = self._load_state(parts[2])
            if not state:
                return self._not_found()
            return self._json(_run_detail(state))
        if parts == ["api", "health"]:
            return self._health()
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

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path != "/api/runs":
            return self._not_found()
        length = int(self.headers.get("Content-Length", 0))
        raw = self.rfile.read(length).decode("utf-8")
        try:
            data = json.loads(raw) if raw.strip() else {}
        except json.JSONDecodeError:
            return self._json({"error": "invalid JSON"}, code=400)
        idea = str(data.get("idea", "")).strip()
        if not idea:
            return self._json({"error": "idea is required"}, code=400)
        run_id = self.server.start_run(idea)
        if not run_id:
            return self._json({"error": "could not start the run"}, code=500)
        self._json({"id": run_id}, code=201)


def serve(config: Config, provider: str, host: str, port: int, runs_root: Path) -> None:
    server = CompanyServer((host, port), config, provider, runs_root)
    print(f"wukala UI on http://{host}:{port} (provider: {provider})")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
