"""Metamorphic tests for generated code (M107, Wang & Zhu, arXiv:2406.06864).

Example-based oracles are exactly what LLM code fools; relations between
inputs and outputs hold whatever the implementation. Zero extra calls: an
instruction on the QA prompt plus a deterministic audit of the
'# METAMORPHIC' markers the QA wrote.

Honest reporting either way - a small model that writes none is told on.
`pipeline.metamorphic_tests: false` turns both halves off.
"""
from __future__ import annotations

QA_INSTRUCTION = (
    " Besides example-based tests, write METAMORPHIC tests: assertions about "
    "relations that must hold between the program's inputs and outputs "
    "WHATEVER the implementation - idempotence, inverse operations, "
    "permutation invariance, monotonicity - derived from the requirements, "
    "not from the code you see. Mark each such test with a '# METAMORPHIC' "
    "comment line so it is auditable."
)

MARKER = "# METAMORPHIC"


def metamorphic_on(config) -> bool:
    return bool(config.raw.get("pipeline", {}).get("metamorphic_tests", True))


def hook(engine, run, stage, messages, ctx):
    if stage != "qa" or not metamorphic_on(engine.config):
        return
    messages[0]["content"] += QA_INSTRUCTION


def gate(engine, run, stage, output, messages, model, temperature, ctx=None):
    if stage != "qa" or not metamorphic_on(engine.config):
        return output, model
    count = output.count(MARKER)
    if count:
        engine._activity(
            run, f"اختبارات العلاقات (ميتامورفيك): {count} اختبار في نتيجة الـ QA"
        )
    else:
        engine._activity(
            run, "الـ QA ما كتبش اختبارات علاقات (ميتامورفيك) - مسجّل للشفافية"
        )
    return output, model


def register(gates: dict, hooks: dict, post_gates: dict) -> None:
    hooks.setdefault("qa", []).append(hook)
    gates.setdefault("qa", []).append(gate)
