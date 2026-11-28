"""M81: Mohamed's 7-point security checklist (OWASP Top 10) + runtime
posture (CWE-614 / CWE-352 / CWE-770, cwe.mitre.org).

A fully local static scan of the build output: (1) hardcoded secrets
belong in env files, (2) object-level authorization (querysets filtered
by request.user), (3) server-side input validation, (4) parameterized
SQL only, (5) pinned dependencies, (6) DEBUG off in production, plus
runtime posture: secure cookies (CWE-614), CSRF protection (CWE-352)
and rate limiting (CWE-770, advisory). One bounded dev repair; the
artifact (05o-security-checklist.md) is always written, carries an
Arabic summary, and the client report context picks it up. semgrep /
pip-audit / OWASP ZAP run as OPTIONAL steps only when installed.
pipeline.security_checklist: false opts out.
"""
import json
import re

from wukala.config import load_config
from wukala.llm import MockLLM
from wukala.pipeline import Pipeline, _context
from wukala.staticgate import (
    optional_security_scanners,
    security_checklist,
)

INSECURE = (
    "Implementation.\n\n"
    "```path:settings.py\n"
    'SECRET_KEY = "django-insecure-abc123secretkey"\n'
    "DEBUG = True\n"
    'ALLOWED_HOSTS = ["*"]\n'
    'DATABASES = {"default": {"ENGINE": "django.db.backends.postgresql", '
    '"NAME": "appdb", "PASSWORD": "hunter2"}}\n'
    "SESSION_COOKIE_SECURE = False\n"
    "```\n\n"
    "```path:views.py\n"
    "from django.db import connection\n\n"
    "def user_list(request):\n"
    "    rows = Item.objects.all()\n"
    '    q = request.GET.get("q")\n'
    "    with connection.cursor() as cur:\n"
    '        cur.execute(f"SELECT * FROM items WHERE name = \'{q}\'")\n'
    "    return rows\n"
    "```\n\n"
    "```path:models.py\n"
    "from django.db import models\n\n"
    "class Item(models.Model):\n"
    '    owner = models.ForeignKey("auth.User", on_delete=models.CASCADE)\n'
    "```\n\n"
    "```path:requirements.txt\n"
    "django\n"
    "requests==2.32.3\n"
    "```\n"
)

FIXED = (
    "All security findings fixed.\n\n"
    "```path:settings.py\n"
    "import os\n"
    'SECRET_KEY = os.environ["SECRET_KEY"]\n'
    'DEBUG = os.environ.get("DEBUG", "false") == "true"\n'
    'ALLOWED_HOSTS = os.environ.get("ALLOWED_HOSTS", "localhost").split(",")\n'
    'DATABASES = {"default": {"ENGINE": "django.db.backends.postgresql", '
    '"NAME": "appdb", "PASSWORD": os.environ["DB_PASSWORD"]}}\n'
    "SESSION_COOKIE_SECURE = not DEBUG\n"
    "CSRF_COOKIE_SECURE = not DEBUG\n"
    "REST_FRAMEWORK = {'DEFAULT_THROTTLE_CLASSES': "
    "['rest_framework.throttling.AnonRateThrottle']}\n"
    "```\n\n"
    "```path:views.py\n"
    "from django import forms\n"
    "from django.db import connection\n\n"
    "class SearchForm(forms.Form):\n"
    "    q = forms.CharField()\n\n"
    "def user_list(request):\n"
    "    rows = Item.objects.filter(owner=request.user)\n"
    "    form = SearchForm(request.GET)\n"
    "    if form.is_valid():\n"
    '        q = form.cleaned_data["q"]\n'
    "        with connection.cursor() as cur:\n"
    '            cur.execute("SELECT * FROM items WHERE name = %s", (q,))\n'
    "    return rows\n"
    "```\n\n"
    "```path:requirements.txt\n"
    "django==5.2.19\n"
    "requests==2.32.3\n"
    "```\n\n"
    "```path:.env.example\n"
    "SECRET_KEY=\n"
    "DB_PASSWORD=\n"
    "DEBUG=false\n"
    "ALLOWED_HOSTS=localhost\n"
    "```\n"
)


def make_pipeline(tmp_path, monkeypatch, llm, cfg_data=None):
    monkeypatch.delenv("WUKALA_MODEL", raising=False)
    monkeypatch.delenv("WUKALA_BASE_URL", raising=False)
    monkeypatch.chdir(tmp_path)
    cfg_file = tmp_path / "c.json"
    cfg_file.write_text(json.dumps(cfg_data or {}))
    return Pipeline(load_config(cfg_file), llm, runs_root=tmp_path / "runs")


