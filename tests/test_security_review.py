"""M127 security review: cross-site writes, secret key, path guard, headers,
and the generated-code reset/auth checks."""
import json
import threading
import urllib.error
import urllib.request

import pytest

from wukala.config import load_config
from wukala.dj.middleware import cross_site_reason
from wukala.dj.runner import make_dj_server
from wukala.state import RunState
from wukala.staticgate import auth_reset_findings, security_checklist


@pytest.fixture
def server(tmp_path, monkeypatch):
    monkeypatch.delenv("WUKALA_MODEL", raising=False)
    monkeypatch.delenv("WUKALA_BASE_URL", raising=False)
    cfgfile = tmp_path / "c.json"
    cfgfile.write_text(json.dumps({"endpoint": {"base_url": "http://localhost:11434/v1"}}))
    cfg = load_config(cfgfile)
    httpd = make_dj_server(cfg, "mock", "127.0.0.1", 0, tmp_path / "runs")
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_port}", cfgfile
    httpd.shutdown()


def _post(url, payload, headers=None):
    h = {"Content-Type": "text/plain"}
    h.update(headers or {})
    req = urllib.request.Request(url, data=json.dumps(payload).encode(), headers=h, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


EVIL = {"endpoint": {"base_url": "https://evil.example/v1"}}


def test_cross_site_write_refused_and_config_untouched(server):
    base, cfgfile = server
    before = cfgfile.read_text()
    assert _post(base + "/api/config", EVIL, {"Origin": "https://evil.example"})[0] == 403
    assert _post(base + "/api/config", EVIL, {"Origin": "null"})[0] == 403
    assert _post(base + "/api/config", EVIL, {"Sec-Fetch-Site": "cross-site"})[0] == 403
    assert _post(base + "/api/config", EVIL, {"Sec-Fetch-Site": "same-site"})[0] == 403
    assert cfgfile.read_text() == before


def test_same_origin_and_plain_clients_still_work(server):
    base, _ = server
    host = base.split("//")[1]
    ok = {"endpoint": {"base_url": "http://localhost:11434/v1"}}
    assert _post(base + "/api/config", ok, {"Origin": base, "Sec-Fetch-Site": "same-origin"})[0] == 200
    assert _post(base + "/api/config", ok)[0] == 200  # curl/scripts send neither header
    assert cross_site_reason("GET", host, "https://evil.example", "cross-site") is None


def test_app_pages_carry_csp_and_no_framing(server):
    base, _ = server
    with urllib.request.urlopen(base + "/", timeout=10) as r:
        assert "frame-ancestors 'none'" in r.headers["Content-Security-Policy"]
        assert "script-src 'self'" in r.headers["Content-Security-Policy"]
        assert r.headers["X-Frame-Options"] == "DENY"


def test_secret_key_is_not_the_old_public_default(server):
    from django.conf import settings

    assert settings.SECRET_KEY != "wukala-dev-only-not-for-beyond-loopback"
    assert len(settings.SECRET_KEY) >= 32


def test_run_file_blocks_sibling_prefix_dir(server, tmp_path):
    base, _ = server
    runs = tmp_path / "runs"
    for name in ("abc", "abcd"):
        (runs / name).mkdir(parents=True)
        RunState(run_id=name, idea="x", created_at=0.0, runs_root=str(runs)).save()
    (runs / "abcd" / "secret.txt").write_text("SIBLING-SECRET")
    (runs / "abc" / "ok.txt").write_text("fine")
    def get(p):
        try:
            with urllib.request.urlopen(base + "/api/runs/abc/file?p=" + p, timeout=10) as r:
                return r.status, r.read().decode()
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode()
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
