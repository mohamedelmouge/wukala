"""API contract block from the design (M49, ported M167).

When the project has a frontend team, the architect's ```contract block is
saved as 04b-api-contract.md so the frontend builds against the exact
endpoints the backend promised. No block: the activity log says the team
falls back to the code map, as the original did.
"""
from __future__ import annotations

from wk_core.parse import extract_contract

CONTRACT_FILE = "04b-api-contract.md"


def instruct(engine, run, stage, messages, ctx=None):
    """Design-stage prompt: the architect must end with the contract block.

    Ported from the original pipeline's design instruction; without it the
    architect has no reason to write a ```contract block and the frontend
    team builds against nothing.
    """
    if stage != "design" or not getattr(run, "stack_frontend", ""):
        return
    label = engine._second_team_label(run)
    messages.append(
        {
            "role": "user",
            "content": (
                "TWO-TEAM BUILD: a backend team ("
                + run.stack
                + ", JSON API only) and a "
                + label
                + " ("
                + run.stack_frontend
                + ") build this product together. End your design with a "
                "fenced code block opening with ```contract that lists "
                "EVERY API endpoint the "
                + label
                + " will call: METHOD /path, request fields, and "
                "response fields, one per line."
            ),
        }
    )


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
    hooks.setdefault("design", []).append(instruct)
    post_gates.setdefault("design", []).append(gate)
