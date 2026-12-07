"""The security audit runs itself after QA (M161).

The delivered project is audited at the end of the QA stage and the report
lands in the run folder (11-security-audit.md/.json). It never blocks or
fails a run, and it never edits the deliverable: an audit bug is a
skipped audit, not a failed run. pipeline.security_audit: false opts out.
"""
from __future__ import annotations


def security_audit_on(config) -> bool:
    return bool(config.raw.get("pipeline", {}).get("security_audit", True))


def gate(engine, run, stage, output, messages, model, temperature, ctx=None):
    if stage != "qa" or not security_audit_on(engine.config):
        return output, model
    from wk_runs import audit  # module attribute, so a patched run_audit is honored

    deliv = run.dir / "deliverable"
    if not deliv.is_dir():
        return output, model
    try:
        result = audit.run_audit(deliv)
        audit.write_outputs(result, run.dir)
        engine._activity(run, audit.summary_line(result))
    except Exception as exc:  # noqa: BLE001 - an audit bug must not fail a run
        engine._activity(
            run, f"الفحص الأمني اتخطى: حصل خطأ ({type(exc).__name__}) - الجولة كملت عادي"
        )
    return output, model


def register(gates: dict, hooks: dict, post_gates: dict) -> None:
    gates.setdefault("qa", []).append(gate)
