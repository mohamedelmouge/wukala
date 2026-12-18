"""The designer: a UI spec before the build (04e), then one critique of it.

Wukala had no designer. The architect wrote the technical design, the dev built
the interface, and the only UI judgement was mechanical (the Dashboard rules
gate reading the finished page). Nothing said what the screens are, what an
empty or error state shows, or what the type scale is, so the dev decided all
of it silently.

This gate is that step: the `designer` role turns the design into
04e-ui-spec.md (screens, states, components, type and spacing scale, colour
tokens, RTL), then one critique pass over that spec with a rubric records what
is missing or contradictory. Advisory: it never blocks a run, and it is skipped
for a build with no interface.

`pipeline.ui_spec` (default true) turns both calls off.
"""
from __future__ import annotations

import re

from wk_teams.roles import ROLE_BY_KEY

UI_SPEC_FILE = "04e-ui-spec.md"

# Deliberately narrow: "Data & interfaces" in a CLI design must not read as an
# interface. A real UI design says screen, page, dashboard, واجهة, شاشة.
UI_WORDS = re.compile(
    r"(?i)\bui\b|\bux\b|\bscreens?\b|\bpages?\b|\bdashboards?\b|\bforms?\b|"
    r"\bbuttons?\b|واجهة|شاشة|شاشات|صفحة|صفحات|لوحة|زر|أزرار"
)

CRITIC_SYSTEM = (
    "You are a design critic. You receive a UI spec and nothing else. Judge it "
    "as the developer who must build from it: could you build each screen "
    "without asking a question? "
    "Check, in this order: "
    "1. every screen has loading, empty, error and success states with the "
    "exact text; "
    "2. every number in the type, spacing and colour sections is a real value; "
    "3. the component inventory covers what the layouts use; "
    "4. RTL and Arabic are handled for layout, numbers and dates; "
    "5. the spec contradicts itself anywhere. "
    "Output numbered findings only, at most 10, most important first: "
    "'<n>. <severity blocker|major|minor> - <section> - <what is missing or "
    "contradictory> - <the question the spec must answer>'. "
    "If it is buildable as written, reply with exactly: NO FINDINGS"
)


def _on(config) -> bool:
    raw = config.raw.get("pipeline") or {}
    return bool(raw.get("ui_spec", True))


def wants_spec(run, design: str) -> bool:
    """A build with an interface gets a spec; a CLI or a library does not."""
    if getattr(run, "stack_frontend", ""):
        return True
    return bool(UI_WORDS.search(design or ""))


def count_findings(text: str):
    if re.search(r"NO FINDINGS", text or "", re.I):
        return 0
    numbered = re.findall(r"^\s*\d+[.)]\s", text or "", re.MULTILINE)
    if numbered:
        return len(numbered)
    return None if (text or "").strip() else 0


def gate(engine, run, stage, output, messages, model, temperature, ctx=None):
    if stage != "design" or not _on(engine.config):
        return output, model
    design = (output or "").strip()
    if len(design) < 80 or not wants_spec(run, design):
        return output, model

    role = ROLE_BY_KEY["designer"]
    from wk_teams.rules import block_for

    stack = getattr(run, "stack_frontend", "") or "django"
    rules = block_for(stack, getattr(run, "idea", "") or "", "design")
    spec_messages = [
        {"role": "system", "content": role.system_prompt},
        {
            "role": "user",
            "content": "TECHNICAL DESIGN:\n\n" + design[:12000]
            + ("\n\nDASHBOARD RULES (must hold):\n" + rules if rules else ""),
        },
    ]
    spec, used = engine._chat_with_fallback(
        run, "designer", model, spec_messages, temperature
    )
    if not (spec or "").strip():
        engine._activity(run, "المصمم رجع فاضي - مفيش 04e في التشغيلة دي")
        return output, model

    critique, critic_model = engine._chat_with_fallback(
        run,
        "reviewer",
        model,
        [
            {"role": "system", "content": CRITIC_SYSTEM},
            {"role": "user", "content": "UI SPEC:\n\n" + spec[:12000]},
        ],
        temperature,
    )
    n = count_findings(critique)
    count_line = "unnumbered answer (see below)" if n is None else str(n)
    doc = (
        "# UI spec (04e)\n\n"
        f"The designer read the technical design and wrote this spec; a second "
        f"pass critiqued it before any code. Designer model: {used}. Critic "
        f"model: {critic_model}. Critique findings: {count_line}.\n\n"
        "## UI spec\n\n" + spec.strip() + "\n\n"
        "## Critique\n\n" + (critique or "").strip() + "\n"
    )
    engine._save_artifact(run, "design", UI_SPEC_FILE, doc)
    if n is None:
        engine._activity(
            run, "المصمم كتب 04e، والمراجعة رجعت من غير ترقيم - النص كامل في الملف"
        )
    elif n:
        engine._activity(
            run, f"المصمم كتب 04e، والمراجعة عليها {n} ملاحظات مسجلة"
        )
    else:
        engine._activity(run, "المصمم كتب 04e، والمراجعة شايفاها قابلة للبناء زي ما هي")
    return output, model


def build_hook(engine, run, stage, messages, ctx=None):
    """Give the developer the spec it must build to.

    The spec exists so the interface is decided once; a dev that never sees it
    decides everything again by itself, which is what happened before there was
    a designer."""
    if stage != "build":
        return
    path = run.dir / UI_SPEC_FILE
    if not path.exists():
        return
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return
    body = text.split("## Critique")[0]
    messages.append(
        {
            "role": "user",
            "content": "UI SPEC (04e) - build the interface to this spec; the "
            "screens, states, components, sizes and colour tokens are decided "
            "here, so do not invent different ones:\n" + body[:6000],
        }
    )


def register(gates: dict, hooks: dict, post_gates: dict) -> None:
    gates.setdefault("design", []).append(gate)
    hooks.setdefault("build", []).append(build_hook)
