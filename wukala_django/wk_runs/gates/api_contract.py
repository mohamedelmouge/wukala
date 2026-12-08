"""API contract block from the design (M49, ported M167).

When the project has a frontend team, the architect's ```contract block is
saved as 04b-api-contract.md so the frontend builds against the exact
endpoints the backend promised. No block: the activity log says the team
falls back to the code map, as the original did.
"""
from __future__ import annotations

from wk_core.parse import extract_contract

CONTRACT_FILE = "04b-api-contract.md"


def gate(engine, run, stage, output, messages, model, temperature, ctx=None):
    if stage != "design":
        return output, model
    if not getattr(run, "stack_frontend", ""):
        return output, model
    contract = extract_contract(output)
    if contract:
        engine._save_artifact(run, stage, CONTRACT_FILE, contract)
        engine._activity(run, "عقد الـ API اتكتب: 04b-api-contract.md")
    else:
        engine._activity(
            run,
            "المعماري ما كتبش عقد API - الفريق التاني هيشتغل من خريطة الكود",
        )
    return output, model


def register(gates: dict, hooks: dict, post_gates: dict) -> None:
    post_gates.setdefault("design", []).append(gate)
