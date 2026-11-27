"""Minimal Django settings for the wukala UI.

Django is used as the HTTP layer only: URL routing + views. There is no
ORM, admin, auth, sessions, or middleware - run state lives in the same
JSON files the CLI uses, so the web UI and the terminal never disagree.
"""
from __future__ import annotations

DEBUG = False

# No sessions or cookies exist in this app; Django just requires the setting.
SECRET_KEY = "wukala-local-tool-no-secrets-stored"

# Loopback-first local tool; the CLI binds 127.0.0.1 by default.
ALLOWED_HOSTS = ["*"]

ROOT_URLCONF = "wukala.dj.urls"
WSGI_APPLICATION = "wukala.dj.wsgi.application"

INSTALLED_APPS = []
MIDDLEWARE = []
DATABASES = {}

USE_TZ = True
DEFAULT_CHARSET = "utf-8"
