"""wukala_smoke - the real end-to-end check on YOUR model server.

    python3 manage.py wukala_smoke
    python3 manage.py wukala_smoke --fast
    python3 manage.py wukala_smoke --provider mock

One tiny idea through the whole pipeline, with per-stage timings and an
honest PASS/FAIL. Exit code 2 when the model server is unreachable, 1 when
the run failed, 0 on PASS - the same contract as `python3 -m wukala smoke`.
"""
from __future__ import annotations

from django.conf import settings
from django.core.management.base import BaseCommand

from wk_core.config import load_config
from wk_core.llm import MockLLM
from wk_runs.smoke import SMOKE_IDEA, run_smoke


class Command(BaseCommand):
    help = "فحص حقيقي على موديلك: فكرة صغيرة من أول مرحلة لآخر مرحلة"

    def add_arguments(self, parser):
        parser.add_argument("--idea", help="فكرة بديلة بدل الفكرة الصغيرة الجاهزة")
        parser.add_argument("--fast", action="store_true", help="اقفل المزايا الإضافية للفحص السريع")
        parser.add_argument("--provider", choices=["openai", "mock"], default="openai")
        parser.add_argument("--config", dest="config_path", help="ملف الإعدادات")

    def handle(self, *args, **opts):
        config = load_config(opts["config_path"] or settings.WUKALA_CONFIG or None)
        llm = MockLLM() if opts["provider"] == "mock" else None
        code = run_smoke(
            config,
            llm=llm,
            idea=opts["idea"] or SMOKE_IDEA,
            fast=opts["fast"],
            runs_root=settings.WUKALA_RUNS_DIR,
            out=self.stdout.write,
        )
        if code:
            raise SystemExit(code)
