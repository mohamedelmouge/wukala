"""wukala_archive - archive or unarchive a run, like `python3 -m wukala archive`.

    python3 manage.py wukala_archive 20261207-120000-ab12cd
"""
from __future__ import annotations

from django.core.management.base import BaseCommand, CommandError

from wk_runs.models import Run


class Command(BaseCommand):
    help = "أرشف تشغيلة أو رجّعها (بتختفي من القائمة الافتراضية)"

    def add_arguments(self, parser):
        parser.add_argument("run_id")

    def handle(self, *args, **opts):
        from wk_runs.db import ensure_schema

        if ensure_schema():
            self.stdout.write("قاعدة البيانات كانت محتاجة ترحيل - عملت الترحيلات الأول")

        run = Run.objects.filter(run_id=opts["run_id"]).first()
        if run is None:
            raise CommandError(f"مفيش تشغيلة بالمعرّف {opts['run_id']}")
        run.archived = not run.archived
        run.save(update_fields=["archived"])
        self.stdout.write("archived" if run.archived else "unarchived")
