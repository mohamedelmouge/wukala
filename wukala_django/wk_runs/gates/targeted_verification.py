"""Targeted verification questions on the build (05g) - Chain of Targeted
Verification Questions (Nguyen et al., arXiv:2405.13932 - M63).

A stdlib AST walk finds bug-prone nodes in the generated Python (mutable
default arguments, bare excepts, `== None`, unclosed files) and the dev
answers one localized yes/no question per node. A NO repairs only the files
it flagged: localized questions are what a small model answers reliably,
open-ended self-checks are not. No execution, no extra dependencies, zero
calls when the code is clean.

`pipeline.targeted_verification: false` opts out.
"""
from __future__ import annotations

from typing import Dict, List

from wk_core.llm import Message
from wk_core.parse import extract_files

from wk_runs.verifq import parse_answers, render_questions, targeted_questions

TVQ_FILE = "05g-targeted-verification.md"


def _on(config) -> bool:
    raw = config.raw.get("pipeline") or {}
    return bool(raw.get("targeted_verification", True))


def gate(engine, run, stage, output, messages, model, temperature, ctx=None):
    if stage != "build" or not _on(engine.config):
        return output, model
    questions = targeted_questions(output)
    if not questions:
        return output, model
    system = messages[0]["content"]
    context_msgs = list(messages[1:])
    ask_msgs: List[Message] = [
        {"role": "system", "content": system},
        *context_msgs,
        {"role": "assistant", "content": output},
        {
            "role": "user",
            "content": (
                "TARGETED VERIFICATION (chain of targeted verification "
                "questions, arXiv:2405.13932). Each question points at "
                "one concrete spot in your code. Answer each on its own "
                "line, starting with 'Q<n>: YES' (the code is safe) or "
                "'Q<n>: NO' (a real bug), then one sentence of "
                "reasoning. Answer strictly from the code, not from "
                "intention:\n\n" + render_questions(questions)
            ),
        },
    ]
    engine._activity(
        run,
        f"أسئلة تحقق موجهة: {len(questions)} سؤال عن نقاط في الكود "
        "نفسه (targeted verification)",
    )
    answers_text, model = engine._chat_with_fallback(
        run, "dev", model, ask_msgs, temperature
    )
    bugs = parse_answers(answers_text, len(questions))
    repaired: List[str] = []
    rebuilt = output
    if bugs:
        affected = sorted({questions[i].path for i, _ in bugs})
        fix_msgs: List[Message] = [
            {"role": "system", "content": system},
            *context_msgs,
            {"role": "assistant", "content": output},
            {
                "role": "user",
                "content": (
                    "Your verification answers confirmed real bugs in: "
                    + ", ".join(affected)
                    + ". The questions and your answers:\n\n"
                    + render_questions(questions)
                    + "\n\n"
                    + answers_text[:3000]
                    + "\n\nRewrite the COMPLETE corrected version of "
                    "each affected file as one ```path:<path> code "
                    "block per file. Fix exactly the flagged bugs - do "
                    "not redesign anything else."
                ),
            },
        ]
        engine._activity(
            run,
            f"إصلاح موجه: {len(affected)} ملفات فيها أخطاء مؤكدة بتتصلح",
        )
        text, model = engine._chat_with_fallback(run, "dev", model, fix_msgs, temperature)
        files = extract_files(rebuilt)
        bodies: Dict[str, str] = {}
        order: List[str] = []
        for path, body in files:
            if path not in bodies:
                order.append(path)
            bodies[path] = body
        for new_path, new_body in extract_files(text):
            if new_path in bodies and new_path in affected:
                bodies[new_path] = new_body
                repaired.append(new_path)
        if repaired:
            rebuilt = (
                "Implementation after targeted verification repair "
                "(CTV, arXiv:2405.13932).\n\n"
                + "\n\n".join(f"```path:{pp}\n{bodies[pp]}```" for pp in order)
            )
    engine._save_artifact(
        run,
        "build",
        TVQ_FILE,
        "# Targeted verification questions (CTV, arXiv:2405.13932)\n\n"
        "## Questions\n"
        + render_questions(questions)
        + "\n\n## Answers\n"
        + answers_text
        + "\n\n## Repaired files\n"
        + (", ".join(repaired) if repaired else "none"),
    )
    return rebuilt, model


def register(gates: dict, hooks: dict, post_gates: dict) -> None:
    gates.setdefault("build", []).append(gate)
