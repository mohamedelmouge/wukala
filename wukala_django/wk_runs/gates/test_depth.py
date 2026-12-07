"""Test-depth check (M79, mutation-testing adequacy - arXiv:2102.11378).

A test function with no real assertion, or only a constant one like
`assert True`, kills zero mutants: the suite passes while verifying
nothing. Small models emit exactly those tests when they run out of
steam, so the QA verdict would be a fake quality signal in the shipped
deliverable. The check is a fully local AST scan of the QA output's test
files; shallow tests go back to the QA engineer for one bounded repair.
A run is never blocked; whatever stays shallow is recorded in
07c-test-depth.md. pipeline.test_depth: false opts out.
"""
from __future__ import annotations

import re

from wk_core.parse import extract_files

from .staticgate import shallow_test_functions

TEST_DEPTH_FILE = "07c-test-depth.md"


def test_depth_on(config) -> bool:
    return bool(config.raw.get("pipeline", {}).get("test_depth", True))


def gate(engine, run, stage, output, messages, model, temperature, ctx=None):
    if stage != "qa" or not test_depth_on(engine.config):
        return output, model
    files = extract_files(output)
    shallow = shallow_test_functions(files)
    if not shallow:
        return output, model
    detail = "\n".join(f"- {p}: {fn}()" for p, fn in shallow)
    engine._activity(
        run,
        f"عمق الاختبارات: {len(shallow)} اختبارات من غير تأكيدات حقيقية - مهندس الجودة بيصلحها",
    )
    system = messages[0]["content"]
    context_msgs = [m for m in messages[1:]]
    fix_msgs = [
        {"role": "system", "content": system},
        *context_msgs,
        {"role": "assistant", "content": output},
        {
            "role": "user",
            "content": (
                "TEST DEPTH CHECK (mutation-testing adequacy, arXiv:2102.11378). "
                "These test functions contain no real assertion - a constant "
                "assertion like `assert True` kills no mutants and verifies "
                "nothing:\n" + detail + "\n\nRewrite the COMPLETE content of each "
                "listed test file with real assertions that check the behavior the "
                "design's contract promises. Reply with one ```path:<path> block per "
                "fixed file only - do not touch anything else."
            ),
        },
    ]
    text, model = engine._chat_with_fallback(run, "qa", model, fix_msgs, temperature)
    repaired: list = []
    bodies: dict = {}
    order: list = []
    for path, body in files:
        if path not in bodies:
            order.append(path)
        bodies[path] = body
    for new_path, new_body in extract_files(text):
        if new_path in bodies:
            bodies[new_path] = new_body
            repaired.append(new_path)
    if repaired:
        rebuilt_files = [(p, bodies[p]) for p in order]
        output = re.sub(r"```path:[^\n]*\n.*?```", "", output, flags=re.DOTALL).rstrip()
        output = output + "\n\n" + "\n\n".join(
            f"```path:{p}\n{b}```" for p, b in rebuilt_files
        )
    remaining = shallow_test_functions([(p, bodies[p]) for p in order])
    doc = (
        "# Test-depth check (mutation testing, arXiv:2102.11378)\n\n"
        "Shallow tests found:\n" + detail + "\n\n"
        "Repaired files: " + (", ".join(repaired) or "none") + "\n"
        "Still shallow after the repair: "
        + ("none" if not remaining else ", ".join(f"{p}:{fn}" for p, fn in remaining))
        + "\n"
    )
    engine._save_artifact(run, "qa", TEST_DEPTH_FILE, doc)
    if remaining:
        engine._activity(
            run,
            "عمق الاختبارات: لسه فيه اختبارات ضحلة بعد الإصلاح - متسجلة في 07c-test-depth.md",
        )
    return output, model


def register(gates: dict, hooks: dict, post_gates: dict) -> None:
    gates.setdefault("qa", []).append(gate)
