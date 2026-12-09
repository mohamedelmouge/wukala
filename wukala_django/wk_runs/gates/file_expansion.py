"""Rewrite each substantial drafted file in its own focused call (05f).

Ported from the original pipeline (M59): skeleton-of-thought (Ning et al.,
arXiv:2307.15337). The draft build is the skeleton; every file of 30+ lines
(capped at 6) gets one dev call with that single file as its whole attention
budget, then the build output is reassembled. Short files stay as drafted.
Skipped for dev teams (each member already writes one file) and off with
`pipeline.file_expansion: false`.
"""
from __future__ import annotations

from typing import Dict, List

from wk_core.parse import extract_files

EXPANSION_FILE = "05f-file-expansion.md"
EXPANSION_MIN_LINES = 30
EXPANSION_MAX_FILES = 6


def _on(config) -> bool:
    if not config.raw.get("pipeline", {}).get("file_expansion", True):
        return False
    try:
        devs = int(config.raw.get("pipeline", {}).get("dev_count", 1))
    except (TypeError, ValueError):
        devs = 1
    return devs <= 1


def gate(engine, run, stage, output, messages, model, temperature, ctx=None):
    if stage != "build" or not _on(engine.config):
        return output, model
    files = extract_files(output)
    targets = [
        (path, body)
        for path, body in files
        if body.count("\n") + 1 >= EXPANSION_MIN_LINES
    ][:EXPANSION_MAX_FILES]
    if not targets:
        return output, model
    system = messages[0]["content"]
    context_msgs = [m for m in messages[1:]]
    bodies: Dict[str, str] = {}
    order: List[str] = []
    for path, body in files:
        if path not in bodies:
            order.append(path)
        bodies[path] = body
    expanded: List[str] = []
    for path, _draft in targets:
        msgs = [
            {"role": "system", "content": system},
            *context_msgs,
            {"role": "assistant", "content": output},
            {
                "role": "user",
                "content": (
                    f"FILE EXPANSION (skeleton-of-thought): `{path}` is "
                    "the largest, most error-prone part of your draft. "
                    "Rewrite its COMPLETE final version now: every "
                    "function finished, every import real, nothing "
                    "truncated or left as a TODO. Reply with exactly one "
                    f"```path:{path} code block and no other files."
                ),
            },
        ]
        text, model = engine._chat_with_fallback(run, "dev", model, msgs, temperature)
        for new_path, new_body in extract_files(text):
            if new_path == path:
                bodies[path] = new_body
                expanded.append(path)
                break
    if not expanded:
        return output, model
    rebuilt = (
        "Implementation expanded file by file (skeleton-of-thought, "
        "arXiv:2307.15337).\n\n"
        + "\n\n".join(f"```path:{p}\n{bodies[p]}```" for p in order)
    )
    engine._save_artifact(
        run,
        "build",
        EXPANSION_FILE,
        "# File expansion (skeleton-of-thought, arXiv:2307.15337)\n\n"
        "Expanded files: " + ", ".join(expanded),
    )
    engine._activity(
        run,
        f"توسيع الملفات: {len(expanded)} ملفات كبيرة اتكتبت لوحدها من "
        "الأول (skeleton-of-thought)",
    )
    return rebuilt, model


def register(gates: dict, hooks: dict, post_gates: dict) -> None:
    gates.setdefault("build", []).append(gate)
