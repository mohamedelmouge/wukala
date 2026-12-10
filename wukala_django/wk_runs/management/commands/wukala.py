"""wukala - one entry point in front of the management commands.

The original tool was `python3 -m wukala <command>`. The Django rebuild keeps
`manage.py`, but the same words should reach the same work, so this command
forwards to the management command behind each name:

    python3 manage.py wukala list
    python3 manage.py wukala run "تطبيق حجز" --provider mock
    python3 manage.py wukala doctor

Anything this table does not carry yet is named as missing rather than
silently ignored.
"""
from __future__ import annotations

import argparse

from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError

# original command -> the management command that does the work now
COMMANDS = {
    "run": "wukala_run",
    "list": "wukala_runs",
    "show": "wukala_runs",
    "doctor": "wukala_doctor",
    "rules": "wukala_rules",
    "bench": "wukala_bench",
    "audit": "wukala_audit",
    "smoke": "wukala_smoke",
    "serve": "wukala_serve",
    "parity": "parity",
    "provider": "wukala_provider",
    "tick": "wukala_tick",
}

# what the original CLI had and this build does not carry yet
NOT_YET = {
    "search": "البحث شغال في الـ API (GET /api/search) — أمر الترمينال لسه",
    "export": "التصدير شغال من الـ API (GET /api/runs/<id>/export) — أمر الترمينال لسه",
    "stats": "الإحصائيات شغالة من الـ API (GET /api/stats) — أمر الترمينال لسه",
    "digest": "الملخص شغال من الـ API (GET /api/digest) — أمر الترمينال لسه",
    "cleanup": "تنضيف التشغيلات القديمة لسه ما اتنقلش",
    "archive": "الأرشفة شغالة من الـ API (POST /api/runs/<id>/archive) — أمر الترمينال لسه",
    "init": "الكونفيج بيتكتب بأيدينا دلوقتي — معالج الإعداد لسه ما اتنقلش",
    "setup": "تنزيل المكتبات والموديلات لسه ما اتنقلش",
    "roles": "شوف الموديلات بالأمر: python3 manage.py wukala provider list",
    "remote-enable": "موافقة الـ API البعيد لسه ما اتنقلتش",
}


class Command(BaseCommand):
    help = "أوامر الشركة زي الأول: wukala <command>"

    def add_arguments(self, parser):
        parser.add_argument("subcommand", nargs="?", help="الأمر المطلوب")
        parser.add_argument("rest", nargs=argparse.REMAINDER, help="باقي الوسايط للأمر")

    def handle(self, *args, **opts):
        sub = (opts.get("subcommand") or "").strip()
        rest = list(opts.get("rest") or [])
        if sub in ("", "help", "--help", "-h"):
            self.stdout.write(self.help)
            self.stdout.write("الأوامر: " + ", ".join(sorted(COMMANDS)))
            return
        if sub in NOT_YET:
            raise CommandError(f"{sub}: {NOT_YET[sub]}")
        target = COMMANDS.get(sub)
        if target is None:
            raise CommandError(
                "أمر مش معروف: " + sub + " — المتاح: " + ", ".join(sorted(COMMANDS))
            )
        if sub == "show":
            # the original's `show <id>` is the list command's --show
            rest = ["--show"] + rest
        # hand the inner command our own streams, so output and errors land
        # where the caller pointed them
        call_command(target, *rest, stdout=self.stdout, stderr=self.stderr)
