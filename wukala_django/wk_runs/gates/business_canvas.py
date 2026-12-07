"""The business of the idea itself, written right after the technical
research (01a), with its investor case (01c) and its MoSCoW scope tags.

Ported from the original pipeline (M99-M117), unchanged in behaviour: the
canvas prompt, the MoSCoW tag prompt, the investor/riskiest-assumption
prompt, and the local "unsourced number" tagger that marks a figure the idea,
the client brief, the research note and the live market results never
mention. One model call, and a canvas that fails never sinks the run.
"""
from __future__ import annotations

import re
from typing import List, Tuple

from wk_core.llm import LLMError

CANVAS_FILE = "01a-business-canvas.md"
INVESTOR_FILE = "01c-investor-view.md"

UNSOURCED_TAG = "(تقدير غير مصدَّر)"
_AR_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")
_FIGURE_RE = re.compile(
    r"(?<![\w.])(\d[\d,\u066c.]*\d|\d)(\s?(?:%|٪|k\b|m\b|million|مليون|ألف|الف|جنيه|دولار|\$|EGP|USD))?",
    re.IGNORECASE,
)

MOSCOW_PROMPT = (
    "\n\nIn the نطاق الـ MVP section, start EVERY line with exactly one tag: "
    "[MUST], [SHOULD] or [COULD]. At most 5 lines may be [MUST]: the "
    "smallest set without which the product has no value."
)
_MOSCOW_RE = re.compile(r"\[\s*(MUST|SHOULD|COULD)\s*\]", re.I)

INVESTOR_PROMPT = (
    "\n\nThen add TWO more sections with EXACTLY these headings:\n"
    "## INVESTOR CASE: حجج مع وضد\n"
    "Three arguments FOR backing this idea and three AGAINST, each one "
    "sentence and specific to this idea, then a last line "
    "'Verdict: GO' or 'Verdict: PIVOT' or 'Verdict: STOP'.\n"
    "## RISKIEST ASSUMPTION: الفرضية الأخطر وتجربة التحقق\n"
    "The single assumption that, if wrong, kills the business, and ONE "
    "real-world commitment test for it (pre-order, deposit, signed letter "
    "of intent, or a paid pilot) with a number that counts as success. A "
    "survey or an imagined customer is not a valid test."
)
_INVESTOR_HEADS = ("## INVESTOR CASE", "## RISKIEST ASSUMPTION")


def _norm_figure(raw: str) -> str:
    return re.sub(r"[,\u066c]", "", raw.translate(_AR_DIGITS))


def flag_ungrounded_numbers(canvas: str, sources: str) -> Tuple[str, int]:
    """Tag figures in the canvas that no source mentions. Returns
    (new_text, count). Only 'figures' count: a number with a unit/percent
    sign, or 3+ digits that is not a year. Lines already tagged, and the
    investor/risk test numbers, are left alone."""
    known = set(re.findall(r"\d+(?:\.\d+)?", _norm_figure(sources or "")))
    flagged = 0
    out_lines = []
    for line in (canvas or "").splitlines():
        if UNSOURCED_TAG in line or line.lstrip().startswith("#"):
            out_lines.append(line)
            continue
        pieces: List[str] = []
        last = 0
        added_here = False
        for m in _FIGURE_RE.finditer(line):
            num = _norm_figure(m.group(1))
            unit = m.group(2)
            core = re.sub(r"\D", "", num)
            if re.fullmatch(r"(19|20)\d\d", num):
                continue
            if not unit and len(core) < 3:
                continue
            if num in known or num.rstrip("0").rstrip(".") in known:
                continue
            if added_here:
                continue
            pieces.append(line[last : m.end()])
            pieces.append(" " + UNSOURCED_TAG)
            last = m.end()
            flagged += 1
            added_here = True
        pieces.append(line[last:])
        out_lines.append("".join(pieces))
    text = "\n".join(out_lines)
    if canvas.endswith("\n"):
        text += "\n"
    return text, flagged


def moscow_counts(text: str) -> dict:
    counts = {"MUST": 0, "SHOULD": 0, "COULD": 0}
    for m in _MOSCOW_RE.finditer(text or ""):
        counts[m.group(1).upper()] += 1
    return counts


def extract_investor_view(canvas: str) -> str:
    """Pull the two investor sections out of a canvas ('' when absent)."""
    out: List[str] = []
    grab = False
    for line in (canvas or "").splitlines():
        if line.startswith("#"):
            grab = line.strip().upper().startswith(_INVESTOR_HEADS)
        if grab:
            out.append(line)
    text = "\n".join(out).strip()
    return text if len(text) > 40 else ""


