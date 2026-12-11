"""wukala_digest - a markdown digest of what the company shipped recently.

    python3 manage.py wukala_digest
    python3 manage.py wukala_digest --days 30 --client "كافيه النور" --out week.md

Same output as `python3 -m wukala digest`: the markdown on stdout, or `wrote
<path>` when --out is given.
"""
from __future__ import annotations

from pathlib import Path

from django.core.management.base import BaseCommand

from wk_runs.digest import build_digest


class Command(BaseCommand):
    help = "تقرير ماركداون عن التشغيلات الأخيرة"

    def add_arguments(self, parser):
        parser.add_argument("--days", type=int, default=7, help="كام يوم لورا (7)")
        parser.add_argument("--out", help="اكتب الماركداون في الملف ده")
        parser.add_argument("--client", help="تشغيلات العميل ده بس")

    def handle(self, *args, **opts):
        from wk_runs.db import ensure_schema

        if ensure_schema():
            self.stdout.write("قاعدة البيانات كانت محتاجة ترحيل - عملت الترحيلات الأول")

        try:
            md = build_digest(days=opts["days"], client=opts["client"] or "")
        except ValueError as exc:
            self.stderr.write(f"error: {exc}")
            raise SystemExit(1)
        if opts["out"]:
            path = Path(opts["out"])
            path.write_text(md, encoding="utf-8")
            self.stdout.write(f"wrote {opts['out']}")
        else:
            self.stdout.write(md, ending="")
