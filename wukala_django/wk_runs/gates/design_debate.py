"""Two-architect design debate (Du et al., arXiv:2305.14325 - M52, ported
M167).

Two independent architects design the same system, read each other's
proposal, update, and a lead architect merges the strongest decisions. The
merged design is the stage output, so everything downstream (contract
extraction, build) works unchanged; the debate transcript is kept in
04a-design-debate.md.

Consensus early-stop (M75; ReConcile, Chen et al., arXiv:2309.13007): when
the two designs agree, the remaining calls are skipped. The test is strict
on purpose - the API contract and the declared interfaces must match exactly
and the prose must be near-identical - so a real divergence always keeps the
full debate.

Costs 5 architect calls instead of 1. `pipeline.design_debate: false` opts
out.
"""
from __future__ import annotations

import re
from typing import List

from wk_core.llm import Message
from wk_core.parse import extract_contract

DEBATE_FILE = "04a-design-debate.md"

# Agreement is strict: matching contract and interfaces, near-identical prose.
CONSENSUS_JACCARD = 0.9

IFACE_RE = re.compile(r"^\s*[-*]\s*`?([A-Za-z_][\w]*)\s*\(", re.MULTILINE)


def token_jaccard(a: str, b: str) -> float:
    """Word-token Jaccard similarity; two empty texts count as identical."""
    ta = set(re.findall(r"\w+", (a or "").lower()))
    tb = set(re.findall(r"\w+", (b or "").lower()))
    if not ta and not tb:
        return 1.0
    union = ta | tb
    return len(ta & tb) / len(union) if union else 1.0


def design_interfaces(design_text: str) -> List[str]:
    """Interface names the design declares, in first-appearance order.

    Only bullet lines of the form `- name(...)` count: prose and endpoint
    lines (`- GET /path`) never match.
    """
    names: List[str] = []
    for n in IFACE_RE.findall(design_text):
        if n not in names:
            names.append(n)
    return names


def designs_agree(a: str, b: str) -> bool:
    """Consensus test for the debate (ReConcile, arXiv:2309.13007)."""
    if extract_contract(a) != extract_contract(b):
        return False
    if sorted(design_interfaces(a)) != sorted(design_interfaces(b)):
        return False
    return token_jaccard(a, b) >= CONSENSUS_JACCARD


def _on(config) -> bool:
    raw = config.raw.get("pipeline") or {}
    return bool(raw.get("design_debate", True))


VARIANT_A = (
    " You are architect A of TWO independent architects designing the same "
    "system. Propose your BEST design on your own; another architect "
    "reviews it next."
)
VARIANT_B = (
    " You are architect B of TWO independent architects designing the same "
    "system. Propose your BEST design on your own; another architect "
    "reviews it next."
)


def hook(engine, run, stage, messages, ctx) -> None:
    """Make the stage's own architect call BE architect A's proposal.

    The original engine replaced the design call with the debate (proposal A
    was a fresh call with the variant suffix). Here the stage call carries
    the same suffix, so proposal A costs nothing extra and the debate
    transcript matches the original byte for byte: 5 architect calls in
    total, not 6.
    """
    if stage != "design" or not _on(engine.config) or not messages:
        return
    ctx["design_system"] = messages[0]["content"]  # the plain architect prompt
    messages[0]["content"] += VARIANT_A
    ctx["design_debate"] = True


