"""Cross-run agency memory: retrieval into the early stages (M46) and the
distilled memory card at the end of a run (M58).

Retrieval-augmented generation over the agency's own history (Lewis et al.,
arXiv:2005.11401): the researcher, product owner, scrum master, architect and
dev start with passages retrieved from past runs' artifacts, so the agency
remembers what it already decided and built for similar ideas. The build
stage retrieves by technical content (idea + stack + design) so an earlier
mistake is in the prompt before the model repeats it (Voyager's skill
library, Fan et al., arXiv:2305.16291 - M65).

Each completed run is distilled once into a structured memory card
(09-memory-card.md) and later runs read those dense summaries before raw
passages (GraphRAG-style global summarization, Edge et al.,
arXiv:2404.16130 - M58). A failed card call never breaks a finished run.

Switches: `pipeline.run_memory` (retrieval) and `pipeline.memory_cards`
(the card), both on by default.
"""
from __future__ import annotations

from typing import List

from wk_core.llm import LLMError, Message
from wk_teams.roles import ROLE_BY_KEY
from wk_runs.runmem import build_memory_context

CARD_FILE = "09-memory-card.md"
MEMORY_STAGES = ("research", "product", "sprint", "design", "build")

STAGE_ARTIFACTS = {
    "product": "02-product.md",
    "design": "04-design.md",
    "review": "06-review.md",
    "report": "09-client-report-ar.md",
}

STAGE_TITLES_AR = {
    "research": "البحث",
    "product": "قصص المستخدم",
    "sprint": "خطة السبرينت",
    "design": "التصميم",
    "build": "البرمجة",
}


def _pipeline_flag(config, key: str) -> bool:
    raw = config.raw.get("pipeline") or {}
    return bool(raw.get(key, True))


def _artifact_text(run, stage: str) -> str:
    name = STAGE_ARTIFACTS.get(stage)
    if not name:
        return ""
    path = run.dir / name
    try:
        return path.read_text(encoding="utf-8", errors="replace") if path.is_file() else ""
    except OSError:
        return ""


def hook(engine, run, stage, messages, ctx) -> None:
    """Append retrieved passages from past runs to this stage's prompt."""
    if stage not in MEMORY_STAGES or not _pipeline_flag(engine.config, "run_memory"):
        return
    query = (run.idea or "") + "\n" + (getattr(run, "client", "") or "")
    if stage == "build":
        # the dev learns from past builds too: retrieve by technical content
        query += "\n" + (run.stack or "") + "\n" + _artifact_text(run, "design")[:600]
    memory = build_memory_context(
        engine.runs_root, query, exclude_run_id=getattr(run, "run_id", None)
    )
    if not memory:
        return
    messages.append({"role": "user", "content": memory})
    engine._activity(
        run,
        "ذاكرة الوكالة: استرجعت مقتطفات من تشغيلات سابقة لمرحلة "
        f"{STAGE_TITLES_AR.get(stage, stage)}",
    )


def write_card(engine, run) -> None:
    """Distill the finished run into 09-memory-card.md (M58)."""
    if not _pipeline_flag(engine.config, "memory_cards"):
        return
    role = ROLE_BY_KEY["reporter"]
    digest_parts = [f"CLIENT IDEA:\n{run.idea}"]
    if run.stack:
        digest_parts.append(f"STACK: {run.stack}")
    for stage in ("product", "design", "review", "report"):
        text = _artifact_text(run, stage)
        if text:
            digest_parts.append(f"{stage.upper()}:\n{text[:1800]}")
    messages: List[Message] = [
        {"role": "system", "content": role.system_prompt},
        {"role": "user", "content": "\n\n".join(digest_parts)},
        {
            "role": "user",
            "content": (
                "Write the MEMORY CARD for this completed run - a dense "
                "summary a future team retrieves before starting similar "
                "work. Exactly this shape:\n"
                "IDEA: one line\n"
                "STACK: one line\n"
                "KEY DECISIONS: 3-5 bullets\n"
                "WHAT FAILED: bullets, or 'nothing'\n"
                "OUTCOME: one line\n"
                "Be specific: real technology names, real mistakes."
            ),
        },
    ]
    try:
        card, _ = engine._chat_with_fallback(
            run,
            "reporter",
            engine.config.model_for("reporter"),
            messages,
            engine.config.temperature_for("reporter"),
        )
    except LLMError:
        engine._activity(
            run,
            "بطاقة الذاكرة: النداء فشل - اتخطّيت من غير تأثير على التشغيلة",
        )
        return
    (run.dir / CARD_FILE).write_text(
        "# Memory card (GraphRAG-style distillation, arXiv:2404.16130)\n\n" + card,
        encoding="utf-8",
    )
    engine._activity(
        run,
        "بطاقة ذاكرة التشغيلة اتكتبت (memory card) - التشغيلات الجاية هتسترجعها",
    )


def register(gates: dict, hooks: dict, post_gates: dict) -> None:
    for stage in MEMORY_STAGES:
        hooks.setdefault(stage, []).append(hook)