def _responder(build_output, repair_output=None):
    def responder(system, messages):
        user_text = "\n".join(
            m["content"] for m in messages if m["role"] == "user"
        )
        if re.search(r"Role key:\s*dev\b", system):
            if "SECURITY CHECKLIST" in user_text:
                return repair_output or build_output
            if "SELF-CRITIQUE (Self-Refine)" in user_text:
                return "No problems found."
            if "Rewrite the COMPLETE implementation" in user_text:
                return build_output
            return build_output
        return MockLLM._default_response(system, messages)

    return responder


def _repair_calls(llm):
    return [
        c
        for c in llm.calls
        if any("SECURITY CHECKLIST" in m["content"] for m in c["messages"])
    ]


# ---------------------------------------------------------------------------
# unit: the scans


def test_unit_secrets_debug_hosts_flagged():
    files = [
        ("settings.py",
         'SECRET_KEY = "abc123secret"\n'
         "DEBUG = True\n"
         "ALLOWED_HOSTS = []\n"
         'DATABASES = {"default": {"PASSWORD": "hunter2"}}\n'),
    ]
    checks = {f.check for f in security_checklist(files)}
    assert "hardcoded_secret" in checks  # SECRET_KEY + DATABASES PASSWORD
    assert "debug_on" in checks
    assert "allowed_hosts_empty" in checks
    secrets = [f for f in security_checklist(files)
               if f.check == "hardcoded_secret"]
    assert len(secrets) == 2


def test_unit_env_based_settings_clean():
    files = [
        ("settings.py",
         "import os\n"
         'SECRET_KEY = os.environ["SECRET_KEY"]\n'
         'DEBUG = os.environ.get("DEBUG", "false") == "true"\n'
         'ALLOWED_HOSTS = os.environ.get("HOSTS", "localhost").split(",")\n'),
        (".env.example", "SECRET_KEY=\nDEBUG=false\nHOSTS=localhost\n"),
    ]
    assert security_checklist(files) == []


def test_unit_string_built_sql_flagged_parameterized_clean():
    bad = [
        ("db.py", "cur.execute(f\"SELECT * FROM t WHERE x = '{v}'\")\n"),
        ("db2.py", 'Model.objects.raw("SELECT * FROM t WHERE x = %s" % v)\n'),
        ("db3.py", 'qs.extra(where=["x = 1"])\n'),
    ]
    checks = [f.check for f in security_checklist(bad)]
    assert checks == ["string_sql", "string_sql", "string_sql"]
    good = [
        ("db.py", 'cur.execute("SELECT * FROM t WHERE x = %s", (v,))\n'),
    ]
    assert security_checklist(good) == []


def test_unit_input_validation_and_owner_filter():
    files = [
        ("models.py",
         "from django.db import models\n"
         "class Item(models.Model):\n"
         '    owner = models.ForeignKey("auth.User", '
         "on_delete=models.CASCADE)\n"),
        ("views.py",
         "def user_list(request):\n"
         '    q = request.GET.get("q")\n'
         "    return Item.objects.all()\n"),
    ]
    checks = {f.check for f in security_checklist(files)}
    assert "unvalidated_input" in checks
    assert "missing_owner_filter" in checks
    fixed = [
        files[0],
        ("views.py",
         "def user_list(request):\n"
         "    form = SearchForm(request.GET)\n"
         "    if form.is_valid():\n"
         "        return Item.objects.filter(owner=request.user)\n"),
    ]
    assert {f.check for f in security_checklist(fixed)} <= {
        "no_rate_limiting"
    }


def test_unit_unpinned_deps_and_env_example():
    files = [
        ("settings.py", "import os\nX = os.environ.get('X', '1')\n"),
        ("requirements.txt", "django\nrequests==2.32.3\n"),
    ]
    checks = {f.check for f in security_checklist(files)}
    assert "unpinned_dep" in checks
    assert "missing_env_example" in checks
    ok = [
        files[0],
        ("requirements.txt", "django==5.2.19\nrequests==2.32.3\n"),
        (".env.example", "X=1\n"),
    ]
    assert security_checklist(ok) == []


def test_unit_runtime_posture_checks():
    files = [
        ("settings.py",
         "SESSION_COOKIE_SECURE = False\n"
         "SECURE_SSL_REDIRECT = False\n"),
        ("views.py",
         "from django.views.decorators.csrf import csrf_exempt\n"
         "@csrf_exempt\n"
         "def hook(request):\n"
         "    return None\n"),
        ("templates/form.html", '<form method="post"><input></form>\n'),
    ]
    checks = {f.check for f in security_checklist(files)}
    assert "secure_flag_off" in checks
    assert "csrf_exempt" in checks
    assert "missing_csrf_token" in checks
    assert "no_rate_limiting" in checks  # views.py endpoints, no throttle


