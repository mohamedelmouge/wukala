"""wukala_bench - score a finished run against a one-prompt baseline.

    python3 manage.py wukala_bench <run_id>

Same as `python3 -m wukala bench`: the same model gets the same idea in one
prompt, and both deliverables are scored on the same defect counters.
"""
from __future__ import annotations

from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from wk_core.config import load_config
from wk_core.llm import LLMError
from wk_runs.bench import run_bench
from wk_runs.models import Run
from wk_runs.services import build_llm


class Command(BaseCommand):
    help = "قارن تشغيلة خلصت ببرومبت واحد على نفس الموديل"

    def add_arguments(self, parser):
        parser.add_argument("run_id")
        parser.add_argument("--provider", choices=["openai", "mock"], default="openai")
        parser.add_argument("--config", dest="config_path", help="ملف الإعدادات")

    def handle(self, *args, **opts):
        run = Run.objects.filter(run_id=opts["run_id"]).first()
        run_dir = Path(settings.WUKALA_RUNS_DIR) / opts["run_id"]
        if run is None and not (run_dir / "state.json").exists() and not run_dir.is_dir():
            raise CommandError("مش لاقي الجولة")
        idea = run.idea if run is not None else ""
        if not idea:
            raise CommandError("مش لاقي فكرة الجولة")
        config = load_config(opts["config_path"] or settings.WUKALA_CONFIG or None)
        llm = build_llm(opts["provider"])
        try:
            self.stdout.write(run_bench(llm, config, idea, run_dir))
        except LLMError as exc:
            raise CommandError(
                f"المقارنة محتاجة رد من الموديل على البرومبت الواحد، والاتصال فشل: {exc}\n"
                "اتأكد إن الخادم شغّال: python3 manage.py wukala_doctor"
            )
