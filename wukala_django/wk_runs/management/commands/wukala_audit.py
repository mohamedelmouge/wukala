"""wukala_audit - entry-point security audit of a delivered project.

    python3 manage.py wukala_audit <run_id>
    python3 manage.py wukala_audit --path ./some-project --out ./audit

Same flags and same output as `python3 -m wukala audit`: entry-point map,
deterministic per-door checks, an independent verifier, an optional
verify-only model pass (it can confirm or doubt a finding, never add one),
and .diff patches that are never applied automatically.
"""
from __future__ import annotations

from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from wk_core.config import load_config
from wk_runs import audit
from wk_runs.services import build_llm


class Command(BaseCommand):
    help = "افحص أمان مشروع مسلّم (نقاط الدخول، فحص لكل باب، تحقق مستقل)"

    def add_arguments(self, parser):
        parser.add_argument("run_id", nargs="?", help="افحص مجلد deliverable للتشغيلة دي")
        parser.add_argument("--path", help="افحص أي مجلد مشروع بدل التشغيلة")
        parser.add_argument("--out", help="مكان التقرير (افتراضي: مجلد التشغيلة أو ./wukala-audit)")
        parser.add_argument("--no-model", action="store_true", help="من غير مراجعة الموديل")
        parser.add_argument("--provider", choices=["openai", "mock"], default="openai")
        parser.add_argument("--config", dest="config_path", help="ملف الإعدادات")

    def handle(self, *args, **opts):
        runs_root = Path(settings.WUKALA_RUNS_DIR)
        if opts["path"]:
            root = Path(opts["path"])
            out_dir = Path(opts["out"]) if opts["out"] else Path("wukala-audit")
        elif opts["run_id"]:
            run_dir = runs_root / opts["run_id"]
            root = run_dir / "deliverable"
            out_dir = Path(opts["out"]) if opts["out"] else run_dir
        else:
            raise CommandError("لازم تديني run_id أو --path لمجلد المشروع")
        if not root.is_dir():
            raise CommandError(f"مش لاقي المجلد ده: {root}")
        llm = None
        model = ""
        if not opts["no_model"]:
            try:
                config = load_config(opts["config_path"] or settings.WUKALA_CONFIG or None)
                llm = build_llm(opts["provider"])
                model = config.model_for("reviewer")
            except Exception:  # noqa: BLE001 - no model is a degraded audit, not a failure
                llm = None
        result = audit.run_audit(root, llm=llm, model=model)
        if result.files_scanned == 0:
            raise CommandError("المجلد ده مفيهوش ملفات كود أقدر أفحصها.")
        report = audit.write_outputs(result, out_dir)
        self.stdout.write(audit.summary_line(result))
        if result.model_note:
            self.stdout.write(result.model_note)
        for f in result.findings[:8]:
            self.stdout.write(f"  {f.id} [{f.severity}] {f.path}:{f.line}  {f.title_ar}")
        self.stdout.write(f"التقرير: {report}")
