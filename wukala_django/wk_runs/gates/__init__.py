"""Quality gates: small checks that run on a stage's output after the
model call and before the artifact is saved.

Each gate is a function

    gate(engine, run, stage_key, output, messages, model, temperature)
        -> (output, model)

registered per stage in engine.GATES. They are ported one batch at a
time from the original pipeline; PORTING.md lists which are in and which
are still missing. A gate that needs the model calls
engine._chat_with_fallback so it inherits the fallback chain and the
token accounting.
"""
from __future__ import annotations


def register_all(gates: dict) -> None:
    from . import report_gaps

    report_gaps.register(gates)
