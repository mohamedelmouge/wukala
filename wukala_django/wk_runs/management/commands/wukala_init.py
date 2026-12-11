"""wukala_init - the first-run wizard: probe Ollama, pick a model, write config.

    python3 manage.py wukala_init
    python3 manage.py wukala_init --base-url http://127.0.0.1:11434 --model qwen3.5:4b
"""
from __future__ import annotations

from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand

from wk_core.config import DEFAULT_CONFIG_PATH
from wk_core.initwiz import run_init


class Command(BaseCommand):
    help = "معالج الإعداد الأول: بيكشف Ollama ويكتب ملف الإعدادات"

    def add_arguments(self, parser):
        parser.add_argument("--base-url", dest="base_url", help="عنوان سيرفر Ollama")
        parser.add_argument("--model", help="الموديل الافتراضي (من غير سؤال)")
        parser.add_argument("--force", action="store_true", help="اكتب فوق ملف موجود")
        parser.add_argument("--no-probe", action="store_true", help="من غير ما أكلم السيرفر")
        parser.add_argument("--config", dest="config_path", help="مسار ملف الإعدادات")

    def handle(self, *args, **opts):
        path = Path(
            opts["config_path"] or settings.WUKALA_CONFIG or DEFAULT_CONFIG_PATH
        )
        rc = run_init(
            path,
            base_url=opts["base_url"],
            model=opts["model"],
            force=opts["force"],
            no_probe=opts["no_probe"],
            out=self.stdout,
        )
        if rc:
            raise SystemExit(rc)
