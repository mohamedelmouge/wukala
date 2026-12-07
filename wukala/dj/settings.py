"""Django settings for the wukala web layer (M85 - the Django port).

Django is the project's web + data shell around the pure-Python engine:
URL routing, the JSON API, the admin, and a database that MIRRORS the
run JSON files (files stay canonical, so the web UI, the admin and the
terminal never disagree). Settings follow the official Django 5.2
deployment checklist and settings docs - the same env-based guidance
the tool's own checklist (M81) asks of generated projects:

- SECRET_KEY from the environment (WUKALA_DJ_SECRET_KEY), else a random
  per-install key stored owner-only in ~/.wukala/secret_key (M127).
- DEBUG off by default; WUKALA_DJ_DEBUG=1 for development.
- ALLOWED_HOSTS loopback-first (WUKALA_DJ_ALLOWED_HOSTS, comma list).
- DATABASES sqlite by default (WUKALA_DJ_DB path), overridable.
"""
from __future__ import annotations

import os
from pathlib import Path

DEBUG = os.environ.get("WUKALA_DJ_DEBUG", "") == "1"

def _local_secret_key() -> str:
    """Per-install random key (M127), kept in ~/.wukala/secret_key with
    owner-only permissions. Replaces a hardcoded public default that
    would let anyone forge signed sessions on this install."""
    import secrets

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
        return secrets.token_urlsafe(50)  # still random, just per process


SECRET_KEY = os.environ.get("WUKALA_DJ_SECRET_KEY") or _local_secret_key()
X_FRAME_OPTIONS = "DENY"
SECURE_REFERRER_POLICY = "same-origin"
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Strict"
CSRF_COOKIE_SAMESITE = "Strict"

# Loopback-first local tool; the CLI binds 127.0.0.1 by default.
ALLOWED_HOSTS = os.environ.get(
    "WUKALA_DJ_ALLOWED_HOSTS", "127.0.0.1,localhost"
).split(",")

# M162: the UI is behind a login. WUKALA_DJ_REQUIRE_LOGIN=0 switches it off
# for a loopback-only machine; `wukala serve` ignores the opt-out for any
# non-loopback host.
REQUIRE_LOGIN = os.environ.get("WUKALA_DJ_REQUIRE_LOGIN", "1") != "0"

ROOT_URLCONF = "wukala.dj.urls"
WSGI_APPLICATION = "wukala.dj.wsgi.application"

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "wukala.dj.runsdb",
]

# Order per the Django docs. SecurityMiddleware first so the SECURE_*
# settings reach every response; the API's JSON views are exempted from
# CSRF below because they authenticate nothing with cookies (loopback
# local tool) - the admin keeps full CSRF protection.
_AUTH_GATE = [
    # Django's own (5.1+): anonymous browsers are sent to LOGIN_URL, except
    # views marked @login_not_required (the login page, static assets).
    "wukala.dj.middleware.WukalaAccessMiddleware",
    "django.contrib.auth.middleware.LoginRequiredMiddleware",
]
_MIDDLEWARE_NO_GATE = [
    "django.middleware.security.SecurityMiddleware",
    "wukala.dj.middleware.SameOriginGuardMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "wukala.dj.middleware.ApiCsrfExemptMiddleware",
    "wukala.dj.middleware.SecurityHeadersMiddleware",
]
_i = _MIDDLEWARE_NO_GATE.index("django.contrib.auth.middleware.AuthenticationMiddleware") + 1
AUTH_MIDDLEWARE = _MIDDLEWARE_NO_GATE[:_i] + _AUTH_GATE + _MIDDLEWARE_NO_GATE[_i:]
MIDDLEWARE = AUTH_MIDDLEWARE if REQUIRE_LOGIN else _MIDDLEWARE_NO_GATE

LOGIN_URL = "/accounts/login/"
LOGIN_REDIRECT_URL = "/app/"
LOGOUT_REDIRECT_URL = "/accounts/login/"
SESSION_COOKIE_AGE = 8 * 60 * 60
SESSION_COOKIE_SECURE = os.environ.get("WUKALA_DJ_HTTPS", "") == "1"
CSRF_COOKIE_SECURE = SESSION_COOKIE_SECURE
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

_db_path = os.environ.get("WUKALA_DJ_DB")
if not _db_path:
    _default_db_dir = Path.home() / ".wukala"
    _default_db_dir.mkdir(parents=True, exist_ok=True)
    _db_path = str(_default_db_dir / "wukala.sqlite3")
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": _db_path,
    }
}

STATIC_URL = "static/"
USE_TZ = True
DEFAULT_CHARSET = "utf-8"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
