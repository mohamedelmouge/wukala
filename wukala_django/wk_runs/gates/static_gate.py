"""Execution-free static analysis of the deliverable (the static gate).

Two uses, both from the original pipeline:

- on the raw build draft (`draft_gate`, registered as a build gate): the
  cheapest component runs first and only a clean draft is allowed to
  trigger the expensive ones. Errors go back to the dev for a bounded
  redraft; a draft still broken after DRAFT_GATE_MAX_REDRAFTS proceeds
  anyway, so the gate can never introduce a new way for a run to fail.
  Every round is recorded in 05m-draft-gate.md.

- after QA (`run_after_qa`, called by the engine): the deliverable is
  analysed and 07b-static-gate.md is written; errors send the run back to
  the dev, bounded by MAX_FIX_ROUNDS.

The analysis itself is wk_runs/gates/staticgate.py, moved unchanged.
"""
from __future__ import annotations

import shutil

from wk_core.parse import extract_files

from .staticgate import analyze as gate_analyze
from .staticgate import errors_only as gate_errors
from .staticgate import format_report as gate_format

DRAFT_GATE_FILE = "05m-draft-gate.md"
STATIC_GATE_FILE = "07b-static-gate.md"
DRAFT_GATE_MAX_REDRAFTS = 2
MAX_FIX_ROUNDS = 3


def static_gate_on(config) -> bool:
    return bool(config.raw.get("pipeline", {}).get("static_gate", True))


def draft_gate(engine, run, stage, output, messages, model, temperature, ctx=None):
    if stage != "build" or not static_gate_on(engine.config):
        return output, model
    files = extract_files(output)
    if not files:
        return output, model
    system = messages[0]["content"]
    context_msgs = [m for m in messages[1:]]
    rounds: list = []
    for attempt in range(DRAFT_GATE_MAX_REDRAFTS + 1):
        scan = run.dir / ".draft-scan"
        shutil.rmtree(scan, ignore_errors=True)
        scan.mkdir(parents=True)
        for rel, content in files:
            fp = scan / rel
            fp.parent.mkdir(parents=True, exist_ok=True)
            fp.write_text(content, encoding="utf-8")
        errors = gate_errors(gate_analyze(scan))
        shutil.rmtree(scan, ignore_errors=True)
        if not errors:
            if rounds:
                doc = (
                    "# Draft static gate (FrugalGPT cascade, arXiv:2305.05176)\n\n"
                    + "\n\n".join(rounds)
                    + f"\n\nDraft clean after redraft {attempt} - expansion and "
                    "review proceed on the fixed draft.\n"
                )
                engine._save_artifact(run, "build", DRAFT_GATE_FILE, doc)
            return output, model
        rounds.append(f"## Round {attempt + 1}: {len(errors)} errors\n" + gate_format(errors))
        if attempt == DRAFT_GATE_MAX_REDRAFTS:
            break
        engine._activity(
            run,
            f"بوابة المسودة: {len(errors)} أخطاء في المسودة - المطور بيصلّحها قبل "
            f"التوسيع (جولة {attempt + 1})",
        )
        redraft_msgs = [
            {"role": "system", "content": system},
            *context_msgs,
            {"role": "assistant", "content": output},
            {
                "role": "user",
                "content": (
                    "STATIC ANALYSIS OF YOUR DRAFT found these structural errors "
                    "(broken imports, paths referenced but never written, unbalanced "
                    "braces). Rewrite the COMPLETE implementation with every error "
                    "fixed, same file-fence format:\n"
                    + gate_format(errors)
                ),
            },
        ]
        text, model = engine._chat_with_fallback(
            run, "dev", model, redraft_msgs, temperature
        )
        if text.strip() and extract_files(text):
            output = text
            files = extract_files(output)
        else:
            # an unparseable redraft: stop gating, the classic validation path
            # downstream knows how to handle it
            return output, model
    doc = (
        "# Draft static gate (FrugalGPT cascade, arXiv:2305.05176)\n\n"
        + "\n\n".join(rounds)
        + f"\n\nDraft still has errors after {DRAFT_GATE_MAX_REDRAFTS} redrafts - "
        "proceeding unchanged; review and the qa static gate decide.\n"
    )
    engine._save_artifact(run, "build", DRAFT_GATE_FILE, doc)
    return output, model


def run_after_qa(engine, run) -> tuple:
    """Analyse the deliverable after QA. Returns (errors, findings).

    Writes or removes 07b-static-gate.md and logs one Arabic line; the
    engine decides whether errors send the run back to the dev."""
    deliv = run.dir / "deliverable"
    gate_path = run.dir / STATIC_GATE_FILE
    findings = gate_analyze(deliv)
    errors = gate_errors(findings)
    if findings:
        gate_path.write_text(gate_format(findings), encoding="utf-8")
        engine._activity(
            run,
            f"البوابة الساكنة: {len(errors)} أخطاء و {len(findings) - len(errors)} "
            "تحذيرات (تحليل بدون تنفيذ)",
        )
    else:
        if gate_path.exists():
            gate_path.unlink()
        engine._activity(run, "البوابة الساكنة سليمة (تحليل بدون تنفيذ) ✅")
    return errors, findings


def register(gates: dict, hooks: dict, post_gates: dict) -> None:
    gates.setdefault("build", []).append(draft_gate)
