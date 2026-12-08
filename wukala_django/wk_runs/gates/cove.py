"""Chain-of-Verification review (Dhuliawala et al., arXiv:2309.11495 - M54,
ported M166).

The reviewer drafts its review, plans factual verification questions about
its own claims, answers them strictly from the code, and only then writes the
final corrected review. The verified verdict - not the draft - gates the
build, so a reviewer can no longer approve or reject on a claim the code does
not support. The Q&A trail is kept in 06a-review-verification.md.

Costs three reviewer calls on top of the draft. `pipeline.review_verification`
(false) opts out. The final call(s) belong to the votes gate (M57), which
reads the revise messages this gate stashes in ctx.
"""
from __future__ import annotations

from typing import List

from wk_core.llm import Message

COVE_FILE = "06a-review-verification.md"

PLANNING_PROMPT = (
    "VERIFICATION PLANNING. List 2-4 factual claims your review above makes "
    "about the code (imports, missing files, test coverage, contract "
    "mismatches). Write one yes/no verification question per claim, each line "
    "starting with 'Q: '. No answers yet."
)

ANSWER_PROMPT = (
    "Answer each question below strictly from the code above. For each: "
    "restate the question, answer YES or NO, and cite the exact file and line "
    "evidence:\n"
)

REVISE_PROMPT = (
    "VERIFICATION RESULTS:\n{}\n\n"
    "Write your FINAL corrected review: drop any claim the verification "
    "disproved, keep what survived, add anything the verification exposed. "
    "End with the usual verdict line."
)

# The verification answers are quoted back into the revise prompt; a runaway
# answer must not eat the reviewer's whole context.
MAX_ANSWERS_CHARS = 4000


def _on(config) -> bool:
    raw = config.raw.get("pipeline") or {}
    return bool(raw.get("review_verification", True))


def gate(engine, run, stage, output, messages, model, temperature, ctx=None):
    """Draft -> questions -> answers -> revise messages, in that order."""
    if stage != "review" or not _on(engine.config):
        return output, model
    ctx = ctx if ctx is not None else {}
    if not messages:
        return output, model  # nothing to verify against
    system = messages[0]["content"]
    context_msgs: List[Message] = list(messages[1:])
    draft = output

    engine._activity(
        run, "المراجعة بتتحقق من ادعاءاتها قبل الحكم (chain-of-verification)"
    )
    plan_messages: List[Message] = [
        {"role": "system", "content": system},
        *context_msgs,
        {"role": "assistant", "content": draft},
        {"role": "user", "content": PLANNING_PROMPT},
    ]
    plan, model = engine._chat_with_fallback(
        run, "reviewer", model, plan_messages, temperature
    )
    answer_messages: List[Message] = [
        {
            "role": "system",
            "content": system
            + " You are now a fact-checker. Answer each verification "
            "question independently and strictly from the code shown - "
            "never trust the review's own wording.",
        },
        *context_msgs,
        {"role": "user", "content": ANSWER_PROMPT + plan},
    ]
    answers, model = engine._chat_with_fallback(
        run, "reviewer", model, answer_messages, temperature
    )
    revise_messages: List[Message] = [
        {"role": "system", "content": system},
        *context_msgs,
        {"role": "assistant", "content": draft},
        {"role": "user", "content": REVISE_PROMPT.format(answers[:MAX_ANSWERS_CHARS])},
    ]
    ctx["review_revise_messages"] = revise_messages
    trail = (
        "# Review verification trail (CoVe, arXiv:2309.11495)\n\n"
        "## Draft review\n" + draft + "\n\n"
        "## Verification questions\n" + plan + "\n\n"
        "## Answers from the code\n" + answers
    )
    engine._save_artifact(run, "review", COVE_FILE, trail)
    return draft, model


def register(gates: dict, hooks: dict, post_gates: dict) -> None:
    gates.setdefault("review", []).append(gate)
