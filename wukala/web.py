"""Minimal web UI: watch the company work.

Stdlib-only (http.server), Arabic RTL, auto-refresh while a run is active.

  python3 -m wukala serve            # http://localhost:8000
  python3 -m wukala serve --port 9000 --provider mock

Pages:
  /                     run list + start a new run
  /run/<id>             live stage board, artifacts, deliverable files
  /run/<id>/file?p=...  view one artifact or deliverable file
"""

from __future__ import annotations

import html
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .config import Config
from .llm import MockLLM, OpenAICompatibleClient
from .pipeline import STAGES, STAGE_TITLES_AR, Pipeline
from .state import RunState, list_runs

_PAGE = """<!doctype html>
<html lang="ar" dir="rtl">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
{refresh}
<title>{title} - وكالة</title>
<style>
 body {{ font-family: system-ui, sans-serif; background: #0f172a; color: #e2e8f0;
        max-width: 900px; margin: 0 auto; padding: 24px; }}
 a {{ color: #7dd3fc; text-decoration: none; }}
 h1 {{ font-size: 1.5rem; }}
 table {{ width: 100%; border-collapse: collapse; margin: 16px 0; }}
 td, th {{ padding: 8px 12px; border-bottom: 1px solid #1e293b; text-align: right; }}
 .done {{ color: #4ade80; }} .failed {{ color: #f87171; }}
 .running {{ color: #facc15; }} .pending {{ color: #64748b; }}
 .card {{ background: #1e293b; border-radius: 10px; padding: 16px 20px; margin: 16px 0; }}
 pre {{ background: #020617; padding: 16px; border-radius: 8px; overflow-x: auto;
       direction: ltr; text-align: left; }}
 pre.report {{ direction: rtl; text-align: right; white-space: pre-wrap;
              font-family: inherit; line-height: 1.8; }}
 input[type=text] {{ width: 70%; padding: 10px; border-radius: 8px; border: none; }}
 button {{ padding: 10px 20px; border-radius: 8px; border: none; background: #0ea5e9;
          color: white; cursor: pointer; }}
 .idea {{ color: #94a3b8; }}
 .ltr {{ direction: ltr; unicode-bidi: embed; display: inline-block; }}
</style>
</head>
<body>
{body}
</body>
</html>"""

_STATUS_AR = {"done": "خلصت", "failed": "فشلت", "running": "شغالة", "pending": "مستنية"}


def _esc(text: str) -> str:
    return html.escape(text, quote=True)


def _page(title: str, body: str, refresh: bool = False) -> bytes:
    meta = '<meta http-equiv="refresh" content="5">' if refresh else ""
    return _PAGE.format(title=_esc(title), refresh=meta, body=body).encode("utf-8")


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


