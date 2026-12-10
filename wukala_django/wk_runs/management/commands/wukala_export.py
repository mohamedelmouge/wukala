"""wukala_export - zip a whole run folder, like `python3 -m wukala export`.

    python3 manage.py wukala_export 20261207-120000-ab12cd
    python3 manage.py wukala_export 20261207-120000-ab12cd --out custom.zip
"""
from __future__ import annotations

import zipfile
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from wk_runs.models import Run

SKIP_PARTS = {"__pycache__", ".pytest_cache"}


class Command(BaseCommand):
    help = "اعمل zip لمجلد تشغيلة كامل"

    def add_arguments(self, parser):
        parser.add_argument("run_id")
        parser.add_argument("--out", help="اسم الملف (الافتراضي wukala-export-<id>.zip)")

    def handle(self, *args, **opts):
        from wk_runs.db import ensure_schema

        if ensure_schema():
            self.stdout.write("قاعدة البيانات كانت محتاجة ترحيل - عملت الترحيلات الأول")

        run = Run.objects.filter(run_id=opts["run_id"]).first()
        if run is None:
            raise CommandError(f"no run named {opts['run_id']}")
        run_dir = run.dir
        if not run_dir.exists():
            raise CommandError(f"no run named {opts['run_id']}")
        out = Path(opts["out"] or f"wukala-export-{run.run_id}.zip")
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
            for path in sorted(run_dir.rglob("*")):
                if (
                    path.is_file()
                    and not path.is_symlink()
                    and not (SKIP_PARTS & set(path.parts))
                ):
                    zf.write(path, f"{run.run_id}/{path.relative_to(run_dir).as_posix()}")
        self.stdout.write(f"wrote {out}")
