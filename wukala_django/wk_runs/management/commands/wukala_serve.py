"""wukala_serve - migrate, make sure someone can log in, then serve.

    python3 manage.py wukala_serve            # 127.0.0.1:8000
    python3 manage.py wukala_serve --port 9000

Non-loopback hosts always require a login, whatever
WUKALA_DJ_REQUIRE_LOGIN says.
"""
from __future__ import annotations

import os

from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError

from wk_web.auth import ensure_first_user

LOOPBACK = ("127.0.0.1", "localhost", "::1")


class Command(BaseCommand):
    help = "شغّل واجهة وكالة"

    def add_arguments(self, parser):
        parser.add_argument("--host", default="127.0.0.1")
        parser.add_argument("--port", type=int, default=8000)
        parser.add_argument("--no-migrate", action="store_true")
        # the original's two flags: --django was already the default here,
        # --legacy selected the stdlib server this build replaces
        parser.add_argument("--django", action="store_true", help="الافتراضي أصلاً")
        parser.add_argument("--legacy", action="store_true", help="السيرفر القديم (مش متشحن)")

    def handle(self, *args, **opts):
        if opts.get("legacy"):
            raise CommandError(
                "serve --legacy: السيرفر القديم (stdlib) هو المرجع بس ومش متشحن في نسخة "
                "Django — الواجهة الجديدة هي الافتراضية، شيل --legacy."
            )

        from wk_runs.db import ensure_schema

        if ensure_schema():
            self.stdout.write("قاعدة البيانات كانت محتاجة ترحيل - عملت الترحيلات الأول")

        host = opts["host"]
        if host not in LOOPBACK and os.environ.get("WUKALA_DJ_REQUIRE_LOGIN") == "0":
            self.stderr.write(
                "تحذير: الواجهة مربوطة بعنوان غير loopback، فتسجيل الدخول شغال "
                "مهما كان WUKALA_DJ_REQUIRE_LOGIN=0."
            )
            os.environ["WUKALA_DJ_REQUIRE_LOGIN"] = "1"
        if not opts["no_migrate"]:
            call_command("migrate", verbosity=0)
        ensure_first_user(out=self.stdout.write)
        self.stdout.write(f"واجهة وكالة على http://{host}:{opts['port']}")
        call_command("runserver", f"{host}:{opts['port']}", use_reloader=False)
