"""wukala_tick - one beat of the scheduler: fire due schedules, settle the
queue, start the next queued idea.

The original started a thread that slept 15 seconds and did this. Django runs
it from cron, a systemd timer, or `--loop`:

    python3 manage.py wukala_tick
    python3 manage.py wukala_tick --loop --every 15
"""
from __future__ import annotations

import time

from django.core.management.base import BaseCommand

from wk_runs import ops


class Command(BaseCommand):
    help = "نفّذ الجدولة والطابور مرة واحدة (أو في لوب)"

    def add_arguments(self, parser):
        parser.add_argument("--loop", action="store_true", help="فضل شغال")
        parser.add_argument("--every", type=int, default=15, help="ثواني بين كل نبضة")

    def tick(self):
        queued = ops.fire_due_schedules()
        for item in queued:
            self.stdout.write(f"الجدولة رمت في الطابور: {item.idea[:60]}")
        ops.settle_queue()
        return queued

    def handle(self, *args, **opts):
        from wk_runs.db import ensure_schema

        if ensure_schema():
            self.stdout.write("قاعدة البيانات كانت محتاجة ترحيل - عملت الترحيلات الأول")

        every = max(1, int(opts["every"]))
        if not opts["loop"]:
            queued = self.tick()
            self.stdout.write(f"نبضة واحدة خلصت ({len(queued)} من الجدولة)")
            return
        self.stdout.write(f"شغال في لوب كل {every} ثانية - Ctrl+C يوقف")
        try:
            while True:
                self.tick()
                time.sleep(every)
        except KeyboardInterrupt:
            self.stdout.write("وقفت")
