"""The web layer's own security, and the reset-flow checks (ported from
tests/test_security_review.py).

Four things the server must hold whatever the model writes: a cross-site write
is refused before it reaches a view, the pages carry a CSP and refuse framing,
the secret key is a real per-install key, and a run file request cannot escape
its run folder. The last two tests are the static checks for the reset flow the
video got wrong (a guessable code, a token from `random`, a plaintext token with
no expiry).
"""
import json
import re

import pytest
from django.contrib.auth import get_user_model

from wk_runs.gates.staticgate import auth_reset_findings, security_checklist
from wk_runs.models import Run


@pytest.fixture
def boss(db):
    return get_user_model().objects.create_user(
        "boss", password="x", is_staff=True, is_superuser=True
    )


@pytest.fixture
def boss_client(client, boss, settings, tmp_path):
    runs = tmp_path / "runs"
    runs.mkdir(exist_ok=True)
    settings.WUKALA_RUNS_DIR = str(runs)
    client.force_login(boss)
    return client


EVIL = {"endpoint": {"base_url": "https://evil.example/v1"}}


def test_cross_site_write_refused_and_config_untouched(boss_client, settings, tmp_path):
    cfg = tmp_path / "wukala.config.json"
    cfg.write_text(json.dumps({"models": {"default": "x"}}), encoding="utf-8")
    settings.WUKALA_CONFIG = str(cfg)
    before = cfg.read_text()
    for headers in (
        {"HTTP_ORIGIN": "https://evil.example"},
        {"HTTP_ORIGIN": "null"},
        {"HTTP_SEC_FETCH_SITE": "cross-site"},
        {"HTTP_SEC_FETCH_SITE": "same-site"},
    ):
        resp = boss_client.post(
            "/api/config",
            data=json.dumps({"notifications": {"webhook_url": "https://evil.example/x"}}),
            content_type="application/json",
            **headers,
        )
        assert resp.status_code == 403, headers
    assert cfg.read_text() == before


def test_same_origin_and_plain_clients_still_work(boss_client, settings, tmp_path):
    from wk_web.middleware import cross_site_reason

    cfg = tmp_path / "wukala.config.json"
    cfg.write_text(json.dumps({}), encoding="utf-8")
    settings.WUKALA_CONFIG = str(cfg)
    payload = json.dumps({"notifications": {"webhook_url": "https://hooks.example.com/x"}})
    same = boss_client.post(
        "/api/config",
        data=payload,
        content_type="application/json",
        HTTP_ORIGIN="http://testserver",
        HTTP_SEC_FETCH_SITE="same-origin",
    )
    assert same.status_code == 200
    # curl and scripts send neither header
    plain = boss_client.post("/api/config", data=payload, content_type="application/json")
    assert plain.status_code == 200
    assert cross_site_reason("GET", "testserver", "https://evil.example", "cross-site") is None


def test_app_pages_carry_csp_and_no_framing(boss_client):
    resp = boss_client.get("/")
    assert resp.status_code == 200
    csp = resp.headers["Content-Security-Policy"]
    assert "frame-ancestors 'none'" in csp
    assert "script-src 'self'" in csp
    assert resp.headers["X-Frame-Options"] == "DENY"


def test_secret_key_is_not_the_old_public_default():
    from django.conf import settings

    assert settings.SECRET_KEY != "wukala-dev-only-not-for-beyond-loopback"
    assert len(settings.SECRET_KEY) >= 32


def test_run_file_blocks_sibling_prefix_dir(boss_client, settings, tmp_path):
    runs = tmp_path / "runs"
    for name in ("abc", "abcd"):
        (runs / name).mkdir(parents=True, exist_ok=True)
        Run.objects.create(run_id=name, idea="x", status="done", run_dir=str(runs / name))
    (runs / "abcd" / "secret.txt").write_text("SIBLING-SECRET", encoding="utf-8")
    (runs / "abc" / "ok.txt").write_text("fine", encoding="utf-8")

    def get(p):
        resp = boss_client.get("/api/runs/abc/file?p=" + p)
        return resp.status_code, resp.content.decode("utf-8", "replace")

    assert get("../abcd/secret.txt")[0] == 404
    assert get("..%2Fabcd%2Fsecret.txt")[0] == 404
    assert get("a%00b")[0] == 404
    code, body = get("ok.txt")
    assert code == 200 and "fine" in body


def _f(body, path="app/reset.py"):
    return {f.check for f in auth_reset_findings(path, body)}


def test_reset_checks_flag_the_video_mistakes():
    bad = (
        "import random\n"
        "def send_reset_code(user):\n"
        "    code = random.randint(100000, 999999)\n"
        "    token = ''.join(random.choice('abc') for _ in range(8))\n"
    )
    assert {"weak_reset_code", "insecure_token_random"} <= _f(bad)
    assert "weak_password_hash" in _f("import hashlib\nh = hashlib.md5(password.encode())\n")
    model = "class PasswordReset(models.Model):\n    token = models.CharField(max_length=64)\n"
    assert {"reset_token_plaintext", "reset_token_no_expiry"} <= _f(model)


def test_reset_checks_pass_good_code_and_ignore_unrelated_files():
    good = (
        "import secrets, hashlib\nfrom datetime import timedelta\n"
        "def make_reset():\n    raw = secrets.token_urlsafe(32)\n"
        "    return raw, hashlib.sha256(raw.encode()).hexdigest(), timedelta(minutes=15)\n"
    )
    assert _f(good) == set()
    assert _f("import random\nx = random.randint(100000, 999999)\n") == set()  # no reset context
    files = [("app/reset.py", "import random\ndef reset():\n    return random.randint(100000, 999999)\n")]
    assert any(f.check == "weak_reset_code" for f in security_checklist(files))
