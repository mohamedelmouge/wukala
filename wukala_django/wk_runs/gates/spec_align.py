"""Specification alignment (M105, Specine - Tian & Chen, arXiv:2509.01313).

LLMs misperceive the input spec; making the dev restate its PERCEIVED spec
before coding measurably lifts Pass@1, on small models too. The dev's
restatement is kept as an artifact (04c) and the reviewer checks the code
against both the original stories/design and that restatement, calling out
any misalignment between them.

Tolerant, as in the original: a small model that skips the section leaves
the run going with a note in the activity log.
`pipeline.spec_align: false` turns both halves off.
"""
from __future__ import annotations

import re

PERCEIVED_SPEC_FILE = "04c-perceived-spec.md"

BUILD_INSTRUCTION = (
    " Before any code, restate your PERCEIVED SPEC: a markdown section with "
    "the exact heading '## PERCEIVED SPEC' listing the requirements you "
    "perceive from the sprint backlog and design - functional bullets, edge "
    "cases, and explicitly what is OUT of scope. Then write the code."
)

REVIEW_INSTRUCTION = (
    "DEV'S PERCEIVED SPEC (what the dev understood it must build - "
    "specification alignment, Specine arXiv:2509.01313). Check the code "
    "against BOTH the original stories/design AND this perceived spec, and "
    "call out any misalignment between them:\n"
)


def spec_align_on(config) -> bool:
    return bool(config.raw.get("pipeline", {}).get("spec_align", True))


def hook(engine, run, stage, messages, ctx):
    if not spec_align_on(engine.config):
        return
    if stage == "build":
        messages[0]["content"] += BUILD_INSTRUCTION
    elif stage == "review":
        path = run.dir / PERCEIVED_SPEC_FILE
        if path.exists():
            messages.append(
                {
                    "role": "user",
                    "content": REVIEW_INSTRUCTION
                    + path.read_text(encoding="utf-8")[:3000],
                }
            )


def gate(engine, run, stage, output, messages, model, temperature, ctx=None):
    if stage != "build" or not spec_align_on(engine.config):
        return output, model
    m = re.search(r"^## PERCEIVED SPEC\s*\n(.+?)(?:\n## |\Z)", output, re.M | re.S)
    if not m or not m.group(1).strip():
        engine._activity(
            run, "المبرمج ما كتبش المواصفة المدركة - الجولة مكملة من غيرها"
        )
        return output, model
    engine._save_artifact(
        run,
        "build",
        PERCEIVED_SPEC_FILE,
        "## PERCEIVED SPEC\n" + m.group(1).strip() + "\n",
    )
    engine._activity(run, "المواصفة المدركة اتكتبت (04c) - المراجع هيفحص المحاذاة")
    return output, model


def register(gates: dict, hooks: dict, post_gates: dict) -> None:
    hooks.setdefault("build", []).append(hook)
    hooks.setdefault("review", []).append(hook)
    gates.setdefault("build", []).append(gate)
