"""wukala_cleanup - delete old failed/canceled runs (dry-run by default).

    python3 manage.py wukala_cleanup
    python3 manage.py wukala_cleanup --days 7
    python3 manage.py wukala_cleanup --days 7 --yes
"""
from __future__ import annotations

from django.core.management.base import BaseCommand, CommandError

from wk_runs.cleanup import delete_runs, find_stale_runs


class Command(BaseCommand):
    help = "امسح التشغيلات القديمة اللي فشلت أو اتلغت (بس بعد ما تشوفها)"

    def add_arguments(self, parser):
        parser.add_argument("--days", type=int, default=30, help="أقدم من كام يوم (30)")
        parser.add_argument("--yes", action="store_true", help="امسح فعلاً")

    def handle(self, *args, **opts):
        from wk_runs.db import ensure_schema

        if ensure_schema():
            self.stdout.write("قاعدة البيانات كانت محتاجة ترحيل - عملت الترحيلات الأول")

        try:
            stale = find_stale_runs(days=opts["days"])
        except ValueError as exc:
            raise CommandError(str(exc))
        if not stale:
            self.stdout.write(f"مفيش تشغيلات فاشلة أو ملغية أقدم من {opts['days']} يوم")
            return
        for row in stale:
            self.stdout.write(f"{row['id']}  {row['status']:8s}  {row['idea'][:60]}")
        if not opts["yes"]:
            self.stdout.write(
                f"\n{len(stale)} تشغيلة هتتشال. شغّل تاني مع --yes عشان تمسح فعلاً."
            )
            return
        removed = delete_runs([row["id"] for row in stale])
        self.stdout.write(f"اتشالوا {removed} تشغيلة")
