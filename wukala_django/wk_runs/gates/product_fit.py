"""Does what got built match the MVP scope the canvas defined (05p)?

Ported from the original pipeline (M101): the reviewer compares the delivered
files and README with the business canvas's MVP scope and writes the check in
Arabic, ending in "Fit: YES|PARTIAL|NO". No canvas this run means no file and
no call; a model that does not answer leaves the run going.
"""
from __future__ import annotations

from wk_core.llm import LLMError
from wk_teams.roles import ROLE_BY_KEY

from .business_canvas import canvas_text

PRODUCT_FIT_FILE = "05p-product-fit.md"


def gate(engine, run, stage, output, messages, model, temperature, ctx=None):
    if stage != "delivery":
        return output, model
    if not bool(engine.config.raw.get("pipeline", {}).get("product_fit", True)):
        return output, model
    canvas = canvas_text(run)
    if not canvas:
        return output, model
    readme_path = run.dir / "deliverable" / "README.md"
    readme = readme_path.read_text(encoding="utf-8")[:3000] if readme_path.exists() else ""
    role = ROLE_BY_KEY["reviewer"]
    msgs = [
        {"role": "system", "content": role.system_prompt},
        {
            "role": "user",
            "content": (
                f"CLIENT IDEA:\n{run.idea}\n\nBUSINESS MODEL CANVAS "
                f"(the MVP scope is defined here):\n{canvas}\n\n"
                f"DELIVERED FILES:\n{engine._deliverable_listing(run)}\n\n"
                f"DELIVERY README:\n{readme}\n\n"
                "Compare the delivered product with the MVP scope in the canvas "
                "and write the PRODUCT FIT CHECK in Arabic, as markdown with "
                "exactly these sections: داخل نطاق الـ MVP، خارج النطاق (حاجات "
                "اتبنت ومش في الـ MVP)، ناقص من الـ MVP، وملخص الحكم (ينتهي بـ "
                "Fit: YES أو PARTIAL أو NO). If the canvas tags MVP lines "
                "[MUST]/[SHOULD]/[COULD], a missing [MUST] line means Fit cannot "
                "be YES."
            ),
        },
    ]
    try:
        fit, model = engine._chat_with_fallback(run, "reviewer", model, msgs, temperature)
    except LLMError:
        engine._activity(run, "فحص ملاءمة المنتج: الموديل مردّش - الجولة مكملة من غيره")
        return output, model
    if not fit.strip():
        return output, model
    engine._save_artifact(run, "delivery", PRODUCT_FIT_FILE, fit)
    engine._activity(run, "فحص ملاءمة المنتج لنطاق الـ MVP اتكتب (05p)")
    return output, model


def register(gates: dict, hooks: dict, post_gates: dict) -> None:
    post_gates.setdefault("delivery", []).append(gate)
