"""Improvement proposals after delivery (M110).

After delivery the reviewer proposes concrete modifications to what was
built; the client approves or rejects each one (human approval gate, as in
HULA, Takerngsaksiri et al., arXiv:2411.12924). Nothing is applied
automatically, and decisions are not fed back into prompts - using
acceptance as a reward degrades quality (CDHF, Mozannar et al.,
arXiv:2306.04930), which is also why the list is capped.

`pipeline.suggestions: false` skips the call. A model that does not answer,
or answers with nothing list-shaped, leaves the run going with a note.
"""
from __future__ import annotations

import json
import re

from wk_core.llm import LLMError
from wk_teams.roles import ROLE_BY_KEY

SUGGESTIONS_FILE = "suggestions.json"

_SUGGESTION_RE = re.compile(
    r"^\s*(?:[-*\u2022]|\d+[.)])\s*(?:\[\s*([A-Za-z]+)\s*\])?\s*(.+?)\s*(?:::\s*(.+))?$"
)

PROPOSAL_INSTRUCTION = (
    "IMPROVEMENT PROPOSALS: propose 3 to 5 concrete modifications to the "
    "delivered product that the client may approve or reject (an improvement "
    "or a missing piece). Write in Arabic, one per line, exactly in this "
    "format and nothing else:\n- [HIGH|MED|LOW] short title :: one-sentence reason"
)


def suggestions_on(config) -> bool:
    return bool(config.raw.get("pipeline", {}).get("suggestions", True))


def parse_suggestions(text: str, limit: int = 6) -> list[dict]:
    """Parse the reviewer's proposal lines into pending suggestions.

    Tolerant: lines that do not look like a list item are ignored."""
    items: list[dict] = []
    for line in (text or "").splitlines():
        m = _SUGGESTION_RE.match(line)
        if not m:
            continue
        prio = (m.group(1) or "MED").upper()
        if prio not in ("HIGH", "MED", "LOW"):
            prio = "MED"
        title = m.group(2).strip()
        if len(title) < 3:
            continue
        items.append(
            {
                "id": f"s{len(items) + 1}",
                "priority": prio,
                "title": title[:160],
                "reason": (m.group(3) or "").strip()[:300],
                "status": "pending",
            }
        )
        if len(items) >= limit:
            break
    return items


def gate(engine, run, stage, output, messages, model, temperature, ctx=None):
    if stage != "delivery" or not suggestions_on(engine.config):
        return output, model
    existing = run.dir / SUGGESTIONS_FILE
    if existing.exists():
        # a resumed run re-runs delivery; the client's approvals are decisions,
        # not model output, so they are never overwritten
        try:
            previous = json.loads(existing.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            previous = []
        if any(
            isinstance(row, dict) and row.get("status") in ("approved", "rejected")
            for row in previous
        ):
            engine._activity(
                run, "اقتراحات التعديل: فيه قرارات من العميل - مش هتتكتب تاني"
            )
            return output, model
    readme_path = run.dir / "deliverable" / "README.md"
    readme = readme_path.read_text(encoding="utf-8")[:3000] if readme_path.exists() else ""
    role = ROLE_BY_KEY["reviewer"]
    msgs = [
        {"role": "system", "content": role.system_prompt},
        {
            "role": "user",
            "content": (
                f"CLIENT IDEA:\n{run.idea}\n\nDELIVERED FILES:\n"
                f"{engine._deliverable_listing(run)}\n\nDELIVERY README:\n"
                f"{readme}\n\n{PROPOSAL_INSTRUCTION}"
            ),
        },
    ]
    try:
        text, model = engine._chat_with_fallback(run, "reviewer", model, msgs, temperature)
    except LLMError:
        engine._activity(run, "اقتراحات التعديل: الموديل مردّش - الجولة مكملة")
        return output, model
    items = parse_suggestions(text)
    if not items:
        engine._activity(run, "اقتراحات التعديل: مفيش اقتراحات مقروءة")
        return output, model
    (run.dir / SUGGESTIONS_FILE).write_text(
        json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    engine._activity(
        run, f"الموديل اقترح {len(items)} تعديل - في انتظار موافقتك في صفحة الجولة"
    )
    return output, model


def register(gates: dict, hooks: dict, post_gates: dict) -> None:
    post_gates.setdefault("delivery", []).append(gate)
