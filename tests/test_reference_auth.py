"""M131: the login/logout reference code is proven by running its own tests."""
import subprocess
import sys
import textwrap

import pytest

from wukala import reference


def _run(cmd, cwd, env=None):
    import os
    e = dict(os.environ, **(env or {}))
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=120, env=e)


def test_django_reference_passes_its_own_tests(tmp_path):
    reference.copy_to("django", tmp_path)
    (tmp_path / "accounts" / "__init__.py").write_text("")
    (tmp_path / "proj_urls.py").write_text(textwrap.dedent("""
        from django.urls import include, path
        urlpatterns = [path("accounts/", include("accounts.urls"))]
    """))
    settings = (tmp_path / "settings_auth.py").read_text()
    (tmp_path / "proj_settings.py").write_text(textwrap.dedent("""
        SECRET_KEY = "t" * 50
        DEBUG = False
        ALLOWED_HOSTS = ["testserver"]
        ROOT_URLCONF = "proj_urls"
        INSTALLED_APPS = ["django.contrib.auth", "django.contrib.contenttypes",
                          "django.contrib.sessions", "django.contrib.messages", "accounts"]
        MIDDLEWARE = ["django.contrib.sessions.middleware.SessionMiddleware",
                      "django.middleware.csrf.CsrfViewMiddleware",
                      "django.contrib.auth.middleware.AuthenticationMiddleware",
                      "django.contrib.messages.middleware.MessageMiddleware"]
        TEMPLATES = [{"BACKEND": "django.template.backends.django.DjangoTemplates", "APP_DIRS": True,
                      "OPTIONS": {"context_processors": ["django.template.context_processors.request",
                      "django.contrib.auth.context_processors.auth",
                      "django.contrib.messages.context_processors.messages"]}}]
        DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"}}
        DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
        USE_TZ = True
    """) + settings)
    r = _run([sys.executable, "-m", "django", "test", "accounts"], tmp_path,
             {"DJANGO_SETTINGS_MODULE": "proj_settings", "DJANGO_INSECURE_COOKIES": "1"})
    assert r.returncode == 0, r.stdout + r.stderr
    assert "Ran 7 tests" in r.stderr


@pytest.mark.parametrize("stack,mod", [("flask", "flask"), ("fastapi", "fastapi")])
def test_flask_and_fastapi_references_pass_their_own_tests(tmp_path, stack, mod):
    pytest.importorskip(mod)
    if stack == "fastapi":
        pytest.importorskip("httpx")
    reference.copy_to(stack, tmp_path)
    r = _run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "test_auth.py"], tmp_path,
             {"INSECURE_COOKIES": "1", "PYTHONPATH": str(tmp_path)})
    assert r.returncode == 0, r.stdout + r.stderr


def test_prompt_text_only_when_idea_needs_accounts_and_stack_has_reference():
    assert reference.prompt_text("django", "app for tracking home expenses", "build") == ""
    assert reference.prompt_text("react", "app with login", "build") == ""
    build = reference.prompt_text("django", "تطبيق فيه تسجيل دخول للمستخدمين", "build")
    assert "REFERENCE FILES" in build and "accounts/views.py" in build and "tests.py" not in build
    design = reference.prompt_text("flask", "a shop with user accounts", "design")
    assert "REFERENCE FILES" not in design and "session.clear()" in design
    assert reference.needs_auth("Login page") and reference.needs_auth("نظام صلاحيات")


def test_pipeline_injects_reference_into_build_prompt(tmp_path, monkeypatch):
    import json as _json

    from wukala.config import load_config
    from wukala.llm import MockLLM
    from wukala.pipeline import Pipeline

    monkeypatch.delenv("WUKALA_MODEL", raising=False)
    monkeypatch.delenv("WUKALA_BASE_URL", raising=False)
    monkeypatch.chdir(tmp_path)
    mock = MockLLM()
    pipe = Pipeline(load_config(tmp_path / "missing.json"), mock, runs_root=tmp_path / "runs")
    state = pipe.start("django app with login and signup for users", stack="django")
    assert state.status == "done"
    texts = ["\n".join(m["content"] for m in c["messages"]) for c in mock.calls]
    assert any("REFERENCE FILES" in t for t in texts), "reference never reached a prompt"

    cfg_file = tmp_path / "off.json"
    cfg_file.write_text(_json.dumps({"pipeline": {"reference_patterns": False}}))
    mock2 = MockLLM()
    pipe2 = Pipeline(load_config(cfg_file), mock2, runs_root=tmp_path / "runs2")
    pipe2.start("django app with login and signup for users", stack="django")
    texts2 = ["\n".join(m["content"] for m in c["messages"]) for c in mock2.calls]
    assert not any("REFERENCE FILES" in t for t in texts2)
