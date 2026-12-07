"""Requirement clarification (M108, ClarifyGPT - arXiv:2310.10996).

Ambiguous requirements make a model guess silently. The pipeline is
non-interactive, so the researcher names each ambiguity and the
assumption it took, in a fixed section, and the section is lifted into
its own artifact (01b) so the client can overrule a guess. Zero extra
model calls.

Paper: arXiv:2310.10996 (ClarifyGPT). Method reused: only the idea of
asking for the ambiguity list, not its interactive loop.
"""
from __future__ import annotations

import re

ASSUMPTIONS_FILE = "01b-open-questions.md"


def clarify_on(config) -> bool:
    return bool(config.raw.get("pipeline", {}).get("clarify", True))


def hook(engine, run, stage, messages, ctx):
    if stage != "research" or not clarify_on(engine.config):
        return
    messages[0]["content"] += (
        " Also end your note with a section under the exact heading "
        "'## OPEN QUESTIONS AND ASSUMPTIONS': list each ambiguity in "
        "the client idea as a question (for example: which users, "
        "which platform, what is out of scope) and, for each, the "
        "assumption you took so the team can proceed."
    )


def gate(engine, run, stage, output, messages, model, temperature, ctx=None):
    if stage != "research" or not clarify_on(engine.config):
        return output, model
    m = re.search(
        r"^## OPEN QUESTIONS AND ASSUMPTIONS\s*\n(.+?)(?:\n## |\Z)", output, re.M | re.S
    )
    if not m or not m.group(1).strip():
        engine._activity(
            run, "الباحث ما كتبش الأسئلة المفتوحة والافتراضات - الجولة مكملة"
        )
        return output, model
    body = "## OPEN QUESTIONS AND ASSUMPTIONS\n" + m.group(1).strip() + "\n"
    engine._save_artifact(run, "research", ASSUMPTIONS_FILE, body)
    engine._activity(
        run, "الأسئلة المفتوحة والافتراضات اتسجلت (01b) - راجعها لو فيها غلط"
    )
    return output, model


def register(gates: dict, hooks: dict, post_gates: dict) -> None:
    hooks.setdefault("research", []).append(hook)
    gates.setdefault("research", []).append(gate)
