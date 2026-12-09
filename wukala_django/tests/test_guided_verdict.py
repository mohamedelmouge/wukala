"""M62: guided decoding on the gating verdict (Outlines, Willard & Louf,
arXiv:2307.09702).

The review verdict that gates the build is now sampled under a JSON schema
the model server enforces at decoding time, so a small model cannot lose
the verdict to formatting. Prose replies (older servers without
response_format) still go through the classic parser.
"""
import json
import re

from wk_core.config import load_config
from wk_core.llm import MockLLM
from wk_core.parse import parse_guided_verdict
from wk_runs.engine import Pipeline


def make_pipeline(tmp_path, monkeypatch, llm, cfg_data=None):
    monkeypatch.delenv("WUKALA_MODEL", raising=False)
    monkeypatch.delenv("WUKALA_BASE_URL", raising=False)
    monkeypatch.chdir(tmp_path)
    cfg_file = tmp_path / "c.json"
    cfg_file.write_text(json.dumps(cfg_data or {}))
    return Pipeline(load_config(cfg_file), llm, runs_root=tmp_path / "runs")


def _guided_calls(llm):
    return [
        c
        for c in llm.calls
        if any(
            m["role"] == "user" and "GUIDED VERDICT" in m["content"]
            for m in c["messages"]
        )
    ]


def _json_revise_responder(verdict):
    def responder(system, messages):
        user_text = "\n".join(m["content"] for m in messages if m["role"] == "user")
        if re.search(r"Role key:\s*reviewer\b", system) and "GUIDED VERDICT" in user_text:
            return json.dumps(
                {"verdict": verdict, "feedback": "Corrected review body."}
            )
        return MockLLM._default_response(system, messages)

    return responder


def test_schema_sent_and_verdict_guaranteed(tmp_path, monkeypatch, db):
    llm = MockLLM(_json_revise_responder("APPROVED"))
    pipe = make_pipeline(tmp_path, monkeypatch, llm)
    run = pipe.start("تطبيق عادات بسيط")
    assert run.status == "done"
    guided = _guided_calls(llm)
    # ESC (M74, arXiv:2401.10480): two agreeing APPROVED votes decide the
    # round, so the third of the default 3 votes is never sampled
    assert len(guided) == 2
    assert all(
        c["response_format"]["json_schema"]["name"] == "review_verdict"
        for c in guided
    )
    docs = list((tmp_path / "runs").rglob("06b-verdict-votes.md"))
    assert docs, "vote artifact missing"
    text = docs[0].read_text(encoding="utf-8")
    assert "2/2 samples schema-valid" in text


def test_json_rejection_reconstructs_the_verdict_line(tmp_path, monkeypatch, db):
    # every vote rejects as JSON: the reconstructed review must still carry
    # an exact verdict line the gate can read -> the run keeps fixing until
    # the review rounds run out and fails honestly
    llm = MockLLM(_json_revise_responder("CHANGES REQUESTED"))
    pipe = make_pipeline(tmp_path, monkeypatch, llm)
    run = pipe.start("تطبيق عادات بسيط")
    assert run.status == "failed"
    docs = list((tmp_path / "runs").rglob("06b-verdict-votes.md"))
    text = docs[0].read_text(encoding="utf-8")
    assert "Corrected review body." in text
    assert "CHANGES REQUESTED: 2" in text  # ESC stops after 2 agreements


def test_prose_fallback_still_gates(tmp_path, monkeypatch, db):
    # an older server ignored response_format and the model answered prose:
    # the classic parser decides, exactly as before
    def responder(system, messages):
        user_text = "\n".join(m["content"] for m in messages if m["role"] == "user")
        if re.search(r"Role key:\s*reviewer\b", system) and "GUIDED VERDICT" in user_text:
            return "Review notes.\n\nVerdict: APPROVED"
        return MockLLM._default_response(system, messages)

    llm = MockLLM(responder)
    pipe = make_pipeline(tmp_path, monkeypatch, llm)
    run = pipe.start("تطبيق عادات بسيط")
    assert run.status == "done"


def test_parse_guided_verdict_variants():
    assert parse_guided_verdict(
        '{"verdict": "APPROVED", "feedback": "ok"}'
    ) == ("APPROVED", "ok")
    assert parse_guided_verdict(
        '```json\n{"verdict": "CHANGES REQUESTED", "feedback": "fix x"}\n```'
    ) == ("CHANGES REQUESTED", "fix x")
    assert parse_guided_verdict("Verdict: APPROVED") == ("", "")
    assert parse_guided_verdict('{"verdict": "MAYBE"}') == ("", "")
    assert parse_guided_verdict("") == ("", "")
