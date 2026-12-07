"""M60: the real end-to-end smoke check (python3 -m wukala smoke).

One tiny idea through the whole agency against the real model server, with
per-stage timings and an honest PASS/FAIL. The wiring is tested with
MockLLM; the unreachable-endpoint path is tested against a dead port.
"""
import json

from wk_core.config import load_config
from wk_core.llm import MockLLM
from wk_runs.smoke import FAST_FLAGS, run_smoke


def make_config(tmp_path, data=None):
    cfg_file = tmp_path / "c.json"
    cfg_file.write_text(json.dumps(data or {}))
    return load_config(cfg_file)


def test_smoke_passes_and_prints_stage_timings(tmp_path):
    lines = []
    config = make_config(tmp_path)
    rc = run_smoke(
        config, llm=MockLLM(), runs_root=tmp_path / "runs", out=lines.append
    )
    assert rc == 0
    text = "\n".join(lines)
    assert "النتيجة: PASS" in text
    # one row per stage, each with a seconds reading
    for title in ("البحث", "التصميم", "البرمجة", "المراجعة", "تقرير العميل"):
        assert title in text
    assert "الوقت الإجمالي:" in text
    assert "مجلد التشغيلة:" in text
    # honest about the security posture
    assert "الكود المتولّد مش بيتشغّل" in text


def test_smoke_reports_unreachable_server_with_the_fix(tmp_path):
    lines = []
    config = make_config(
        tmp_path, {"endpoint": {"base_url": "http://127.0.0.1:9/v1"}}
    )
    rc = run_smoke(config, llm=None, runs_root=tmp_path / "runs", out=lines.append)
    assert rc == 2
    text = "\n".join(lines)
    assert "مش قادر أوصل للخادم" in text
    assert "python3 -m wukala setup" in text  # the fix, not just the failure


def test_fast_mode_flips_the_quality_flags(tmp_path):
    lines = []
    config = make_config(tmp_path)
    rc = run_smoke(
        config, llm=MockLLM(), fast=True, runs_root=tmp_path / "runs",
        out=lines.append,
    )
    assert rc == 0
    for flag, value in FAST_FLAGS.items():
        assert config.raw["pipeline"][flag] == value
    assert "--fast" in "\n".join(lines)


def test_smoke_survives_a_server_that_answers_non_json(tmp_path):
    """M160: only LLMError was caught, so a wrong port answering with HTML
    (JSONDecodeError) killed the smoke check with a traceback instead of
    printing the fix."""
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            body = b"<html>not the model server</html>"
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        lines = []
        config = make_config(
            tmp_path,
            {"endpoint": {"base_url": f"http://127.0.0.1:{server.server_port}/v1"}},
        )
        rc = run_smoke(config, llm=None, runs_root=tmp_path / "runs", out=lines.append)
    finally:
        server.shutdown()
        server.server_close()
    assert rc == 2
    assert "مش قادر أوصل للخادم" in "\n".join(lines)
