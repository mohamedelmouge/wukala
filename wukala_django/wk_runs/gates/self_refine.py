"""Self-Refine on the build output (05e).

Ported from the original pipeline (M56, M77): the dev critiques its own
just-written code, then rewrites the whole implementation fixing every point
it found (Self-Refine, Madaan et al., arXiv:2303.17651). A guided critique
schema lets a small model say "nothing found", and then the rewrite call is
skipped instead of being paid for and possibly reverting good code. Two dev
calls per build attempt at most; `pipeline.self_refine: false` opts out.
"""
from __future__ import annotations

from typing import Dict

from wk_core.parse import parse_guided_critique

SELFREFINE_FILE = "05e-build-selfrefine.md"

CRITIQUE_SCHEMA: Dict[str, object] = {
    "type": "json_schema",
    "json_schema": {
        "name": "self_critique",
        "strict": True,
        "schema": {
            "type": "object",
            "properties": {
                "problems_found": {"type": "boolean"},
                "critique": {"type": "string"},
            },
            "required": ["problems_found", "critique"],
            "additionalProperties": False,
        },
    },
}

CRITIQUE_SUFFIX = (
    " Reply ONLY as one JSON object, no prose around it: "
    '{"problems_found": true or false, "critique": "your critique, '
    'empty when nothing is wrong"}.'
)


def _on(config) -> bool:
    return bool(config.raw.get("pipeline", {}).get("self_refine", True))


def gate(engine, run, stage, output, messages, model, temperature, ctx=None):
    if stage != "build" or not _on(engine.config):
        return output, model
    system = messages[0]["content"]
    context_msgs = [m for m in messages[1:]]
    critique_msgs = [
        {"role": "system", "content": system},
        *context_msgs,
        {"role": "assistant", "content": output},
        {
            "role": "user",
            "content": (
                "SELF-CRITIQUE (Self-Refine). Re-read the code you just wrote as a "
                "strict reviewer of your own work: broken imports, files referenced "
                "but never written, unhandled errors, incomplete functions. List "
                "every concrete problem briefly. If a part is solid, do not mention "
                "it."
            )
            + CRITIQUE_SUFFIX,
        },
    ]
    engine._activity(run, "المطور بيراجع كوده بنفسه قبل التسليم (self-refine)")
    raw_feedback, _ = engine._chat_with_fallback(
        run, "dev", model, critique_msgs, temperature, response_format=CRITIQUE_SCHEMA
    )
    found, feedback = parse_guided_critique(raw_feedback)
    if found is None:
        feedback = raw_feedback
    if found is False:
        engine._save_artifact(
            run,
            "build",
            SELFREFINE_FILE,
            "# Self-refine (Madaan et al., arXiv:2303.17651)\n\n## Self-critique\n"
            + (feedback or "(no problems reported)")
            + "\n\nCritique found no problems - the rewrite call was skipped "
            "(guided critique, M77).\n",
        )
        engine._activity(
            run, "المطور راجع كوده بنفسه: مفيش مشاكل - وفّرنا نداء إعادة الكتابة"
        )
        return output, model
    refine_msgs = [
        {"role": "system", "content": system},
        *context_msgs,
        {"role": "assistant", "content": output},
        {
            "role": "user",
            "content": (
                "Your self-critique found:\n"
                + feedback[:4000]
                + "\n\nRewrite the COMPLETE implementation fixing every point. Reply "
                "with the full corrected file set in the EXACT same format as before "
                "- every file, not only the changed ones."
            ),
        },
    ]
    refined, model = engine._chat_with_fallback(run, "dev", model, refine_msgs, temperature)
    engine._save_artifact(
        run,
        "build",
        SELFREFINE_FILE,
        "# Self-Refine (Madaan et al., arXiv:2303.17651)\n\n## Self-critique\n" + feedback,
    )
    engine._activity(run, "المطور حسّن كوده بناءً على مراجعته الذاتية")
    return refined, model


def register(gates: dict, hooks: dict, post_gates: dict) -> None:
    gates.setdefault("build", []).append(gate)
