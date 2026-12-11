"""The auth rules from his explainer («وحط ده كمان»), and a run that applies them.

Four requirements: Argon2id (bcrypt as the fallback) and never a raw password;
credentials checked against the store with login attempts rate-limited; access
tokens of 10-30 minutes with a rotating refresh; and the session-vs-JWT tradeoff
taught explicitly - a session revokes instantly, a JWT lives until it expires
unless revocation is built on purpose.

They live in `wk_teams/rules` (areas Password, Login, Session), so the design,
build, review and QA prompts carry them, and `auth_flow_findings` in the static
gate catches the three a pattern can see. The proof at the bottom runs the real
pipeline with a scripted mock model over an auth idea.
"""
import json

import pytest

from wk_core.config import load_config
from wk_core.llm import MockLLM
from wk_runs.engine import Pipeline
from wk_runs.gates.staticgate import auth_flow_findings
from wk_teams.rules import block_for, by_area

GOOD_AUTH = '''import os
import time
from argon2 import PasswordHasher

hasher = PasswordHasher()
ATTEMPTS = {}
LIMIT = 5
WINDOW = 300
ACCESS_TTL = 20 * 60  # 20 minutes, inside the 10-30 minute rule


def hash_password(raw: str) -> str:
    return hasher.hash(raw)


def verify_password(stored: str, raw: str) -> bool:
    return hasher.verify(stored, raw)


def login(email: str, raw: str):
    now = time.time()
    hits = [t for t in ATTEMPTS.get(email, []) if now - t < WINDOW]
    if len(hits) >= LIMIT:
        raise ValueError("too many attempts - try again later")
    ATTEMPTS[email] = hits + [now]
    user = find_user(email)
    if user is None or not verify_password(user.password_hash, raw):
        return None
    return {"access_token": issue(user, ttl=ACCESS_TTL), "refresh_token": rotate(user)}
'''

BAD_AUTH = '''import hashlib
from datetime import timedelta


def hash_password(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


def login(email: str, raw: str):
    user = find_user(email)
    if user and user.password_hash == hash_password(raw):
        return {"access_token": make_token(user, expires=timedelta(days=30))}
    return None
'''


def test_the_four_rules_are_real_and_where_they_belong():
    ids = {r.id for r in by_area("Password")} | {r.id for r in by_area("Login")} | {
        r.id for r in by_area("Session")
    }
    assert {
        "auth.password.argon2",
        "auth.login.verify_and_limit",
        "auth.token.short_lived",
        "auth.session.vs_jwt",
    } <= ids
    for rule_id in ("auth.password.argon2", "auth.session.vs_jwt"):
        rule = next(r for r in by_area("Password") + by_area("Session") if r.id == rule_id)
        assert rule.text and rule.why and rule.verify


def test_the_rules_reach_the_code_writing_agent():
    block = block_for("django", "تطبيق فيه تسجيل دخول وحسابات مستخدمين", "build")
    for rule_id in (
        "auth.password.argon2",
        "auth.login.verify_and_limit",
        "auth.token.short_lived",
        "auth.session.vs_jwt",
    ):
        assert rule_id in block


def test_the_jwt_tradeoff_is_taught_not_just_named():
    block = block_for("flask", "login with accounts and a jwt api", "design")
    assert "revoked instantly" in block
    assert "revocation" in block


def test_a_clean_auth_flow_has_no_findings():
    assert auth_flow_findings("app/auth.py", GOOD_AUTH) == []


def test_the_fast_hash_and_the_long_token_are_caught():
    findings = auth_flow_findings("app/auth.py", BAD_AUTH)
    ids = {f.check for f in findings}
    assert "auth.password.argon2" in ids
    assert "auth.login.verify_and_limit" in ids
    assert "auth.token.short_lived" in ids


# -- through the real pipeline --------------------------------------------


def _responder(code):
    def responder(system, messages):
        user = "\n".join(m["content"] for m in messages if m["role"] == "user")
        if "YOUR ASSIGNED FILES" in user:
            return f"```path:app/auth.py\n{code}\n```"
        if "FILE PLAN REQUEST" in user:
            return json.dumps([{"path": "app/auth.py", "description": "the auth flow"}])
        if "sprint backlog" in (system + user):
            return f"```path:app/auth.py\n{code}\n```"
        return MockLLM._default_response(system, messages)

    return responder


def _run(tmp_path, monkeypatch, code):
    monkeypatch.delenv("WUKALA_MODEL", raising=False)
    monkeypatch.delenv("WUKALA_BASE_URL", raising=False)
    monkeypatch.chdir(tmp_path)
    cfg_file = tmp_path / "c.json"
    cfg_file.write_text(json.dumps({"pipeline": {"dev_count": 1, "self_refine": False}}))
    llm = MockLLM(_responder(code))
    run = Pipeline(load_config(cfg_file), llm, runs_root=tmp_path / "runs").start(
        "تطبيق فيه تسجيل دخول وحسابات مستخدمين وصلاحيات"
    )
    return run, llm


def test_a_generated_auth_flow_that_follows_the_rules_ships_clean(tmp_path, monkeypatch):
    run, llm = _run(tmp_path, monkeypatch, GOOD_AUTH)
    assert run.status == "done"
    code = (run.dir / "deliverable" / "app" / "auth.py").read_text(encoding="utf-8")
    assert "argon2" in code.lower()
    assert "too many attempts" in code
    assert "ACCESS_TTL = 20 * 60" in code
    # the code-writing agent was given the rules
    prompts = [
        "\n".join(m["content"] for m in c["messages"] if m["role"] == "user")
        for c in llm.calls
    ]
    assert any("auth.password.argon2" in p for p in prompts)
    assert any("auth.session.vs_jwt" in p for p in prompts)
    # and the static gate's own scan is clean of these findings
    checklist = run.dir / "05o-security-checklist.md"
    if checklist.exists():
        assert "auth.password.argon2" not in checklist.read_text(encoding="utf-8")


def test_a_generated_auth_flow_that_breaks_them_is_flagged(tmp_path, monkeypatch):
    run, _ = _run(tmp_path, monkeypatch, BAD_AUTH)
    assert run.status == "done"
    # the run's own security checklist carries the findings, by rule id
    text = (run.dir / "05o-security-checklist.md").read_text(encoding="utf-8")
    assert "auth.password.argon2" in text
    assert "auth.login.verify_and_limit" in text
    assert "auth.token.short_lived" in text