def investor_verdict(text: str) -> str:
    m = re.search(r"Verdict:\s*(GO|PIVOT|STOP)", text or "", re.I)
    return m.group(1).upper() if m else ""


def _on(config, key: str) -> bool:
    return bool(config.raw.get("pipeline", {}).get(key, True))


def canvas_text(run) -> str:
    path = run.dir / CANVAS_FILE
    return path.read_text(encoding="utf-8").strip() if path.exists() else ""


def gate(engine, run, stage, output, messages, model, temperature, ctx=None):
    if stage != "research" or not _on(engine.config, "business_canvas"):
        return output, model
    from wk_teams.roles import ROLE_BY_KEY

    ctx = ctx or {}
    market_results, market_provider = ctx.get("market", ([], ""))
    role = ROLE_BY_KEY["researcher"]
    msgs = [
        {"role": "system", "content": role.system_prompt},
        {
            "role": "user",
            "content": (
                f"CLIENT IDEA:\n{run.idea}\n\nRESEARCH NOTE:\n"
                + output[:4000]
                + "\n\nWrite the BUSINESS MODEL CANVAS for this idea, in "
                "Arabic, as markdown with exactly these sections: "
                "شرائح العملاء، المشكلة، القيمة المقترحة، القنوات، "
                "نموذج الإيرادات، محركات التكلفة، المنافسون، نطاق الـ MVP. "
                "Be specific to THIS idea; no generic filler."
                + (MOSCOW_PROMPT if _on(engine.config, "moscow") else "")
                + (INVESTOR_PROMPT if _on(engine.config, "investor_view") else "")
            ),
        },
    ]
    if run.client:
        msgs.append({"role": "user", "content": "CLIENT PROFILE:\n" + run.client})
    grounded = bool(market_results)
    if grounded:
        from wk_core.market import format_market_for_prompt

        msgs.append(
            {
                "role": "user",
                "content": format_market_for_prompt(market_results, market_provider)
                + "\n\nGround the المنافسون (competitors) section in THESE live "
                "results: name the real competitors found above with what makes "
                "each one a threat. Do not invent competitors when real ones are "
                "listed here.",
            }
        )
    try:
        canvas, model = engine._chat_with_fallback(
            run, "researcher", model, msgs, temperature
        )
    except LLMError:
        engine._activity(run, "كانفس البيزنس: الموديل مردّش - الجولة مكملة من غيره")
        return output, model
    if not canvas.strip():
        return output, model
    if _on(engine.config, "number_grounding"):
        sources = "\n".join(
            [run.idea, run.client or "", output]
            + [
                f"{r.get('title', '')} {r.get('snippet', '')} {r.get('content', '')}"
                for r in (market_results or [])
                if isinstance(r, dict)
            ]
        )
        canvas, n_flagged = flag_ungrounded_numbers(canvas, sources)
        if n_flagged:
            engine._activity(
                run,
                f"الكانفس: {n_flagged} رقم مش موجود في الفكرة ولا البحث "
                "اتعلّم «تقدير غير مصدَّر»",
            )
    engine._save_artifact(run, "research", CANVAS_FILE, canvas)
    _lift_investor_view(engine, run, canvas)
    _audit_moscow(engine, run, canvas)
    if grounded:
        engine._activity(
            run,
            f"الباحث كتب كانفس البيزنس للفكرة (01a) - المنافسون من "
            f"{len(market_results)} نتائج بحث حقيقية",
        )
    else:
        engine._activity(run, "الباحث كتب كانفس البيزنس للفكرة (01a)")
    return output, model


def _audit_moscow(engine, run, canvas: str) -> None:
    if not _on(engine.config, "moscow"):
        return
    counts = moscow_counts(canvas)
    if not sum(counts.values()):
        engine._activity(run, "ترتيب نطاق الـ MVP: الموديل ما وسمش بنود بـ MUST/SHOULD/COULD")
        return
    engine._activity(
        run,
        "ترتيب نطاق الـ MVP (MoSCoW): "
        f"{counts['MUST']} MUST، {counts['SHOULD']} SHOULD، {counts['COULD']} COULD",
    )


def _lift_investor_view(engine, run, canvas: str) -> None:
    if not _on(engine.config, "investor_view"):
        return
    view = extract_investor_view(canvas)
    if not view:
        engine._activity(run, "رؤية المستثمر: الموديل ما كتبش الأقسام دي")
        return
    engine._save_artifact(run, "research", INVESTOR_FILE, view)
    verdict = investor_verdict(view)
    engine._activity(
        run, "رؤية المستثمر اتكتبت (01c)" + (f" - الحكم: {verdict}" if verdict else "")
    )


def register(gates: dict, hooks: dict, post_gates: dict) -> None:
    post_gates.setdefault("research", []).append(gate)
