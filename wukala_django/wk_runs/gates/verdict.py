"""The guided verdict reply and the vote temperature (M57, ported M166).

Both the CoVE revise step and the self-consistency vote ask the reviewer for
one JSON object instead of prose (guided decoding, Outlines -
arXiv:2307.09702), so a small model can say exactly one of the two verdicts
the build gate accepts. Older servers that reject `response_format` fall back
to prose and the classic parser, so nothing breaks.
"""
from __future__ import annotations

VERDICT_SCHEMA = {
    "type": "json_schema",
    "json_schema": {
        "name": "review_verdict",
        "strict": True,
        "schema": {
            "type": "object",
            "properties": {
                "verdict": {"type": "string", "enum": ["APPROVED", "CHANGES REQUESTED"]},
                "feedback": {"type": "string"},
            },
            "required": ["verdict", "feedback"],
            "additionalProperties": False,
        },
    },
}

GUIDED_SUFFIX = {
    "role": "user",
    "content": (
        "GUIDED VERDICT. Reply ONLY as one JSON object, no prose around "
        'it: {"verdict": "APPROVED" or "CHANGES REQUESTED", "feedback": '
        '"your full corrected review"}.'
    ),
}

# Sampling the same prompt at the review temperature would give the same
# answer; the vote needs a little spread to be a vote at all.
VOTE_TEMPERATURE = 0.7


def normalize_verdict(text: str) -> str:
    """One of the two gated verdicts, or "" when the sample says neither."""
    from wk_core.parse import strip_verdict

    verdict = strip_verdict(text).upper()
    if verdict.startswith("APPROVED"):
        return "APPROVED"
    if verdict.startswith("CHANGES REQUESTED"):
        return "CHANGES REQUESTED"
    return ""
