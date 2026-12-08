"""Design traceability gate (04c): requirements traceability embedded at
generation time (ReqToCode, arXiv:2603.13999 - M66).

Every numbered backlog item must be traced in the design to a file or
interface, and the design is revised locally when it is not. Item numbers are
language-neutral, so the check works on Arabic and English plans alike, and
it is fully local: zero model calls when coverage is complete. Drift caught
here costs one revision; drift caught after the build costs a whole
build+review round. A run is never blocked: whatever stays missing is
recorded in 04c and the run goes on.

`pipeline.traceability: false` opts out.
"""
from __future__ import annotations

import re

from .qa_traceability import backlog_ids, _sprint_text

TRACE_FILE = "04c-traceability.md"


def _on(config) -> bool:
    raw = config.raw.get("pipeline") or {}
    return bool(raw.get("traceability", True))


def gate(engine, run, stage, output, messages, model, temperature, ctx=None):
    if stage != "design" or not _on(engine.config):
        return output, model
    ids = backlog_ids(_sprint_text(run))
    if not ids:
        return output, model
    cited = {"#" + n for n in re.findall(r"#(\d+)", output)}
    missing = [i for i in ids if i not in cited]
    revised = False
    if missing:
        rev_msgs = list(messages) + [
            {"role": "assistant", "content": output},
            {
                "role": "user",
                "content": (
                    "TRACEABILITY CHECK FAILED (requirements "
                    "traceability). Your design does not trace backlog "
                    "items " + ", ".join(missing) + " to any file or "
                    "interface. Extend the design so every backlog item "
                    "is delivered, and end with a TRACEABILITY section "
                    "mapping every #n item to the file or interface "
                    "that implements it. Keep everything else as is."
                ),
            },
        ]
        engine._activity(
            run,
            "بوابة التتبع: التصميم مش بيغطي " + ", ".join(missing) + " - المعماري بيراجع",
        )
        text, model = engine._chat_with_fallback(
            run, "architect", model, rev_msgs, temperature
        )
        if text.strip():
            output = text
            revised = True
            cited = {"#" + n for n in re.findall(r"#(\d+)", output)}
            missing = [i for i in ids if i not in cited]
    lines = ["# Requirements traceability (ReqToCode, arXiv:2603.13999)", ""]
    for i in ids:
        lines.append(f"- {i}: {'covered' if i in cited else 'MISSING'}")
    lines += ["", "Design revised by the gate: " + ("yes" if revised else "no")]
    engine._save_artifact(run, "design", TRACE_FILE, "\n".join(lines))
    if missing:
        engine._activity(
            run,
            "بوابة التتبع: لسه ناقص " + ", ".join(missing) + " بعد المراجعة - مسجل في 04c ومكملين",
        )
    elif revised:
        engine._activity(run, "بوابة التتبع: التصميم بيغطي كل العناصر بعد المراجعة")
    else:
        engine._activity(run, "بوابة التتبع: كل عناصر الباك لوج متغطية")
    return output, model


def register(gates: dict, hooks: dict, post_gates: dict) -> None:
    gates.setdefault("design", []).append(gate)