def test_unit_throttled_project_no_advisory():
    files = [
        ("settings.py",
         "REST_FRAMEWORK = {'DEFAULT_THROTTLE_CLASSES': []}\n"),
        ("views.py", "def v(request):\n    return None\n"),
    ]
    assert security_checklist(files) == []


def test_unit_test_files_and_env_file():
    files = [
        ("tests/test_x.py", 'PASSWORD = "fake-for-tests"\nDEBUG = True\n'),
        (".env", "SECRET_KEY=real\n"),
    ]
    checks = [f.check for f in security_checklist(files)]
    assert checks == ["env_file_committed"]


def test_unit_missing_security_middleware():
    bad = [("settings.py",
            'MIDDLEWARE = ["django.middleware.common.CommonMiddleware"]\n')]
    assert [f.check for f in security_checklist(bad)] == [
        "missing_security_middleware"
    ]
    good = [("settings.py",
             'MIDDLEWARE = '
             '["django.middleware.security.SecurityMiddleware"]\n')]
    assert security_checklist(good) == []
    partial = [("settings.py", "DEBUG = False\n")]  # no MIDDLEWARE: no noise
    assert security_checklist(partial) == []


def test_optional_scanners_never_raise():
    lines = optional_security_scanners([("app.py", "x = 1\n")])
    assert any("semgrep" in line for line in lines)
    assert any("pip-audit" in line for line in lines)
    assert any("ZAP" in line for line in lines)


# ---------------------------------------------------------------------------
# integration


def test_insecure_build_gets_one_repair(tmp_path, monkeypatch):
    llm = MockLLM(_responder(INSECURE, FIXED))
    pipe = make_pipeline(tmp_path, monkeypatch, llm)
    state = pipe.start("موقع عقارات")
    assert state.status == "done"
    calls = _repair_calls(llm)
    assert len(calls) == 1  # one bounded repair
    doc = (state.dir / "05o-security-checklist.md").read_text(
        encoding="utf-8"
    )
    assert "hardcoded_secret" in doc
    assert "debug_on" in doc
    assert "string_sql" in doc
    assert "missing_owner_filter" in doc
    assert "unpinned_dep" in doc
    assert "secure_flag_off" in doc
    assert "Remaining after the repair: none" in doc
    assert "semgrep" in doc  # optional scanner line always recorded
    fixed = (state.dir / "deliverable" / "settings.py").read_text(
        encoding="utf-8"
    )
    assert "os.environ" in fixed
    assert (state.dir / "deliverable" / ".env.example").exists()
    log = (state.dir / "00-activity.log").read_text(encoding="utf-8")
    assert "فحص الأمان" in log


def test_repair_never_blocks_on_remainder(tmp_path, monkeypatch):
    # The repair returns the same insecure output: the run still
    # finishes and the remainder is recorded.
    llm = MockLLM(_responder(INSECURE, INSECURE))
    pipe = make_pipeline(tmp_path, monkeypatch, llm)
    state = pipe.start("موقع عقارات")
    assert state.status == "done"
    assert len(_repair_calls(llm)) == 1
    doc = (state.dir / "05o-security-checklist.md").read_text(
        encoding="utf-8"
    )
    assert "Remaining after the repair: [hardcoded_secret]" in doc


def test_clean_build_still_writes_report(tmp_path, monkeypatch):
    llm = MockLLM(_responder(FIXED))
    pipe = make_pipeline(tmp_path, monkeypatch, llm)
    state = pipe.start("موقع عقارات")
    assert state.status == "done"
    assert not _repair_calls(llm)
    doc = (state.dir / "05o-security-checklist.md").read_text(
        encoding="utf-8"
    )
    assert "(none - the project is clean)" in doc
    assert "فحص الأمان سليم" in doc


def test_security_checklist_disabled(tmp_path, monkeypatch):
    llm = MockLLM(_responder(INSECURE, FIXED))
    pipe = make_pipeline(
        tmp_path, monkeypatch, llm, {"pipeline": {"security_checklist": False}}
    )
    state = pipe.start("موقع عقارات")
    assert state.status == "done"
    assert not _repair_calls(llm)
    assert not (state.dir / "05o-security-checklist.md").exists()


def test_report_context_carries_security(tmp_path, monkeypatch):
    llm = MockLLM(_responder(INSECURE, FIXED))
    pipe = make_pipeline(tmp_path, monkeypatch, llm)
    state = pipe.start("موقع عقارات")
    assert state.status == "done"
    ctx = _context(state, "report")
    assert "SECURITY GATE RESULTS" in ctx
    assert "Security checklist" in ctx
    assert "ملخص بالعربي" in ctx
