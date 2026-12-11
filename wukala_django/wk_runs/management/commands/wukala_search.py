"""wukala_search - search inside every run's artifacts from the terminal.

    python3 manage.py wukala_search "المنافسين"
    python3 manage.py wukala_search "TODO" --limit 10 --archived

Same output as `python3 -m wukala search`: one line per match,
`<run_id>  <file>:<line>  <snippet>`, or `no matches`.
"""
from __future__ import annotations

from django.core.management.base import BaseCommand

from wk_runs.search import search_artifacts


class Command(BaseCommand):
    help = "ابحث جوه ملفات كل التشغيلات"

    def add_arguments(self, parser):
        parser.add_argument("query", nargs="?", default="", help="الكلمة المطلوبة")
        parser.add_argument("--limit", type=int, default=50)
        parser.add_argument(
            "--archived", action="store_true", help="دوّر في المؤرشفة كمان"
        )

    def handle(self, *args, **opts):
        from wk_runs.db import ensure_schema

        if ensure_schema():
            self.stdout.write("قاعدة البيانات كانت محتاجة ترحيل - عملت الترحيلات الأول")

        try:
            matches = search_artifacts(
                opts["query"], limit=opts["limit"], include_archived=opts["archived"]
            )
        except ValueError as exc:
            self.stderr.write(f"error: {exc}")
            raise SystemExit(1)
        if not matches:
            self.stdout.write("no matches")
            return
        for m in matches:
            self.stdout.write(f"{m['run_id']}  {m['file']}:{m['line_no']}  {m['snippet']}")
