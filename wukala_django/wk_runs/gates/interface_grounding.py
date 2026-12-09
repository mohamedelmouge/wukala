"""Every interface the design declares must exist in the code (05j).

Ported from the original pipeline (M69): De-Hallucinator (Eghbali & Pradel,
arXiv:2401.01701). The design's interface list is the project-specific API
reference, so the build is grounded in it locally: every `- name(...)` the
design declares must be defined in the code. Drift - a renamed or dropped
designed function - is what breaks the QA tests written against the design,
so it costs one targeted repair here instead. Zero model calls when the
interfaces match; a run is never blocked, whatever stays undefined is
recorded in 05j-interface-grounding.md.
"""
from __future__ import annotations

import re
from typing import List

from wk_core.parse import extract_files

IFACE_FILE = "05j-interface-grounding.md"

_IFACE_RE = re.compile(r"^\s*[-*]\s*`?([A-Za-z_][\w]*)\s*\(", re.MULTILINE)


def _on(config) -> bool:
    return bool(config.raw.get("pipeline", {}).get("interface_grounding", True))


def design_interfaces(design_text: str) -> List[str]:
    """Interface names the design declares, in first-appearance order (M69).
    Only bullet lines of the form `- name(...)` count: prose and endpoint
    lines (`- GET /path`) never match."""
    names: List[str] = []
    for n in _IFACE_RE.findall(design_text):
        if n not in names:
            names.append(n)
    return names


def undefined_interfaces(names: List[str], build_text: str) -> List[str]:
    """Declared interfaces the build never defines (M69). A def, class,
    function or plain assignment all count as a definition - the gate flags
    missing interfaces, not stylistic choices."""
    missing: List[str] = []
    for n in names:
        pat = re.compile(
            r"(?:def|class|function)\s+" + re.escape(n) + r"\b"
            + r"|\b" + re.escape(n) + r"\s*=\s*[^=]"
        )
        if not pat.search(build_text):
            missing.append(n)
    return missing


def gate(engine, run, stage, output, messages, model, temperature, ctx=None):
    if stage != "build" or not _on(engine.config):
        return output, model
    design = engine._artifact_text(run, "design")
    names = design_interfaces(design)
    if not names:
        return output, model
    missing = undefined_interfaces(names, output)
    repaired = False
    if missing:
        rev_msgs = messages + [
            {"role": "assistant", "content": output},
            {
                "role": "user",
                "content": (
                    "INTERFACE GROUNDING FAILED (interface "
                    "hallucination guard). The design declares these "
                    "interfaces but your code does not define them: "
                    + ", ".join(missing)
                    + ". Define them exactly as designed, with the "
                    "same names (if one exists under a different "
                    "name, rename it). Re-emit ALL files in full."
                ),
            },
        ]
        engine._activity(
            run,
            "تأسيس الواجهات: الكود مش بيعرّف "
            + ", ".join(missing)
            + " - المطور بيصلح",
        )
        text, model = engine._chat_with_fallback(
            run, "dev", model, rev_msgs, temperature
        )
        if text.strip() and extract_files(text):
            output = text
            repaired = True
            missing = undefined_interfaces(names, output)
    lines = [
        "# Interface grounding (De-Hallucinator, arXiv:2401.01701)",
        "",
    ]
    for n in names:
        lines.append(f"- {n}: {'defined' if n not in missing else 'MISSING'}")
    lines += [
        "",
        "Build repaired by the gate: " + ("yes" if repaired else "no"),
    ]
    engine._save_artifact(run, "build", IFACE_FILE, "\n".join(lines))
    if missing:
        engine._activity(
            run,
            "تأسيس الواجهات: لسه ناقص "
            + ", ".join(missing)
            + " بعد الإصلاح - مسجل في 05j ومكملين",
        )
    elif repaired:
        engine._activity(run, "تأسيس الواجهات: كل الواجهات متعرفة بعد الإصلاح")
    else:
        engine._activity(run, "تأسيس الواجهات: الكود مطابق للتصميم")
    return output, model


def register(gates: dict, hooks: dict, post_gates: dict) -> None:
    gates.setdefault("build", []).append(gate)
