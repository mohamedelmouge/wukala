"""QA traceability gate (07a): requirements-based test generation
(Yang et al. survey, arXiv:2505.02015 - M70).

The sprint -> design -> build chain ends at the tests: the QA report carries
a TEST TRACEABILITY section mapping every backlog id to the test that covers
it, and this gate checks coverage locally (zero model calls when coverage is
complete). Missing coverage triggers one targeted QA revision instead of
shipping a PASS with an unverified story. A run is never blocked: whatever
stays untraced is recorded in 07a-qa-traceability.md.

`pipeline.traceability: false` opts out.
"""
from __future__ import annotations

import re
from typing import List

QA_TRACE_FILE = "07a-qa-traceability.md"
SPRINT_FILE = "03-sprint-backlog.md"


def backlog_ids(sprint_text: str) -> List[str]:
    """Tagged backlog ids ('#1', '#2', ...) in first-appearance order.

    The scrum master tags each story with a stable id; tags are
    language-neutral and never collide with numbered report sections, so the
    gate works on Arabic and English plans alike.
    """
    ids: List[str] = []
    for n in re.findall(r"#(\d+)", sprint_text or ""):
        tag = "#" + n
        if tag not in ids:
            ids.append(tag)
    return ids


def qa_trace_ids(qa_text: str) -> List[str]:
    """Backlog ids cited in the QA's TEST TRACEABILITY section, in
    first-appearance order. Only ids between the section marker and the
    Verdict line count."""
    marker = re.search(r"TEST TRACEABILITY", qa_text or "", re.IGNORECASE)
    if not marker:
        return []
    section = qa_text[marker.end():]
    verdict = re.search(r"^Verdict:", section, re.MULTILINE)
    if verdict:
        section = section[: verdict.start()]
    ids: List[str] = []
    for n in re.findall(r"#(\d+)", section):
        tag = "#" + n
        if tag not in ids:
            ids.append(tag)
    return ids


def _on(config) -> bool:
    raw = config.raw.get("pipeline") or {}
    return bool(raw.get("traceability", True))


def _sprint_text(run) -> str:
    path = run.dir / SPRINT_FILE
    try:
        return path.read_text(encoding="utf-8", errors="replace") if path.is_file() else ""
    except OSError:
        return ""


def gate(engine, run, stage, output, messages, model, temperature, ctx=None):
    if stage != "qa" or not _on(engine.config):
        return output, model
    ids = backlog_ids(_sprint_text(run))
    if not ids:
        return output, model
    cited = set(qa_trace_ids(output))
    missing = [i for i in ids if i not in cited]
    revised = False
    if missing:
        rev_msgs = list(messages) + [
            {"role": "assistant", "content": output},
            {
                "role": "user",
                "content": (
                    "QA TRACEABILITY GATE FAILED (requirements-based "
                    "test coverage). Your tests do not trace backlog "
                    "items "
                    + ", ".join(missing)
                    + ". Add the missing tests (at least one per "
                    "uncovered item), then the criteria assessment, "
                    "then a TEST TRACEABILITY section mapping every "
                    "#n to its test, and keep the final Verdict "
                    "line."
                ),
            },
        ]
        engine._activity(
            run,
            "بوابة تتبع الاختبارات: الاختبارات مش بتغطي "
            + ", ".join(missing)
            + " - الجودة بتراجع",
        )
        text, model = engine._chat_with_fallback(
            run, "qa", model, rev_msgs, temperature
        )
        if text.strip():
            output = text
            revised = True
            cited = set(qa_trace_ids(output))
            missing = [i for i in ids if i not in cited]
    lines = [
        "# Test traceability (requirements-based test generation, "
        "arXiv:2505.02015)",
        "",
    ]
    for i in ids:
        lines.append(f"- {i}: {'covered' if i in cited else 'MISSING'}")
    lines += ["", "QA revised by the gate: " + ("yes" if revised else "no")]
    engine._save_artifact(run, "qa", QA_TRACE_FILE, "\n".join(lines))
    if missing:
        engine._activity(
            run,
            "بوابة تتبع الاختبارات: لسه ناقص "
            + ", ".join(missing)
            + " بعد المراجعة - مسجل في 07a ومكملين",
        )
    elif revised:
        engine._activity(
            run, "بوابة تتبع الاختبارات: الاختبارات بتغطي كل العناصر بعد المراجعة"
        )
    else:
        engine._activity(run, "بوابة تتبع الاختبارات: كل عناصر الباك لوج متختبرة")
    return output, model


def register(gates: dict, hooks: dict, post_gates: dict) -> None:
    gates.setdefault("qa", []).append(gate)
