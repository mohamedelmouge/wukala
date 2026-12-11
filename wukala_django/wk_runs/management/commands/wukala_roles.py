"""wukala_roles - every role and the model it uses.

    python3 manage.py wukala_roles

Same lines `python3 -m wukala roles` printed:
`<key> <title_ar> <title> model=<model>`.
"""
from __future__ import annotations

from django.conf import settings
from django.core.management.base import BaseCommand

from wk_core.config import load_config
from wk_teams.roles import ROLES


class Command(BaseCommand):
    help = "اعرض الأدوار والموديل اللي كل دور بيستخدمه"

    def add_arguments(self, parser):
        parser.add_argument("--config", dest="config_path", help="ملف الإعدادات")

    def handle(self, *args, **opts):
        config = load_config(opts["config_path"] or settings.WUKALA_CONFIG or None)
        for role in ROLES:
            model = config.model_for(role.key)
            self.stdout.write(
                f"{role.key:13s} {role.title_ar:14s} {role.title:15s} model={model}"
            )
