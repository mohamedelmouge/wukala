"""Stub-function check (05n) on the build (SonarQube S1186 / pylint W0107 -
M80).

A stub body (`pass`, `...`, a bare `return`, `raise NotImplementedError`)
passes syntax, imports, traceability and interface grounding - the name IS
defined - yet does nothing, and with execution off by default nothing
downstream catches it. The check is a fully local AST scan of the build
output; stubs go back to the dev for one bounded repair. Never blocks a run:
whatever stays a stub is recorded in 05n-stub-check.md.

Runs last in the build gate chain, so file expansion and the other build
gates had their chance first. `pipeline.stub_check: false` opts out.
"""
from __future__ import annotations

import re
from typing import Dict, List

from wk_core.llm import Message
from wk_core.parse import extract_files

from .staticgate import stub_functions

STUB_FILE = "05n-stub-check.md"


def _on(config) -> bool:
    raw = config.raw.get("pipeline") or {}
    return bool(raw.get("stub_check", True))


def gate(engine, run, stage, output, messages, model, temperature, ctx=None):
    if stage != "build" or not _on(engine.config):
        return output, model
    files = extract_files(output)
    stubs = stub_functions(files)
    if not stubs:
        return output, model
    detail = "\n".join(f"- {p}: {fn}()" for p, fn in stubs)
    engine._activity(
        run,
        f"فحص الدوال الفاضية: {len(stubs)} دوال جسمها فارغ - المطور بيكمّلها",
    )
    system = messages[0]["content"]
    context_msgs = list(messages[1:])
    fix_msgs: List[Message] = [
        {"role": "system", "content": system},
        *context_msgs,
        {"role": "assistant", "content": output},
        {
            "role": "user",
            "content": (
                "STUB CHECK (static analysis, SonarQube S1186). These "
                "functions have an empty or placeholder body (pass, "
                "... , bare return, raise NotImplementedError) - they "
                "define the name but do NOTHING:\n" + detail
                + "\n\nImplement each one fully and correctly. If one is "
                "truly unnecessary, remove it and every call to it. Reply "
                "with one ```path:<path> block per fixed file only - do not "
                "touch anything else."
            ),
        },
    ]
    text, model = engine._chat_with_fallback(run, "dev", model, fix_msgs, temperature)
    repaired: List[str] = []
    bodies: Dict[str, str] = {}
    order: List[str] = []
    for path, body in files:
        if path not in bodies:
            order.append(path)
        bodies[path] = body
    for new_path, new_body in extract_files(text):
        if new_path in bodies:
            bodies[new_path] = new_body
            repaired.append(new_path)
    if repaired:
        output = re.sub(r"```path:[^\n]*\n.*?```", "", output, flags=re.DOTALL).rstrip()
        output = output + "\n\n" + "\n\n".join(
            f"```path:{p}\n{bodies[p]}```" for p in order
        )
    remaining = stub_functions([(p, bodies[p]) for p in order])
    doc = (
        "# Stub-function check (SonarQube S1186 / pylint W0107)\n\n"
        "Stub functions found:\n" + detail + "\n\n"
        "Repaired files: " + (", ".join(repaired) or "none") + "\n"
        "Still stubs after the repair: "
        + ("none" if not remaining else ", ".join(f"{p}:{fn}" for p, fn in remaining))
        + "\n"
    )
    engine._save_artifact(run, "build", STUB_FILE, doc)
    if remaining:
        engine._activity(
            run,
            "فحص الدوال الفاضية: لسه فيه دوال فاضية بعد الإصلاح - "
            "متسجلة في 05n-stub-check.md",
        )
    return output, model


def register(gates: dict, hooks: dict, post_gates: dict) -> None:
    gates.setdefault("build", []).append(gate)
