"""App config for wk_core: the one process-wide setup this package needs."""
from __future__ import annotations

from django.apps import AppConfig


class CoreConfig(AppConfig):
    name = "wk_core"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self) -> None:
        # Arabic and emoji must not crash a command on a legacy Windows code
        # page (see wk_core.console). Cheap, idempotent, and a no-op under a
        # test runner that captures the streams.
        from .console import harden_streams

        harden_streams()
