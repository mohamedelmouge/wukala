"""wukala_stats - the same four lines `python3 -m wukala stats` prints.

    python3 manage.py wukala_stats

Counts every run in the database (archived ones included, as the original
counted every folder), sums the stage tokens, and averages the wall time of
the runs that finished.
"""
from __future__ import annotations

from django.core.management.base import BaseCommand

from wk_runs.models import Run


class Command(BaseCommand):
    help = "إحصائيات كل التشغيلات: عدد، نسبة نجاح، توكنز، متوسط المدة"

    def add_arguments(self, parser):
        parser.add_argument("--archived", action="store_true", help="احسب المؤرشفة بس")

    def handle(self, *args, **opts):
        from wk_runs.db import ensure_schema

        if ensure_schema():
            self.stdout.write("قاعدة البيانات كانت محتاجة ترحيل - عملت الترحيلات الأول")

        qs = Run.objects.all()
        if opts["archived"]:
            qs = qs.filter(archived=True)
        total = done = failed = running = canceled = tokens = 0
        durations = []
        for run in qs.prefetch_related("stages"):
            total += 1
            if run.status == "done":
                done += 1
            elif run.status == "failed":
                failed += 1
            elif run.status == "running":
                running += 1
            elif run.status == "canceled":
                canceled += 1
            stages = list(run.stages.all())
            tokens += sum(s.tokens_prompt + s.tokens_completion for s in stages)
            finished = [s.finished_at for s in stages if s.finished_at]
            if run.status == "done" and finished:
                durations.append((max(finished) - run.created_at).total_seconds())
        decided = done + failed
        self.stdout.write(
            f"total runs: {total} (done {done}, failed {failed}, "
            f"running {running}, canceled {canceled})"
        )
        if decided:
            self.stdout.write(f"success rate: {100 * done // decided}%")
        self.stdout.write(f"total tokens: {tokens}")
        if durations:
            self.stdout.write(f"avg run duration: {sum(durations) / len(durations):.0f}s")
