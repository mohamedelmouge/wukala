"""python3 -m wukala.dj.manage syncruns - mirror runs/ into the DB."""
from __future__ import annotations

import os

from django.core.management.base import BaseCommand

from ...sync import sync_all


class Command(BaseCommand):
    help = (
        "Mirror the runs/ folder into the wukala database. The files "
        "stay canonical; this refreshes the admin/ORM view."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--runs-root",
            default=os.environ.get("WUKALA_RUNS_ROOT", "runs"),
            help="runs folder (default: WUKALA_RUNS_ROOT or ./runs)",
        )

    def handle(self, *args, **options):
        count = sync_all(options["runs_root"])
        self.stdout.write(f"synced {count} run(s) from {options['runs_root']}")
