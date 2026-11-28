import json
import threading
import urllib.error
import urllib.request

import pytest

from wukala.config import load_config
from wukala.llm import MockLLM, OpenAICompatibleClient
from wukala.pipeline import Pipeline
from wukala.state import RunState
from wukala.web import CompanyServer


def _dev_rejecting_once_responder(dev_outputs):
    reviews = []
    devs = []

    def responder(system, messages):
        user = "\n".join(m["content"] for m in messages if m["role"] == "user")
        # CoVe (M54) + verdict voting (M57): a round is 3 revise calls;
        # reject the whole first round, approve after
        if "Role key: reviewer" in system and "VERIFICATION RESULTS" in user:
            reviews.append(1)
            if len(reviews) <= 3:
                return "Bug found.\n\nVerdict: CHANGES REQUESTED: fix it"
            return "OK.\n\nVerdict: APPROVED"
        if "Role key: dev" in system:
            devs.append(1)
            return dev_outputs[min(len(devs) - 1, len(dev_outputs) - 1)]
        return MockLLM._default_response(system, messages)

    return responder


def _code(version):
    return (
        "Implementation.\n\n```path:main.py\n"
        f"def main():\n    print('version {version}')\n"
        "```\n"
    )


def test_build_snapshot_saved_per_review_round(tmp_path, monkeypatch):
    monkeypatch.delenv("WUKALA_MODEL", raising=False)
    monkeypatch.delenv("WUKALA_BASE_URL", raising=False)
    monkeypatch.chdir(tmp_path)
    # self-refine (M56) would consume the scripted dev outputs; pinned off
    cfg_file = tmp_path / "c.json"
    cfg_file.write_text(json.dumps({"pipeline": {"self_refine": False}}))
    cfg = load_config(cfg_file)
    llm = MockLLM(_dev_rejecting_once_responder([_code(1), _code(2)]))
    state = Pipeline(cfg, llm, runs_root=tmp_path / "runs").start("idea")

    assert state.status == "done"
    assert state.stages["build"].attempts == 2
    snap = state.dir / "snapshots" / "attempt-1" / "main.py"
    assert snap.exists()
    assert "version 1" in snap.read_text()
    assert "version 2" in (state.dir / "deliverable" / "main.py").read_text()


def test_mock_llm_streams_chunks(tmp_path):
    llm = MockLLM()
    seen = []
    out = llm.chat(
        "m",
        [{"role": "system", "content": "Role key: researcher"}, {"role": "user", "content": "x"}],
        on_chunk=seen.append,
    )
    assert seen
    assert seen[-1] == out
    assert all(out.startswith(chunk) for chunk in seen)


class _FakeStreamResponse:
    def __init__(self, lines):
        self._lines = [l.encode() for l in lines]
        self._i = 0

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def readline(self):
        if self._i >= len(self._lines):
            return b""
        line = self._lines[self._i]
        self._i += 1
        return line


def test_openai_client_streams_sse(tmp_path, monkeypatch):
    lines = [
        'data: {"choices": [{"delta": {"content": "مر"}}]}\n',
        "\n",
        'data: {"choices": [{"delta": {"content": "حبا"}}]}\n',
        "data: [DONE]\n",
    ]
    monkeypatch.setattr(
        "wukala.llm.urllib.request.urlopen",
        lambda req, timeout=None: _FakeStreamResponse(lines),
    )
    client = OpenAICompatibleClient("http://localhost:11434/v1")
    seen = []
    out = client.chat("m", [{"role": "user", "content": "hi"}], on_chunk=seen.append)
    assert out == "مرحبا"
    assert seen[-1] == "مرحبا"


@pytest.fixture
def diff_server(tmp_path, monkeypatch):
    monkeypatch.delenv("WUKALA_MODEL", raising=False)
    monkeypatch.delenv("WUKALA_BASE_URL", raising=False)
    monkeypatch.chdir(tmp_path)
    # self-refine (M56) would consume the scripted dev outputs; pinned off
    cfg_file = tmp_path / "c.json"
    cfg_file.write_text(json.dumps({"pipeline": {"self_refine": False}}))
    cfg = load_config(cfg_file)
    llm = MockLLM(_dev_rejecting_once_responder([_code(1), _code(2)]))
    Pipeline(cfg, llm, runs_root=tmp_path / "runs").start("idea")
    srv = CompanyServer(("127.0.0.1", 0), cfg, "mock", tmp_path / "runs")
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{srv.server_port}", tmp_path
    srv.shutdown()


def _get_json(base, path):
    with urllib.request.urlopen(base + path, timeout=10) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8"))


def test_diff_endpoint_returns_file_diffs(diff_server):
    base, tmp_path = diff_server
    run_id = next((tmp_path / "runs").iterdir()).name
    status, data = _get_json(base, f"/api/runs/{run_id}/diff?attempt=2")
    assert status == 200
    assert data["attempt"] == 2 and data["previous"] == 1
    assert any(
        f["path"] == "main.py" and "version 2" in f["diff"] and "version 1" in f["diff"]
        for f in data["files"]
    )


def test_diff_endpoint_rejects_bad_attempt(diff_server):
    base, tmp_path = diff_server
    run_id = next((tmp_path / "runs").iterdir()).name
    for bad in ("1", "9", "x"):
        with pytest.raises(urllib.error.HTTPError) as exc:
            urllib.request.urlopen(base + f"/api/runs/{run_id}/diff?attempt={bad}", timeout=10)
        assert exc.value.code == 400


def test_live_endpoint_serves_partial_output(diff_server):
    base, tmp_path = diff_server
    run_id = next((tmp_path / "runs").iterdir()).name
    run_dir = tmp_path / "runs" / run_id
    # nothing live -> stage null
    _, data = _get_json(base, f"/api/runs/{run_id}/live")
    assert data == {"stage": None}
    # a live file appears while a stage is running
    (run_dir / "10-live.json").write_text(
        json.dumps({"stage": "build", "role_ar": "المطور", "text": "partial..."},
                   ensure_ascii=False),
        encoding="utf-8",
    )
    _, data = _get_json(base, f"/api/runs/{run_id}/live")
    assert data["stage"] == "build"
    assert data["text"] == "partial..."
