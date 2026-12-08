"""Requirements-to-code traceability gate (05h) on the build (self-reflective
consistency verification over requirement-to-code links, in the spirit of
R2Code's SRCV, arXiv:2604.22432 - M67).

The design gate proves the plan covers the backlog; this one proves the code
does, which is where a small model drops a story most. The dev ends every
build with a BUILD TRACEABILITY section mapping each file to the backlog ids
it implements; only ids inside that section count, so a stray '#3' in a code
comment cannot fake coverage. Fully local: zero model calls when every item
is traced, one targeted revision when drift is found. A run is never
blocked: whatever stays missing is recorded in 05h-build-traceability.md.

`pipeline.traceability: false` opts out.
"""
from __future__ import annotations

import re
from typing import List

from .qa_traceability import backlog_ids, _sprint_text

BUILD_TRACE_FILE = "05h-build-traceability.md"


def build_trace_ids(build_text: str) -> List[str]:
    """Backlog ids cited in the build's BUILD TRACEABILITY section, in
    first-appearance order. An empty list (section absent) is treated as
    drift and earns one targeted revision."""
    marker = re.search(r"BUILD TRACEABILITY", build_text or "", re.IGNORECASE)
    if not marker:
        return []
    ids: List[str] = []
    for n in re.findall(r"#(\d+)", build_text[marker.end():]):
        tag = "#" + n
        if tag not in ids:
            ids.append(tag)
    return ids


def _on(config) -> bool:
    raw = config.raw.get("pipeline") or {}
    return bool(raw.get("traceability", True))


def gate(engine, run, stage, output, messages, model, temperature, ctx=None):
    if stage != "build" or not _on(engine.config):
        return output, model
    ids = backlog_ids(_sprint_text(run))
    if not ids:
        return output, model
    cited = set(build_trace_ids(output))
    missing = [i for i in ids if i not in cited]
    revised = False
    if missing:
        rev_msgs = list(messages) + [
            {"role": "assistant", "content": output},
            {
                "role": "user",
                "content": (
                    "BUILD TRACEABILITY GATE FAILED "
                    "(requirements-to-code traceability). Your build "
                    "does not trace backlog items "
                    + ", ".join(missing)
                    + " to any file. Implement the missing items (if "
                    "one is already implemented, trace it in the "
                    "map), re-emit ALL files in full, and end with a "
                    "BUILD TRACEABILITY section mapping every file "
                    "to the #n backlog items it implements."
                ),
            },
        ]
        engine._activity(
            run,
            "بوابة تتبع البناء: الكود مش بيغطي " + ", ".join(missing) + " - المطور بيراجع",
        )
        text, model = engine._chat_with_fallback(run, "dev", model, rev_msgs, temperature)
        if text.strip():
            output = text
            revised = True
            cited = set(build_trace_ids(output))
            missing = [i for i in ids if i not in cited]
    lines = ["# Requirements-to-code traceability (R2Code, arXiv:2604.22432)", ""]
    for i in ids:
        lines.append(f"- {i}: {'covered' if i in cited else 'MISSING'}")
    lines += ["", "Build revised by the gate: " + ("yes" if revised else "no")]
    engine._save_artifact(run, "build", BUILD_TRACE_FILE, "\n".join(lines))
    if missing:
        engine._activity(
            run,
            "بوابة تتبع البناء: لسه ناقص " + ", ".join(missing) + " بعد المراجعة - مسجل في 05h ومكملين",
        )
    elif revised:
        engine._activity(run, "بوابة تتبع البناء: الكود بيغطي كل العناصر بعد المراجعة")
    else:
        engine._activity(run, "بوابة تتبع البناء: كل عناصر الباك لوج متنفذة")
    return output, model


def register(gates: dict, hooks: dict, post_gates: dict) -> None:
    gates.setdefault("build", []).append(gate)
