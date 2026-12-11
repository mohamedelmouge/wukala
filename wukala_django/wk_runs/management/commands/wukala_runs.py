"""wukala_runs - list runs, or show one run in detail.

    python3 manage.py wukala_runs
    python3 manage.py wukala_runs --status failed
    python3 manage.py wukala_runs --show 20261207-120000-ab12cd
"""
from __future__ import annotations

from django.core.management.base import BaseCommand, CommandError

from wk_runs.engine import STAGES, STAGE_TITLES_AR
from wk_runs.models import Run


class Command(BaseCommand):
    help = "اعرض التشغيلات أو تفاصيل تشغيلة"

    def add_arguments(self, parser):
        parser.add_argument("--status", choices=["running", "done", "failed", "canceled"])
        parser.add_argument("--q", help="فلترة بكلمة في الفكرة أو العميل")
        parser.add_argument("--show", metavar="RUN_ID", help="تفاصيل تشغيلة واحدة")
        parser.add_argument("--limit", type=int, default=50)
        parser.add_argument(
            "--archived", action="store_true", help="اعرض المؤرشفة بس (الافتراضي بيخفيها)"
        )

    def handle(self, *args, **opts):
        from wk_runs.db import ensure_schema

        if ensure_schema():
            self.stdout.write("قاعدة البيانات كانت محتاجة ترحيل - عملت الترحيلات الأول")

        if opts["show"]:
            run = Run.objects.filter(run_id=opts["show"]).first()
            if run is None:
                raise CommandError("مفيش تشغيلة بالمعرّف ده")
            self.stdout.write(f"{run.run_id}  [{run.status}]  {run.idea}")
            self.stdout.write(f"الفريق: {run.stack or '-'}  العميل: {run.client_name or '-'}")
            self.stdout.write(f"المجلد: {run.dir}")
            stages = run.stage_map
            for key, _role in STAGES:
                rec = stages.get(key)
                state = rec.status if rec else "pending"
                self.stdout.write(
                    f"  {key:<9} {state:<8} {STAGE_TITLES_AR[key]:<14} "
                    f"{rec.artifact if rec and rec.artifact else ''}"
                )
            return
        qs = Run.objects.all()
        if opts["archived"]:
            qs = qs.filter(archived=True)
        else:
            qs = qs.filter(archived=False)
        if opts["status"]:
            qs = qs.filter(status=opts["status"])
        rows = list(qs)
        if opts["q"]:
            # the original searched the idea and the note together; the note
            # lives in the run folder (note.txt), not in a column
            q = opts["q"].lower()

            def matches(run) -> bool:
                note = ""
                try:
                    note = (run.dir / "note.txt").read_text(encoding="utf-8").lower()
                except OSError:
                    pass
                return q in str(run.idea or "").lower() or q in note

            rows = [r for r in rows if matches(r)]
        rows = rows[: opts["limit"]]
        if not rows:
            self.stdout.write("مفيش تشغيلات.")
            return
        for run in rows:
            self.stdout.write(
                f"{run.run_id}  {run.status:<8}  {run.created_at:%Y-%m-%d %H:%M}  "
                f"{run.idea[:70]}"
            )
