"""Django settings for the wukala web layer (M85 - the Django port).

Django is the project's web + data shell around the pure-Python engine:
URL routing, the JSON API, the admin, and a database that MIRRORS the
run JSON files (files stay canonical, so the web UI, the admin and the
terminal never disagree). Settings follow the official Django 5.2
deployment checklist and settings docs - the same env-based guidance
the tool's own checklist (M81) asks of generated projects:

- SECRET_KEY from the environment (WUKALA_DJ_SECRET_KEY). The fallback
  is a labeled dev-only default for loopback use; set the env var
  before binding anything beyond loopback.
- DEBUG off by default; WUKALA_DJ_DEBUG=1 for development.
- ALLOWED_HOSTS loopback-first (WUKALA_DJ_ALLOWED_HOSTS, comma list).
- DATABASES sqlite by default (WUKALA_DJ_DB path), overridable.
"""
from __future__ import annotations

import os
from pathlib import Path

DEBUG = os.environ.get("WUKALA_DJ_DEBUG", "") == "1"

SECRET_KEY = os.environ.get(
    "WUKALA_DJ_SECRET_KEY",
    "wukala-dev-only-not-for-beyond-loopback",  # noqa: S105 - labeled dev default
)

# Loopback-first local tool; the CLI binds 127.0.0.1 by default.
ALLOWED_HOSTS = os.environ.get(
    "WUKALA_DJ_ALLOWED_HOSTS", "127.0.0.1,localhost"
).split(",")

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
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "wukala.dj.middleware.ApiCsrfExemptMiddleware",
]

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
