"""Live streaming and review-round diffs (ported from tests/test_live_diff.py).

The dashboard needs two things the original had: a snapshot of the previous
build so two review rounds can be diffed, and the partial model output a
stage is writing right now (10-live.json). Both are tested here, along with
the streaming path itself: MockLLM replays its answer in chunks and the
OpenAI-compatible client parses SSE.
"""
import json

import pytest
from django.contrib.auth import get_user_model

from wk_core.config import load_config
from wk_core.llm import MockLLM, OpenAICompatibleClient
from wk_runs.engine import Pipeline


def _dev_rejecting_once_responder(dev_outputs):
    reviews = []
    devs = []

    def responder(system, messages):
        user = "\n".join(m["content"] for m in messages if m["role"] == "user")
        # CoVe + verdict voting: a round is 3 revise calls;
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


@pytest.fixture
def config(tmp_path, monkeypatch):
    monkeypatch.delenv("WUKALA_MODEL", raising=False)
    monkeypatch.delenv("WUKALA_BASE_URL", raising=False)
    monkeypatch.chdir(tmp_path)
    # self-refine would consume the scripted dev outputs; pinned off
    cfg_file = tmp_path / "c.json"
    cfg_file.write_text(json.dumps({"pipeline": {"self_refine": False}}))
    return load_config(cfg_file)


@pytest.fixture
def user(db):
    return get_user_model().objects.create_user("mona", password="x", is_staff=True)


def test_build_snapshot_saved_per_review_round(tmp_path, config, user):
    llm = MockLLM(_dev_rejecting_once_responder([_code(1), _code(2)]))
    run = Pipeline(config, llm, runs_root=tmp_path / "runs").start("idea", owner=user)

    assert run.status == "done"
    assert run.stage_map["build"].attempts == 2
    snap = run.dir / "snapshots" / "attempt-1" / "main.py"
    assert snap.exists()
    assert "version 1" in snap.read_text()
    assert "version 2" in (run.dir / "deliverable" / "main.py").read_text()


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
        "wk_core.llm.urllib.request.urlopen",
        lambda req, timeout=None: _FakeStreamResponse(lines),
    )
    client = OpenAICompatibleClient("http://localhost:11434/v1")
    seen = []
    out = client.chat("m", [{"role": "user", "content": "hi"}], on_chunk=seen.append)
    assert out == "مرحبا"
    assert seen[-1] == "مرحبا"


@pytest.fixture
def built_run(tmp_path, config, user):
    llm = MockLLM(_dev_rejecting_once_responder([_code(1), _code(2)]))
    run = Pipeline(config, llm, runs_root=tmp_path / "runs").start("idea", owner=user)
    return run


@pytest.fixture
def client_logged(client, user):
    client.force_login(user)
    return client


def test_diff_endpoint_returns_file_diffs(client_logged, built_run):
    resp = client_logged.get(f"/api/runs/{built_run.run_id}/diff?attempt=2")
    assert resp.status_code == 200
    data = resp.json()
    assert data["attempt"] == 2 and data["previous"] == 1
    assert any(
        f["path"] == "main.py" and "version 2" in f["diff"] and "version 1" in f["diff"]
        for f in data["files"]
    )


def test_diff_endpoint_rejects_bad_attempt(client_logged, built_run):
    for bad in ("1", "9", "x"):
        resp = client_logged.get(f"/api/runs/{built_run.run_id}/diff?attempt={bad}")
        assert resp.status_code == 400


def test_live_endpoint_serves_partial_output(client_logged, built_run):
    # nothing live -> stage null
    assert client_logged.get(f"/api/runs/{built_run.run_id}/live").json() == {"stage": None}
    # a live file appears while a stage is running
    (built_run.dir / "10-live.json").write_text(
        json.dumps({"stage": "build", "role_ar": "المطور", "text": "partial..."},
                   ensure_ascii=False),
        encoding="utf-8",
    )
    data = client_logged.get(f"/api/runs/{built_run.run_id}/live").json()
    assert data["stage"] == "build"
    assert data["text"] == "partial..."


def test_the_live_file_has_the_original_shape(tmp_path, config):
    """The original wrote exactly {stage, role_ar, text} on every chunk, and
    removed the file when the stage ended (a stale one would show "writing
    now" on a finished run forever). Both halves are checked here by reading
    the file from inside the chunk callback."""
    runs_root = tmp_path / "runs"
    seen = []

    class Probe:
        def __init__(self, inner):
            self.inner = inner

        def chat(self, model, messages, temperature=0.2, max_tokens=None, on_chunk=None,
                 response_format=None):
            if on_chunk is None:  # a gate's own sub-call never streams
                return self.inner.chat(
                    model, messages, temperature, max_tokens, None, response_format
                )

            def wrapped(text):
                on_chunk(text)
                live = next(runs_root.iterdir()) / "10-live.json"
                seen.append((json.loads(live.read_text(encoding="utf-8")), text))

            return self.inner.chat(
                model, messages, temperature, max_tokens, wrapped, response_format
            )

        def __getattr__(self, name):
            return getattr(self.inner, name)

    pipe = Pipeline(config, Probe(MockLLM()), runs_root=runs_root)
    run = pipe.start("idea")
    assert seen, "no chunks were streamed"
    payload, text = seen[-1]
    assert set(payload) == {"stage", "role_ar", "text"}
    assert payload["text"] == text
    assert payload["role_ar"]
    assert not (run.dir / "10-live.json").exists()


def test_stage_timing_matches_the_original(client_logged, built_run):
    """Epoch floats for the stamps and a one-decimal duration per stage, and
    the run's duration is the last finish minus the creation time - the same
    arithmetic the original's API did."""
    data = client_logged.get(f"/api/runs/{built_run.run_id}").json()
    timed = [s for s in data["stages"] if s["started_at"] and s["finished_at"]]
    assert timed
    for stage in timed:
        assert isinstance(stage["started_at"], float)
        assert isinstance(stage["finished_at"], float)
        assert stage["duration"] == round(stage["finished_at"] - stage["started_at"], 1)
    finishes = [s["finished_at"] for s in data["stages"] if s["finished_at"]]
    assert data["duration"] == pytest.approx(max(finishes) - data["created_at"], abs=0.5)
