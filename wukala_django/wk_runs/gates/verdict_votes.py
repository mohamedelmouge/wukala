"""Self-consistency vote on the gating verdict (Wang et al.,
arXiv:2203.11171 - M57, ported M166).

One noisy reviewer sample used to decide whether a build passes or goes back.
Here the final corrected review is sampled N times at a higher temperature
(`pipeline.verdict_votes`, default 3, clamped 1..5 and kept odd) and the
MAJORITY verdict gates the build. Every sample and the tally are kept in
06b-verdict-votes.md so a surprising verdict can be audited.

Sampling stops early once the unsampled votes cannot change the majority
(ESC, Li et al., arXiv:2401.10480 - M74): same winner, fewer calls.

The revise messages come from the CoVE gate; with `pipeline.review_verification`
off there is no revise step and this gate does nothing, matching the original.
"""
from __future__ import annotations

from collections import Counter
from typing import List

from wk_core.parse import parse_guided_verdict
from wk_core.llm import Message

from .verdict import GUIDED_SUFFIX, VOTE_TEMPERATURE, VERDICT_SCHEMA, normalize_verdict

VOTES_FILE = "06b-verdict-votes.md"


def votes_for(config) -> int:
    raw = (config.raw.get("pipeline") or {}).get("verdict_votes", 3)
    try:
        votes = int(raw)
    except (TypeError, ValueError):
        return 3
    votes = max(1, min(votes, 5))
    if votes > 1 and votes % 2 == 0:
        votes -= 1
    return votes


def gate(engine, run, stage, output, messages, model, temperature, ctx=None):
    if stage != "review":
        return output, model
    revise_messages: List[Message] | None = (ctx or {}).get("review_revise_messages")
    if not revise_messages:
        return output, model
    votes = votes_for(engine.config)
    if votes <= 1:
        final, model = engine._chat_with_fallback(
            run,
            "reviewer",
            model,
            revise_messages + [GUIDED_SUFFIX],
            temperature,
            response_format=VERDICT_SCHEMA,
        )
        verdict, feedback = parse_guided_verdict(final)
        if verdict:
            final = feedback + "\n\nVerdict: " + verdict
        return final, model

    guided = revise_messages + [GUIDED_SUFFIX]
    samples: List[str] = []
    schema_hits = 0
    taken = 0
    for i in range(votes):
        text, model = engine._chat_with_fallback(
            run,
            "reviewer",
            model,
            guided,
            VOTE_TEMPERATURE,
            response_format=VERDICT_SCHEMA,
        )
        taken += 1
        verdict, feedback = parse_guided_verdict(text)
        if verdict:
            schema_hits += 1
            # Rebuild a full review: feedback + a verdict line that is always
            # exactly one of the two gated values, so the downstream gate can
            # never lose it to formatting.
            samples.append(feedback + "\n\nVerdict: " + verdict)
        else:
            samples.append(text)  # prose: the classic parser below decides
        rest = votes - i - 1
        if rest:
            ranked = Counter(
                v for v in (normalize_verdict(s) for s in samples) if v
            ).most_common(2)
            if ranked:
                lead = ranked[0][1]
                second = ranked[1][1] if len(ranked) > 1 else 0
                if lead - second > rest:
                    break

    tally = Counter(v for v in (normalize_verdict(s) for s in samples) if v)
    if tally:
        winner = tally.most_common(1)[0][0]
        final = next(s for s in samples if normalize_verdict(s) == winner)
    else:
        final = samples[0]  # nothing parseable; validation retry decides
    esc_note = (
        f"Early-stopping (ESC, arXiv:2401.10480): stopped after {taken} "
        f"of {votes} samples - the rest could not change the majority.\n\n"
        if taken < votes
        else ""
    )
    doc = (
        "# Verdict self-consistency vote (Wang et al., arXiv:2203.11171)\n\n"
        + esc_note
        + f"Guided decoding (Outlines, arXiv:2307.09702): {schema_hits}/{taken} "
        "samples schema-valid.\n\n"
        f"Votes: {taken} of {votes} -> "
        + (", ".join(f"{k}: {n}" for k, n in tally.most_common()) or "none parseable")
        + "\n\n"
        + "\n\n".join(
            f"## Sample {i + 1} (verdict: {normalize_verdict(s) or 'unparseable'})\n" + s
            for i, s in enumerate(samples)
        )
    )
    engine._save_artifact(run, "review", VOTES_FILE, doc)
    engine._activity(
        run,
        "تصويت الحكم: "
        + str(taken)
        + (f" من {votes}" if taken < votes else "")
        + " عينات - الأغلبية "
        + (tally.most_common(1)[0][0] if tally else "غير مقروء")
        + " (self-consistency)"
        + (" - إيقاف مبكر (ESC)" if taken < votes else ""),
    )
    return final, model


def register(gates: dict, hooks: dict, post_gates: dict) -> None:
    gates.setdefault("review", []).append(gate)
