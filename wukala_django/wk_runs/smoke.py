"""Real end-to-end smoke check (M60): one tiny idea through the whole
agency against the user's real model server, with per-stage timings.

This is the proof the tool works on THIS machine, not in tests: it talks
to the configured OpenAI-compatible endpoint (Ollama by default), runs the
full scrum pipeline once, and prints what every stage cost in seconds and
tokens. Honest about what it needs: a reachable server and a pulled model
(`python3 -m wukala setup` installs and pulls). It never executes the
generated code - the security posture applies here too.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Callable, List, Optional, Tuple

from wk_core.config import Config
from wk_core.llm import LLMError, OpenAICompatibleClient
from .engine import STAGE_TITLES_AR, STAGES, Pipeline

# one small idea, small enough for a CPU-only 1.5b model to finish
SMOKE_IDEA = (
    "أداة سطر أوامر بايثون بسيطة لتتبع مصاريف اليوم: "
    "إضافة مصروف بمبلغ ووصف، عرض القائمة، وطباعة الإجمالي"
)

# the quality extras --fast switches off, with what each costs per run
FAST_FLAGS = {
    "design_debate": False,       # 5 architect calls -> 1
    "review_verification": False, # CoVe draft+plan+answers off
    "verdict_votes": 1,           # 3 verdict samples -> 1
    "self_refine": False,         # 2 dev calls off
    "file_expansion": False,      # up to 6 dev calls off
    "task_decomposition": False,  # 1 scrum-master call off
    "memory_cards": False,        # 1 reporter call off
    "targeted_verification": False,  # 1-2 dev calls off
    "traceability": False,        # design+build+qa coverage checks + possible revisions off
    "dependency_check": False,     # package-hallucination guard + possible repair off
    "interface_grounding": False,    # design-interface grounding check + possible repair off
    "readme_check": False,           # README/deliverable consistency check + possible repair off
    "security_steering": False,      # static-analysis security steering + possible repair off
}


def _endpoint_check(client: OpenAICompatibleClient) -> Tuple[bool, List[str]]:
    try:
        return True, client.list_models()
    except LLMError:
        return False, []
    except (OSError, ValueError, AttributeError):
        # M160: only LLMError was caught, so a wrong port that answers with
        # HTML (JSONDecodeError), a dropped connection (OSError) or a reply
        # that is not the expected object (AttributeError) killed the smoke
        # check with a traceback instead of printing the fix.
        return False, []


def run_smoke(
    config: Config,
    llm=None,
    idea: str = SMOKE_IDEA,
    fast: bool = False,
    runs_root: Path = Path("runs"),
    out: Callable[[str], None] = print,
) -> int:
    """Run the smoke check; return 0 on PASS, 1 on a failed run, 2 when the
    model server is unreachable (with the fix printed, in Arabic)."""
    out("فحص وكالة الحقيقي (smoke) - تشغيلة كاملة على الموديل بتاعك")
    out(f"الخادم: {config.base_url}")

    if llm is None:
        client = OpenAICompatibleClient(
            config.base_url, api_key=config.api_key, timeout=15
        )
        ok, models = _endpoint_check(client)
        if not ok:
            out("")
            out(f"مش قادر أوصل للخادم على {config.base_url}")
            out("الفحص محتاج: Ollama شغّال والموديل متنزّل. التصليح:")
            out("  1. ثبّت Ollama لو مش متسطب: https://ollama.com/download")
            out("  2. شغّله: ollama serve")
            out("  3. نزّل الموديلات وجهّز كل حاجة: python3 -m wukala setup")
            out("أو لو الخادم على عنوان تاني، عدّل endpoint.base_url في wukala.config.json")
            return 2
        default_model = config.model_for("dev")
        if models and default_model not in models:
            out(f"تحذير: الموديل {default_model} مش متنزّل - نزّله: ollama pull {default_model}")
        llm = OpenAICompatibleClient(
            config.base_url, api_key=config.api_key, timeout=config.request_timeout
        )

    if fast:
        config.raw.setdefault("pipeline", {}).update(FAST_FLAGS)
        out("وضع --fast: المزايا الإضافية مقفولة للفحص السريع (نقاش التصميم، "
            "تحقق المراجعة، تصويت الحكم، المراجعة الذاتية، توسيع الملفات، "
            "تقسيم المهام، بطاقة الذاكرة، أسئلة التحقق الموجهة، بوابة التتبع)")

    out(f"الفكرة: {idea}")
    out("الكود المتولّد مش بيتشغّل أثناء الفحص (الأمان الافتراضي).")
    out("")
    out("بتشتغل... (على موديل 1.5b من غير GPU ممكن تاخد دقائق)")
    out("")

    started = time.time()
    pipe = Pipeline(config, llm, runs_root=runs_root)
    try:
        state = pipe.start(idea)
    except LLMError as exc:
        out(f"الفحص فشل: الموديل سيرفر رمى خطأ - {exc}")
        return 1
    total = time.time() - started

    out(f"{'المرحلة':16s}  {'الوقت':>8s}  {'توكنز داخل':>10s}  {'توكنز خارج':>10s}")
    out("-" * 52)
    stages = state.stage_map
    for stage, _role in STAGES:
        rec = stages.get(stage)
        if rec is None or not rec.started_at:
            continue
        dur = ((rec.finished_at or rec.started_at) - rec.started_at).total_seconds()
        out(
            f"{STAGE_TITLES_AR[stage]:16s}  {dur:7.1f}ث  "
            f"{rec.tokens_prompt:10d}  {rec.tokens_completion:10d}"
        )
    out("-" * 52)
    out(f"الوقت الإجمالي: {total:.1f} ثانية")

    deliv = state.dir / "deliverable"
    n_files = sum(1 for p in deliv.rglob("*") if p.is_file()) if deliv.is_dir() else 0
    out(f"مجلد التشغيلة: {state.dir}")

    if state.status == "done" and n_files > 0:
        out(f"النتيجة: PASS ✅ - الوكالة بنت وراجعت وسلّمت مشروع ({n_files} ملفات)")
        return 0
    out(f"النتيجة: FAIL ❌ - حالة التشغيلة: {state.status}، ملفات مسلّمة: {n_files}")
    out("بص في 00-activity.log جوّه مجلد التشغيلة عشان تعرف وقفت فين.")
    return 1
