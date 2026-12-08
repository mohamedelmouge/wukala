"""Test-presence check (07d): the degenerate case of the adequacy rule
(mutation testing, Petrovic et al., arXiv:2102.11378 - M84).

A QA verdict with NO test file at all: validation requires files plus a
Verdict line, and the test-depth gate deepens the tests that exist - but a
QA output carrying only source files and a "PASS" slips past both, and with
execution off by default "PASS" is then the model's word alone. One bounded
QA repair; never blocks. `pipeline.test_presence: false` opts out.
"""
from __future__ import annotations

import re
from typing import Dict, List

from wk_core.llm import Message
from wk_core.parse import extract_files, has_test_file

PRESENCE_FILE = "07d-test-presence.md"


def _on(config) -> bool:
    raw = config.raw.get("pipeline") or {}
    return bool(raw.get("test_presence", True))


def gate(engine, run, stage, output, messages, model, temperature, ctx=None):
    if stage != "qa" or not _on(engine.config):
        return output, model
    files = extract_files(output)
    if not files or has_test_file(files):
        return output, model
    detail = ", ".join(p for p, _ in files)
    engine._activity(
        run,
        "فحص وجود اختبارات: مهندس الجودة حكم من غير أي ملف اختبار - "
        "بيكتب اختبارات حقيقية",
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
                "TEST PRESENCE CHECK (test adequacy). Your QA output "
                "contains NO test file - only: " + detail + ". A "
                "verdict without tests proves nothing; with code "
                "execution off by default, a PASS is your word "
                "alone. Write real tests for the deliverable and "
                "re-emit your COMPLETE QA output with at least one "
                "test file (test_*.py or similar) and the Verdict "
                "line."
            ),
        },
    ]
    text, model = engine._chat_with_fallback(run, "qa", model, fix_msgs, temperature)
    repaired = False
    bodies: Dict[str, str] = {}
    order: List[str] = []
    for path, body in files:
        if path not in bodies:
            order.append(path)
        bodies[path] = body
    for new_path, new_body in extract_files(text):
        if new_path not in bodies:
            order.append(new_path)
        bodies[new_path] = new_body
        repaired = True
    if repaired and text.strip():
        output = re.sub(r"```path:[^\n]*\n.*?```", "", output, flags=re.DOTALL).rstrip()
        tail = "\n\n".join(f"```path:{p}\n{bodies[p]}```" for p in order)
        output = output + "\n\n" + tail
    has_tests = has_test_file([(p, bodies[p]) for p in order])
    doc = (
        "# Test-presence check (adequacy, arXiv:2102.11378)\n\n"
        "QA output had no test file; files present: " + detail + "\n"
        "Repair attempted: " + ("yes" if repaired else "no") + "\n"
        "Test file present after the repair: " + ("yes" if has_tests else "no") + "\n"
    )
    engine._save_artifact(run, "qa", PRESENCE_FILE, doc)
    if has_tests:
        engine._activity(run, "فحص وجود اختبارات: فيه اختبارات حقيقية دلوقتي")
    else:
        engine._activity(
            run,
            "فحص وجود اختبارات: لسه مفيش ملف اختبار بعد الإصلاح - "
            "متسجل في 07d-test-presence.md",
        )
    return output, model


def register(gates: dict, hooks: dict, post_gates: dict) -> None:
    gates.setdefault("qa", []).append(gate)
