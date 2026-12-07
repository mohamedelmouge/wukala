"""Accessibility lint of the delivered HTML (08c). Report only.

Ported from the original pipeline (M118); the lint itself is wk_runs/a11y.py,
moved unchanged. No HTML means no file.
"""
from __future__ import annotations

from wk_runs.a11y import audit_deliverable

A11Y_FILE = "08c-a11y-audit.md"


def gate(engine, run, stage, output, messages, model, temperature, ctx=None):
    if stage != "delivery":
        return output, model
    if not bool(engine.config.raw.get("pipeline", {}).get("a11y_audit", True)):
        return output, model
    findings = audit_deliverable(run.dir / "deliverable")
    target = run.dir / A11Y_FILE
    if not findings:
        target.unlink(missing_ok=True)
        return output, model
    lines = ["# فحص إتاحة الواجهة (HTML)", ""]
    lines += [f"- {p}: {f}" for p, f in findings[:40]]
    target.write_text("\n".join(lines) + "\n", encoding="utf-8")
    engine._activity(run, f"فحص الإتاحة: {len(findings)} ملاحظة في واجهة HTML (08c)")
    return output, model


def register(gates: dict, hooks: dict, post_gates: dict) -> None:
    post_gates.setdefault("delivery", []).append(gate)
