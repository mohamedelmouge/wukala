"""Fresh-context design review (04d): the design read by an agent that never
saw the brief.

Why a second reviewer exists at all: the design is already debated by two
architects (04a), but both of them hold the brief, the sprint backlog and the
whole conversation. A reader that holds the context fills the document's gaps
from memory, so unstated assumptions look obvious and stay unstated. EGM
(google/elephant-goldfish-model) makes the review work by giving the reviewer
the DOCUMENT ONLY, in a fresh context.

This gate is that reader: one call, no brief, no backlog, no debate, no
earlier turns - just the design text, asked what a builder would have to
guess. Advisory: the run is never blocked and the findings are recorded in
04d-design-review.md for the person reading the deliverable.

`pipeline.design_review: false` opts out.
"""
from __future__ import annotations

import re

REVIEW_FILE = "04d-design-review.md"

# The review prompt has to fit a small local model's window with room for the
# answer; a design longer than this is reviewed truncated, and says so.
MAX_DESIGN_CHARS = 12000

FRESH_SYSTEM = (
    "You are a FRESH-EYES REVIEWER. You receive one document and nothing "
    "else: no project brief, no task description, no earlier conversation. "
    "That is deliberate - you must judge the document on what it actually "
    "says, because the person who builds from it will have exactly what you "
    "have.\n\n"
    "Read it and list what a builder would have to guess. Look for: "
    "unstated assumptions, terms used but never defined, requirements that "
    "could be read two ways, missing prerequisites, contradictions between "
    "sections, and anything the plan claims without saying how it is "
    "verified.\n\n"
    "Rules:\n"
    "- Do not invent requirements the document never implied.\n"
    "- Do not praise. No summary of the document.\n"
    "- Each finding on one numbered line: severity (blocker/major/minor), "
    "the exact place in the document, and the question the document must "
    "answer.\n"
    "- At most 12 findings, most important first.\n"
    "- If the document is clear enough to build from, reply with exactly: "
    "NO FINDINGS"
)

USER_TEMPLATE = (
    "Here is the document. You have no other context.\n\n"
    "--- BEGIN DOCUMENT ---\n{document}\n--- END DOCUMENT ---"
)


def _on(config) -> bool:
    raw = config.raw.get("pipeline") or {}
    return bool(raw.get("design_review", True))


def count_findings(text: str) -> int | None:
    """Numbered findings; 0 for NO FINDINGS, None when the answer is not
    numbered at all.

    A small local model often answers in prose. Reporting that as "no gaps"
    would turn a rambling review into a clean bill of health, so the count is
    None and the artifact keeps the text for the reader to judge.
    """
    if re.search(r"NO FINDINGS", text or "", re.I):
        return 0
    numbered = re.findall(r"^\s*\d+[.)]\s", text or "", re.MULTILINE)
    if numbered:
        return len(numbered)
    return None if (text or "").strip() else 0


def gate(engine, run, stage, output, messages, model, temperature, ctx=None):
    if stage != "design" or not _on(engine.config):
        return output, model
    design = (output or "").strip()
    if len(design) < 80:
        return output, model  # nothing to review

    truncated = len(design) > MAX_DESIGN_CHARS
    shown = design[:MAX_DESIGN_CHARS]
    msgs = [
        {"role": "system", "content": FRESH_SYSTEM},
        {"role": "user", "content": USER_TEMPLATE.format(document=shown)},
    ]
    findings, used = engine._chat_with_fallback(
        run, "reviewer", model, msgs, temperature
    )
    n = count_findings(findings)
    count_line = "unnumbered answer (see below)" if n is None else str(n)
    doc = (
        "# Fresh-context design review (04d)\n\n"
        "The reviewer saw the design document only: no brief, no sprint "
        "backlog, no design debate, no earlier conversation. Model: "
        f"{used}. Design characters: {len(design)}"
        + (" (reviewed truncated)" if truncated else "")
        + f". Findings: {count_line}.\n\n"
        "## Findings\n\n"
        + (findings or "").strip()
        + "\n"
    )
    engine._save_artifact(run, "design", REVIEW_FILE, doc)
    if n is None:
        engine._activity(
            run, "مراجعة التصميم بعيون جديدة: الإجابة من غير ترقيم - النص كامل في 04d"
        )
    elif n:
        engine._activity(
            run, f"مراجعة التصميم بعيون جديدة: {n} ملاحظات مسجلة في 04d"
        )
    else:
        engine._activity(run, "مراجعة التصميم بعيون جديدة: مفيش فجوات ظاهرة")
    return output, model


def register(gates: dict, hooks: dict, post_gates: dict) -> None:
    gates.setdefault("design", []).append(gate)
