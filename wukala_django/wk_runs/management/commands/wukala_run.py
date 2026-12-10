"""wukala_run - run one client idea through the nine-stage pipeline.

    python3 manage.py wukala_run "فكرة العميل" --provider mock
    python3 manage.py wukala_run --resume 20261207-120000-ab12cd

Same idea, same flags as `python3 -m wukala run` in the original tool.
"""
from __future__ import annotations

from django.core.management.base import BaseCommand, CommandError

from wk_runs.engine import Pipeline
from wk_runs.services import make_pipeline


class Command(BaseCommand):
    help = "شغّل فكرة عميل من أول مرحلة لآخر مرحلة"

    def add_arguments(self, parser):
        parser.add_argument("idea", nargs="?", help="فكرة العميل")
        parser.add_argument("--resume", metavar="RUN_ID", help="استكمال تشغيلة موجودة")
        parser.add_argument("--stack", help="فرض فريق تقني (django, react, node, ...)")
        parser.add_argument("--client", default="", help="اسم العميل")
        parser.add_argument(
            "--provider",
            choices=["openai", "mock"],
            default="openai",
            help="openai = سيرفر الموديل (Ollama/vLLM)، mock = عرض أوفلاين",
        )

    def handle(self, *args, **opts):
        from wk_runs.db import ensure_schema

        if ensure_schema():
            self.stdout.write("قاعدة البيانات كانت محتاجة ترحيل - عملت الترحيلات الأول")

        pipe: Pipeline = make_pipeline(opts["provider"], progress=self.stdout.write)
        if opts["resume"]:
            run = pipe.resume(opts["resume"])
            self.stdout.write(f"خلصت التشغيلة {run.run_id}: {run.status}")
            self.stdout.write(f"الملفات: {run.dir}")
            return
        idea = (opts["idea"] or "").strip()
        if not idea:
            raise CommandError("اكتب فكرة العميل: manage.py wukala_run \"الفكرة\"")
        run = pipe.start(
            idea, client_name=opts["client"], stack=opts["stack"] or ""
        )
        self.stdout.write(f"خلصت التشغيلة {run.run_id}: {run.status}")
        self.stdout.write(f"الملفات: {run.dir}")
        if run.status != "done":
            raise CommandError(f"التشغيلة {run.run_id} وقفت بحالة {run.status}")
