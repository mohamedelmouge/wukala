"""parity - run the same idea through the original engine and this one and
compare the results.

    python3 manage.py parity "فكرة العميل"

This is the proof behind "نفس الادوات و نفس كل حاجه": not an assertion
that the rebuild behaves the same, but two runs of the same idea (mock
model, no network) whose stages, statuses and artifact files are
compared side by side.

The original engine is imported from the repository root (the folder
that holds `wukala/`); nothing in it is modified. Both runs use a
temporary folder and are thrown away unless --keep is given.

Both engines run with live literature/web search switched off by default
so the comparison is about the pipeline, not about what the internet
returned this minute; --live compares with the network on (the two runs
then search independently, so the sources sections may differ).

Exit code 0 only when every core artifact exists in both runs with the
same content and every stage ended in the same state.
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from wk_core.config import load_config
from wk_core.llm import MockLLM
from wk_runs.engine import ARTIFACT_NAMES, BUILD_ARTIFACT, STAGES, Pipeline

_LIVE = False

CORE_ARTIFACTS = [
    "01-research.md",
    "02-product.md",
    "03-sprint-backlog.md",
    "04-design.md",
    BUILD_ARTIFACT,
    "06-review.md",
    "07-qa.md",
    "08-test-results.txt",
    "09-client-report-ar.md",
    "deliverable/README.md",
]


def _old_root() -> Path:
    """The repository root that holds the original `wukala` package."""
    for parent in Path(__file__).resolve().parents:
        if (parent / "wukala" / "pipeline.py").exists():
            return parent
    raise CommandError(
        "مش لاقي الكود الأصلي (مجلد wukala) جنب المشروع - شغّل الأمر من مستودع wukala."
    )


def run_old_engine(idea: str, runs_root: Path) -> dict:
    root = _old_root()
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    import wukala.pipeline as old_pipeline  # noqa: PLC0415
    from wukala.config import Config  # noqa: PLC0415
    from wukala.llm import MockLLM as OldMock  # noqa: PLC0415

    # the comparison is about the pipeline, not the internet: same
    # stand-in the test-suite uses
    old_pipeline.search_literature = lambda query, limit=5: ([], "")
    old_pipeline.search_web = lambda query, limit=5: ([], "")
    pipe = old_pipeline.Pipeline(Config(), OldMock(), runs_root=runs_root)
    state = pipe.start(idea)
    return {
        "run_dir": Path(state.dir),
        "status": state.status,
        "stages": {k: rec.status for k, rec in state.stages.items()},
    }


def run_new_engine(idea: str, runs_root: Path) -> dict:
    from wk_runs.gates import research_sources

    if not _LIVE:
        research_sources.search_literature = lambda query, limit=5: ([], "")
        research_sources.search_web = lambda query, limit=5: ([], "")
    pipe = Pipeline(load_config(settings.WUKALA_CONFIG or None), MockLLM(), runs_root=runs_root)
    run = pipe.start(idea)
    return {
        "run_dir": run.dir,
        "status": run.status,
        "stages": {s.key: s.status for s in run.stages.all()},
    }


def _files(run_dir: Path) -> dict:
    out = {}
    for path in sorted(run_dir.rglob("*")):
        if not path.is_file():
            continue
        rel = str(path.relative_to(run_dir))
        if rel in ("state.json", "10-live.json") or rel.startswith("snapshots/"):
            continue
        out[rel] = path
    return out


class Command(BaseCommand):
    help = "قارن نتيجة المحرك الأصلي والمحرك الجديد على نفس الفكرة"

    def add_arguments(self, parser):
        parser.add_argument("idea", help="فكرة العميل")
        parser.add_argument("--keep", action="store_true", help="سيب مجلدات التشغيل للمراجعة")
        parser.add_argument(
            "--live", action="store_true", help="خلي بحث المصادر والسوق شغال (مقارنة غير حتمية)"
        )

    def handle(self, *args, **opts):
        from wk_runs.db import ensure_schema

        if ensure_schema():
            self.stdout.write("قاعدة البيانات كانت محتاجة ترحيل - عملت الترحيلات الأول")

        global _LIVE
        _LIVE = bool(opts.get("live"))
        idea = opts["idea"]
        base = Path(tempfile.mkdtemp(prefix="wukala-parity-"))
        old_root = base / "old"
        new_root = base / "new"
        old_root.mkdir()
        new_root.mkdir()
        self.stdout.write(f"تشغيلة بالمحرك الأصلي... ({old_root})")
        old = run_old_engine(idea, old_root)
        self.stdout.write(f"تشغيلة بالمحرك الجديد... ({new_root})")
        new = run_new_engine(idea, new_root)

        ok = True
        self.stdout.write("\nالمراحل:")
        for key, _role in STAGES:
            a = old["stages"].get(key, "-")
            b = new["stages"].get(key, "-")
            mark = "=" if a == b else "!"
            if a != b:
                ok = False
            self.stdout.write(f"  {mark} {key:<9} {a:<8} {b}")

        old_files = _files(old["run_dir"])
        new_files = _files(new["run_dir"])
        self.stdout.write("\nملفات التسليم الأساسية:")
        for name in CORE_ARTIFACTS:
            a = old_files.get(name)
            b = new_files.get(name)
            if a is None or b is None:
                ok = False
                self.stdout.write(
                    f"  ! {name:<26} {'موجود' if a else 'ناقص':<8} {'موجود' if b else 'ناقص'}"
                )
                continue
            same = a.read_text(encoding="utf-8", errors="replace") == b.read_text(
                encoding="utf-8", errors="replace"
            )
            if not same:
                ok = False
            self.stdout.write(f"  {'=' if same else '!'} {name:<26} {'مطابق' if same else 'مختلف'}")

        extra_old = sorted(set(old_files) - set(new_files))
        extra_new = sorted(set(new_files) - set(old_files))
        if extra_old:
            self.stdout.write("\nملفات في المحرك الأصلي لسه مش متـبورتة (بوابات إضافية):")
            for name in extra_old:
                self.stdout.write(f"  - {name}")
        if extra_new:
            self.stdout.write("\nملفات في المحرك الجديد بس:")
            for name in extra_new:
                self.stdout.write(f"  + {name}")
        self.stdout.write("\n" + ("مطابق للملفات الأساسية" if ok else "فيه فرق - شوف فوق"))
        if not opts["keep"]:
            import shutil

            shutil.rmtree(base, ignore_errors=True)
        else:
            self.stdout.write(f"مجلدات التشغيل: {base}")
        if not ok:
            raise CommandError("النسختين مش متطابقتين لسه")
