"""wukala_setup - install the Python libs and pull the models, once.

    python3 manage.py wukala_setup
    python3 manage.py wukala_setup --no-libs --model qwen3.5:4b
"""
from __future__ import annotations

import sys

from django.conf import settings
from django.core.management.base import BaseCommand

from wk_core.config import load_config
from wk_core.setupenv import configured_models, run_setup


class Command(BaseCommand):
    help = "جهّز البيئة مرة واحدة: مكتبات بايثون + موديلات Ollama"

    def add_arguments(self, parser):
        parser.add_argument("--model", action="append", dest="models", help="موديل تزوده")
        parser.add_argument("--no-libs", action="store_true", help="من غير تثبيت مكتبات بايثون")
        parser.add_argument("--no-models", action="store_true", help="من غير تحميل موديلات")
        parser.add_argument("--yes", action="store_true", help="حمّل من غير ما تسأل")
        parser.add_argument("--config", dest="config_path", help="ملف الإعدادات")

    def handle(self, *args, **opts):
        config = load_config(opts["config_path"] or settings.WUKALA_CONFIG or None)
        models = opts["models"] or configured_models(config.raw)

        def confirm(wanted):
            # the original asked before a multi-GB pull; a command with no
            # terminal and no --yes has nobody to ask, so it skips and says so
            if opts["yes"]:
                return True
            if not sys.stdin.isatty():
                self.stdout.write(
                    "⏭️  مش هحمّل موديلات من غير --yes (مفيش ترمينال أسأل فيه)."
                )
                return False
            answer = input(
                "أحمّل الموديلات دي دلوقتي؟ " + ", ".join(wanted) + " [y/N]: "
            ).strip().lower()
            return answer in ("y", "yes", "ا", "أ", "نعم")
        results = run_setup(
            models=models,
            install_python_libs=not opts["no_libs"],
            pull_models=not opts["no_models"],
            out=self.stdout.write,
            confirm=confirm,
        )
        failed = [k for k, v in results.items() if "فشل" in v or "مش متسطب" in v]
        if failed:
            raise SystemExit(1)