def gate(engine, run, stage, output, messages, model, temperature, ctx=None):
    ctx = ctx if ctx is not None else {}
    if stage != "design" or not ctx.get("design_debate") or len(messages) < 2:
        return output, model
    # the plain architect prompt, not the A-suffixed one the stage call used
    system = ctx.get("design_system") or messages[0]["content"]
    context = messages[1]["content"]
    extra = list(messages[2:])

    def propose(variant: str) -> str:
        msgs: List[Message] = [
            {"role": "system", "content": system + VARIANT_B},
            {"role": "user", "content": context},
            *extra,
        ]
        return engine._chat_with_fallback(
            run, "architect", model, msgs, temperature
        )

    def update(own: str, other: str):
        msgs: List[Message] = [
            {"role": "system", "content": system},
            {"role": "user", "content": context},
            *extra,
            {"role": "assistant", "content": own},
            {
                "role": "user",
                "content": (
                    "EXCHANGE ROUND. The OTHER architect proposed this "
                    "design:\n\n"
                    + other[:6000]
                    + "\n\nCritique their design honestly, then present "
                    "your UPDATED complete design: adopt their stronger "
                    "ideas, defend your better ones. Reply with the full "
                    "updated design only."
                ),
            },
        ]
        return engine._chat_with_fallback(run, "architect", model, msgs, temperature)

    engine._activity(run, "نقاش التصميم: معماريان مستقلان بيصمّموا وبيتناقشوا")
    prop_a = output  # the stage call already ran as architect A (see hook)
    prop_b, model = propose("B")
    if designs_agree(prop_a, prop_b):
        debate_doc = (
            "# Design debate (Du et al., arXiv:2305.14325)\n\n"
            "## Proposal A (initial)\n" + prop_a + "\n\n"
            "## Proposal B (initial)\n" + prop_b + "\n\n"
            "## Consensus reached at proposal stage (ReConcile, "
            "arXiv:2309.13007)\n"
            "Both architects independently proposed the same decisions "
            "(matching contract and interfaces, near-identical prose), "
            "so the exchange round and the merge call were skipped."
        )
        engine._save_artifact(run, "design", DEBATE_FILE, debate_doc)
        engine._activity(
            run,
            "نقاش التصميم: المعماريان اتفقوا من أول تصميمين - "
            "جولة التبادل والدمج اتخطّوا (ReConcile)",
        )
        return prop_a, model
    upd_a, model = update(prop_a, prop_b)
    upd_b, model = update(prop_b, prop_a)
    if designs_agree(upd_a, upd_b):
        debate_doc = (
            "# Design debate (Du et al., arXiv:2305.14325)\n\n"
            "## Proposal A (initial)\n" + prop_a + "\n\n"
            "## Proposal B (initial)\n" + prop_b + "\n\n"
            "## Architect A after the debate round\n" + upd_a + "\n\n"
            "## Architect B after the debate round\n" + upd_b + "\n\n"
            "## Consensus reached after the exchange round (ReConcile, "
            "arXiv:2309.13007)\n"
            "The debated designs converged on the same decisions "
            "(matching contract and interfaces, near-identical prose), "
            "so the merge call was skipped."
        )
        engine._save_artifact(run, "design", DEBATE_FILE, debate_doc)
        engine._activity(
            run,
            "نقاش التصميم: اتفاق بعد جولة التبادل - "
            "نداء الدمج اتخطّى (ReConcile)",
        )
        return upd_a, model
    merge_messages: List[Message] = [
        {
            "role": "system",
            "content": system
            + " You are the LEAD architect merging two debated designs.",
        },
        {"role": "user", "content": context},
        *extra,
        {
            "role": "user",
            "content": (
                "Two architects debated and produced these two updated "
                "designs:\n\n===== ARCHITECT A (after debate) =====\n"
                + upd_a[:6000]
                + "\n\n===== ARCHITECT B (after debate) =====\n"
                + upd_b[:6000]
                + "\n\nWrite the FINAL technical design combining the "
                "strongest decisions from both. This is the design the "
                "team will build."
            ),
        },
    ]
    final, model = engine._chat_with_fallback(
        run, "architect", model, merge_messages, temperature
    )
    debate_doc = (
        "# Design debate (Du et al., arXiv:2305.14325)\n\n"
        "## Proposal A (initial)\n" + prop_a + "\n\n"
        "## Proposal B (initial)\n" + prop_b + "\n\n"
        "## Architect A after the debate round\n" + upd_a + "\n\n"
        "## Architect B after the debate round\n" + upd_b
    )
    engine._save_artifact(run, "design", DEBATE_FILE, debate_doc)
    engine._activity(run, "نقاش التصميم خلص: التصميم النهائي دمج أقوى القرارين")
    return final, model


def register(gates: dict, hooks: dict, post_gates: dict) -> None:
    hooks.setdefault("design", []).append(hook)
    gates.setdefault("design", []).append(gate)
