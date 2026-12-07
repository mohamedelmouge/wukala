"""Settings for wukala_django, the Django-first rebuild.

Everything is environment-driven and safe by default, following Django's
deployment checklist: random per-install SECRET_KEY, DEBUG off, loopback
hosts, SameSite=Strict cookies, and a login required for every page.

Environment
  WUKALA_DJ_SECRET_KEY    override the generated key
  WUKALA_DJ_DEBUG=1       development only
  WUKALA_DJ_ALLOWED_HOSTS comma list (default 127.0.0.1,localhost)
  WUKALA_DJ_DB            sqlite path (default ~/.wukala/wukala_django.sqlite3)
  WUKALA_RUNS_DIR         where run folders live (default ./runs)
  WUKALA_CONFIG           path of wukala.config.json (same file as before)
  WUKALA_DJ_REQUIRE_LOGIN=0   loopback-only opt-out; `wukala_serve` ignores
                              it for any non-loopback host
  WUKALA_DJ_HTTPS=1       mark cookies Secure (behind TLS)
"""
from __future__ import annotations

import os
import secrets
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DEBUG = os.environ.get("WUKALA_DJ_DEBUG", "") == "1"


def _local_secret_key() -> str:
    """Per-install random key kept owner-only in ~/.wukala/secret_key."""
    key_file = Path.home() / ".wukala" / "secret_key"
    try:
        if key_file.exists():
            key = key_file.read_text(encoding="utf-8").strip()
            if len(key) >= 32:
                return key
        key_file.parent.mkdir(parents=True, exist_ok=True)
        key = secrets.token_urlsafe(50)
        fd = os.open(str(key_file), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(key)
        return key
    except OSError:
        return secrets.token_urlsafe(50)


SECRET_KEY = os.environ.get("WUKALA_DJ_SECRET_KEY") or _local_secret_key()
ALLOWED_HOSTS = os.environ.get("WUKALA_DJ_ALLOWED_HOSTS", "127.0.0.1,localhost").split(",")

X_FRAME_OPTIONS = "DENY"
SECURE_REFERRER_POLICY = "same-origin"
SECURE_CONTENT_TYPE_NOSNIFF = True
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Strict"
CSRF_COOKIE_SAMESITE = "Strict"
SESSION_COOKIE_AGE = 8 * 60 * 60
SESSION_COOKIE_SECURE = os.environ.get("WUKALA_DJ_HTTPS", "") == "1"
CSRF_COOKIE_SECURE = SESSION_COOKIE_SECURE

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "wk_core",
    "wk_teams",
    "wk_runs",
    "wk_web",
]

REQUIRE_LOGIN = os.environ.get("WUKALA_DJ_REQUIRE_LOGIN", "1") != "0"

_MIDDLEWARE_HEAD = [
    "django.middleware.security.SecurityMiddleware",
    "wk_web.middleware.SameOriginGuardMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
]
_AUTH_GATE = [
    "wk_web.middleware.AccessMiddleware",
    # Django 5.1+: anonymous browsers go to LOGIN_URL unless the view is
    # marked @login_not_required
    "django.contrib.auth.middleware.LoginRequiredMiddleware",
]
_MIDDLEWARE_TAIL = [
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "wk_web.middleware.SecurityHeadersMiddleware",
]
AUTH_MIDDLEWARE = _MIDDLEWARE_HEAD + _AUTH_GATE + _MIDDLEWARE_TAIL
MIDDLEWARE = AUTH_MIDDLEWARE if REQUIRE_LOGIN else _MIDDLEWARE_HEAD + _MIDDLEWARE_TAIL

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"
LOGIN_URL = "/accounts/login/"
LOGIN_REDIRECT_URL = "/app/"
LOGOUT_REDIRECT_URL = "/accounts/login/"
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]
CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    }
]

_db = os.environ.get("WUKALA_DJ_DB")
if not _db:
    _dir = Path.home() / ".wukala"
    _dir.mkdir(parents=True, exist_ok=True)
    _db = str(_dir / "wukala_django.sqlite3")
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": _db,
        # background runs write while pages read: wait for the lock
        "OPTIONS": {"timeout": 30},
    }
}

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
USE_TZ = True
LANGUAGE_CODE = "ar"
TIME_ZONE = "Africa/Cairo"
USE_I18N = True
DEFAULT_CHARSET = "utf-8"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# wukala-specific
WUKALA_RUNS_DIR = Path(os.environ.get("WUKALA_RUNS_DIR", "runs"))
# which model backend the web UI uses: openai = your model server, mock = offline
WUKALA_PROVIDER = os.environ.get("WUKALA_PROVIDER", "openai")
WUKALA_CONFIG = os.environ.get("WUKALA_CONFIG", "")