class Handler(BaseHTTPRequestHandler):
    server: CompanyServer

    def log_message(self, *args):
        pass

    # -- helpers ----------------------------------------------------------

    def _send(self, body: bytes, content_type: str = "text/html; charset=utf-8", code: int = 200):
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _not_found(self):
        self._send(_page("غير موجود", "<h1>404 - الصفحة مش موجودة</h1>"), code=404)

    def _load_state(self, run_id: str):
        if not run_id or "/" in run_id or ".." in run_id:
            return None
        run_dir = self.server.runs_root / run_id
        if not (run_dir / "state.json").exists():
            return None
        return RunState.load(run_dir)

    # -- routes -----------------------------------------------------------

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        parts = [p for p in parsed.path.split("/") if p]
        if parsed.path == "/":
            return self._index()
        if len(parts) == 2 and parts[0] == "run":
            return self._run_page(parts[1])
        if len(parts) == 3 and parts[0] == "run" and parts[2] == "file":
            query = urllib.parse.parse_qs(parsed.query)
            return self._file_view(parts[1], query.get("p", [""])[0])
        self._not_found()

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path != "/run":
            return self._not_found()
        length = int(self.headers.get("Content-Length", 0))
        form = urllib.parse.parse_qs(self.rfile.read(length).decode("utf-8"))
        idea = (form.get("idea", [""])[0] or "").strip()
        if not idea:
            return self._redirect("/")
        run_id = self.server.start_run(idea)
        self._redirect(f"/run/{run_id}" if run_id else "/")

    def _redirect(self, location: str):
        self.send_response(303)
        self.send_header("Location", location)
        self.end_headers()

    # -- pages ------------------------------------------------------------

    def _index(self):
        rows = []
        for run_id in list_runs(self.server.runs_root):
            state = self._load_state(run_id)
            if not state:
                continue
            cls = "done" if state.status == "done" else ("failed" if state.status == "failed" else "running")
            rows.append(
                f"<tr><td><a class='ltr' href='/run/{_esc(run_id)}'>{_esc(run_id)}</a></td>"
                f"<td class='idea'>{_esc(state.idea[:80])}</td>"
                f"<td class='{cls}'>{_STATUS_AR.get(state.status, state.status)}</td></tr>"
            )
        table = (
            "<table><tr><th>التشغيلة</th><th>الفكرة</th><th>الحالة</th></tr>"
            + ("".join(rows) or "<tr><td colspan=3 class='idea'>لسه مفيش تشغيلات</td></tr>")
            + "</table>"
        )
        body = f"""
<h1>وكالة - شركة البرمجة بالوكلاء</h1>
<div class='card'>
<form method='post' action='/run'>
<input type='text' name='idea' placeholder='اكتب فكرة العميل هنا...' required>
<button type='submit'>ابدأ</button>
</form>
</div>
{table}
"""
        self._send(_page("الرئيسية", body))

    def _run_page(self, run_id: str):
        state = self._load_state(run_id)
        if not state:
            return self._not_found()
        rows = []
        for stage, role_key in STAGES:
            rec = state.stages.get(stage)
            status = rec.status if rec else "pending"
            cls = status if status in ("done", "failed", "running") else "pending"
            summary = _esc(rec.summary[:100]) if rec and rec.summary else ""
            link = ""
            if rec and rec.artifact:
                link = f" <a href='/run/{_esc(run_id)}/file?p={urllib.parse.quote(rec.artifact)}'>التفاصيل</a>"
            rows.append(
                f"<tr><td>{_esc(STAGE_TITLES_AR[stage])}</td>"
                f"<td class='{cls}'>{_STATUS_AR.get(status, status)}</td>"
                f"<td>{summary}{link}</td></tr>"
            )
        board = (
            "<table><tr><th>المرحلة</th><th>الحالة</th><th>الملخص</th></tr>"
            + "".join(rows)
            + "</table>"
        )
        files = []
        deliv = state.dir / "deliverable"
        if deliv.exists():
            for path in sorted(deliv.rglob("*")):
                if path.is_file() and "__pycache__" not in path.parts and ".pytest_cache" not in path.parts:
                    rel = path.relative_to(state.dir)
                    files.append(
                        f"<li><a class='ltr' href='/run/{_esc(run_id)}/file?p={urllib.parse.quote(str(rel))}'>{_esc(path.relative_to(deliv).as_posix())}</a></li>"
                    )
        deliverable_html = (
            "<div class='card'><h2>التسليم</h2><ul>" + "".join(files) + "</ul></div>"
            if files
            else ""
        )
        report_html = ""
        report_path = state.dir / "09-client-report-ar.md"
        if report_path.exists():
            report_text = report_path.read_text(encoding="utf-8")
            report_html = (
                "<div class='card'><h2>تقرير العميل</h2>"
                f"<pre class='report'>{_esc(report_text)}</pre></div>"
            )
        cls = "done" if state.status == "done" else ("failed" if state.status == "failed" else "running")
        body = f"""
<h1>تشغيلة <span class='ltr'>{_esc(run_id)}</span> <span class='{cls}'>({_STATUS_AR.get(state.status, state.status)})</span></h1>
<p class='idea'>الفكرة: {_esc(state.idea)}</p>
{board}
{report_html}
{deliverable_html}
<p><a href='/'>&larr; كل التشغيلات</a></p>
"""
        self._send(_page(run_id, body, refresh=(state.status == "running")))

    def _file_view(self, run_id: str, rel_path: str):
        state = self._load_state(run_id)
        if not state or not rel_path:
            return self._not_found()
        target = (state.dir / rel_path).resolve()
        if not str(target).startswith(str(state.dir.resolve())) or not target.is_file():
            return self._not_found()
        try:
            content = target.read_text(encoding="utf-8")
        except (UnicodeDecodeError, ValueError):
            content = "(ملف ثنائي مش بيتعرض هنا)"
        body = f"""
<h1 class='ltr'>{_esc(rel_path)}</h1>
<pre>{_esc(content)}</pre>
<p><a href='/run/{_esc(run_id)}'>&larr; رجوع للتشغيلة</a></p>
"""
        self._send(_page(rel_path, body))


def serve(config: Config, provider: str, host: str, port: int, runs_root: Path) -> None:
    server = CompanyServer((host, port), config, provider, runs_root)
    print(f"wukala UI on http://{host}:{port} (provider: {provider})")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
