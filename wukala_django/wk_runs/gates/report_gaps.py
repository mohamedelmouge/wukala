"""The client report never hides an unfinished thing the run itself
recorded (M114).

The gaps come from the run's own files - the skipped test log, the static
gate report, the README check, the accessibility audit, the product-fit
check, leftover validation failures - never from the model's word, and
they are appended under one fixed heading. Deterministic, zero model
calls.

(Background, no method reused: overstated task success is the most common
unfaithful-report type in real coding-agent work, arXiv:2611.25760; failed
attempts and open risks vanishing from reports, arXiv:2610.20003. Neither
paper's detector is used, so its numbers do not transfer.)
"""
from __future__ import annotations

import re

KNOWN_GAPS_HEADING = "## حدود معروفة (من سجلات الجولة نفسها، مش من كلام الموديل)"


def known_gaps_on(config) -> bool:
    """`pipeline.known_gaps: false` drops the section (the original's toggle)."""
    return bool(config.raw.get("pipeline", {}).get("known_gaps", True))


def known_gaps(run) -> list:
    """Unfinished or unverified things this run's own files record."""
    gaps: list = []
    run_dir = run.dir
    log = run_dir / "08-test-results.txt"
    try:
        if log.is_file() and "SKIPPED:" in log.read_text(encoding="utf-8"):
            gaps.append("الاختبارات المولّدة ما اتنفذتش (SKIPPED) - مفيش تأكيد إن الكود شغال")
    except OSError:
        pass
    if (run_dir / "07b-static-gate.md").is_file():
        gaps.append("البوابة الساكنة سابت ملاحظات (07b-static-gate.md)")
    if (run_dir / "08a-readme-check.md").is_file():
        gaps.append("الـ README بيشاور على ملفات مش موجودة (08a-readme-check.md)")
    if (run_dir / "08c-a11y-audit.md").is_file():
        gaps.append("واجهة الـ HTML فيها ملاحظات إتاحة (08c-a11y-audit.md)")
    fit = run_dir / "05p-product-fit.md"
    try:
        if fit.is_file():
            m = re.search(r"Fit:\s*(YES|PARTIAL|NO)", fit.read_text(encoding="utf-8"), re.I)
            if m and m.group(1).upper() != "YES":
                gaps.append(
                    f"فحص ملاءمة المنتج للـ MVP طلع {m.group(1).upper()} (05p-product-fit.md)"
                )
    except OSError:
        pass
    # a check that crashed and was skipped is not a check that passed: the
    # client report says so, so a missing artifact is never silent
    try:
        log = (run_dir / "00-activity.log").read_text(encoding="utf-8", errors="replace")
    except OSError:
        log = ""
    crashed = sorted(
        {
            line.split("فحص ", 1)[1].split(" وقع", 1)[0].strip()
            for line in log.splitlines()
            if "وقع (" in line and "فحص" in line
        }
    )
    for name in crashed:
        if name:
            gaps.append(f"فحص {name} وقع واتخطى - محتاج مراجعة يدوية")
    for rec in run.stages.all():
        if rec.key != "report" and rec.validation_failures:
            gaps.append(
                f"مرحلة {rec.key} خلصت وفيها ملاحظات تحقق متبقية: "
                + "؛ ".join(rec.validation_failures[:2])
            )
    return gaps


def gate(engine, run, stage, output, messages, model, temperature, ctx=None):
    if not known_gaps_on(engine.config):
        return output, model
    gaps = known_gaps(run)
    if not gaps or KNOWN_GAPS_HEADING in output:
        return output, model
    engine._activity(run, f"التقرير: اتضاف قسم حدود معروفة ({len(gaps)})")
    return (
        output.rstrip()
        + f"\n\n{KNOWN_GAPS_HEADING}\n"
        + "\n".join(f"- {g}" for g in gaps)
        + "\n"
    ), model


def register(gates: dict, hooks: dict, post_gates: dict) -> None:
    gates.setdefault("report", []).append(gate)
