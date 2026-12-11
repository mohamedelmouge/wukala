"""Test setup for the Django-first wukala.

No pytest-django dependency: the settings module is configured here, one
temporary sqlite database is migrated once for the session, and the `db`
fixture empties the wukala tables around each test that needs them.
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_TMP = Path(tempfile.mkdtemp(prefix="wk-dj-tests-"))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
os.environ.setdefault("WUKALA_DJ_DB", str(_TMP / "test.sqlite3"))
os.environ.setdefault("WUKALA_RUNS_DIR", str(_TMP / "runs"))
os.environ.setdefault("WUKALA_DJ_REQUIRE_LOGIN", "1")

import django  # noqa: E402

django.setup()

from django.core.management import call_command  # noqa: E402

call_command("migrate", verbosity=0)


@pytest.fixture(scope="session", autouse=True)
def _runs_root():
    from django.conf import settings

    Path(settings.WUKALA_RUNS_DIR).mkdir(parents=True, exist_ok=True)
    return Path(settings.WUKALA_RUNS_DIR)


@pytest.fixture(autouse=True)
def offline_search(monkeypatch):
    """The suite never touches the network.

    The research hooks call the live web and literature search; with the
    network slow or blocked each run waited out a DNS timeout, so the same
    tests took 20s or 0.2s depending on the day. Stub both at the hook's own
    names: a run then continues on the model's knowledge exactly as it does
    offline. A test that wants results passes them in itself."""
    from wk_runs.gates import research_sources

    monkeypatch.setattr(research_sources, "search_web", lambda *a, **k: ([], ""))
    monkeypatch.setattr(research_sources, "search_literature", lambda *a, **k: ([], ""))


@pytest.fixture
def db():
    """Clean wukala tables (and users) for a test that needs the database."""
    from django.contrib.auth import get_user_model
    from django.core.cache import cache

    from wk_runs.models import (
        Artifact,
        Client,
        ConfigChange,
        Event,
        Idea,
        QueueItem,
        Run,
        Schedule,
        Stage,
    )

    def wipe():
        QueueItem.objects.all().delete()
        Schedule.objects.all().delete()
        Idea.objects.all().delete()
        Client.objects.all().delete()
        Event.objects.all().delete()
        Artifact.objects.all().delete()
        ConfigChange.objects.all().delete()
        Stage.objects.all().delete()
        Run.objects.all().delete()
        get_user_model().objects.all().delete()
        cache.clear()

    wipe()
    yield
    wipe()


@pytest.fixture
def runs_dir(tmp_path, settings):
    """Point one test at its own runs folder."""
    path = tmp_path / "runs"
    path.mkdir()
    settings.WUKALA_RUNS_DIR = path
    return path


@pytest.fixture
def settings():
    """A writable view of Django's settings for one test (pytest-django
    ships this fixture; this project has no pytest-django dependency)."""
    from django.conf import settings as dj_settings
    from django.test.utils import override_settings

    original = {k: getattr(dj_settings, k) for k in ("WUKALA_RUNS_DIR",)}
    with override_settings():
        yield dj_settings
    for key, value in original.items():
        setattr(dj_settings, key, value)


@pytest.fixture
def client():
    from django.test import Client
    from django.test.utils import override_settings

    with override_settings(ALLOWED_HOSTS=["testserver", "127.0.0.1", "localhost"]):
        yield Client()
