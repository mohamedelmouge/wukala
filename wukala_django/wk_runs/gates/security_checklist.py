"""Mohamed's 7-point security checklist on the build output (05o).

Ported from the original pipeline (M81, OWASP Top 10): secrets in env files,
object-level authorization, server-side input validation, parameterized SQL,
pinned dependencies, DEBUG off in production, optional security tooling when
installed. M72's steering gate flags dangerous CALLS; this gate checks the
project's security POSTURE - the two never overlap. Fully local scan, one
bounded dev repair, never blocks a run: whatever stays flagged is recorded in
05o-security-checklist.md with an Arabic summary the client report picks up.
The artifact is always written, even when clean, so the report can carry the
security line.
"""
from __future__ import annotations

import re
from typing import Dict, List

from wk_core.parse import extract_files

from .staticgate import optional_security_scanners, security_checklist

SEC_CHECKLIST_FILE = "05o-security-checklist.md"

ADVISORY_SEC_CHECKS = frozenset({"no_rate_limiting"})


def _on(config) -> bool:
    return bool(config.raw.get("pipeline", {}).get("security_checklist", True))


def gate(engine, run, stage, output, messages, model, temperature, ctx=None):
    if stage != "build" or not _on(engine.config):
        return output, model
    files = extract_files(output)
    findings = security_checklist(files) if files else []
    repaired: List[str] = []
    to_fix = [f for f in findings if f.check not in ADVISORY_SEC_CHECKS]
    remaining = to_fix
    if to_fix:
        detail = "\n".join(f.render() for f in to_fix)
        engine._activity(
            run,
            f"فحص الأمان: {len(findings)} ملاحظة من قايمة OWASP - المطور بيصلح",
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
                    "SECURITY CHECKLIST (OWASP Top 10). The static scan flagged:\n"
                    + detail
                    + "\n\nFix every finding with the local fix it names: secrets, "
                    "DEBUG, ALLOWED_HOSTS and database credentials come from "
                    "os.environ (add a .env.example documenting every variable); SQL "
                    "is always parameterized; querysets are filtered by request.user; "
                    "request data is validated with a Form or Serializer; dependencies "
                    "are pinned with ==; password-reset tokens come from secrets, only "
                    "their hash is stored, they expire in 10-15 minutes and work once; "
                    "passwords use Django's hashers. If a flag truly contradicts the "
                    "task, leave that line and add one comment saying why. Reply with "
                    "one ```path:<path> block per changed file only - new files such as "
                    ".env.example are welcome."
                ),
            },
        ]
        text, model = engine._chat_with_fallback(run, "dev", model, fix_msgs, temperature)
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
            repaired.append(new_path)
        if repaired:
            output = re.sub(r"```path:[^\n]*\n.*?```", "", output, flags=re.DOTALL).rstrip()
            output = (
                output
                + "\n\n"
                + "\n\n".join(f"```path:{p}\n{bodies[p]}```" for p in order)
            )
        files = [(p, bodies[p]) for p in order]
        remaining = [
            f for f in security_checklist(files) if f.check not in ADVISORY_SEC_CHECKS
        ]
    scanners = optional_security_scanners(files)
    advisories = (
        [f for f in security_checklist(files) if f.check in ADVISORY_SEC_CHECKS]
        if files
        else []
    )
    lines = [
        "# Security checklist (Mohamed's 7 points, OWASP Top 10)",
        "",
        "1. secrets in env files | 2. object-level authorization | "
        "3. server-side input validation | 4. parameterized SQL only | "
        "5. pinned dependencies | 6. DEBUG off in production | "
        "7. optional security tooling when installed",
        "",
        "## Findings",
    ]
    if findings:
        lines += [f"- {f.render()}" for f in findings]
    else:
        lines.append("- (none - the project is clean)")
    lines += [
        "",
        "## Repair",
        "Repaired files: " + (", ".join(repaired) or "none"),
        "Remaining after the repair: "
        + ("none" if not remaining else "; ".join(f.render() for f in remaining)),
        "",
        "## Advisories (recorded, not auto-repaired)",
    ]
    if advisories:
        lines += [f"- {f.render()}" for f in advisories]
    else:
        lines.append("- (none)")
    lines += ["", "## Optional external scanners (run only when installed)"]
    lines += ["- " + s for s in scanners]
    lines += ["", "## ملخص بالعربي"]
    if remaining:
        lines += [f"- {f.message_ar}" for f in remaining]
    elif to_fix:
        lines.append(
            f"- كانت فيه {len(to_fix)} ملاحظة أمان واتصلحت كلها قبل التسليم"
        )
    if advisories:
        lines += [f"- {f.message_ar}" for f in advisories]
    if not remaining and not to_fix and not advisories:
        lines.append(
            "- فحص الأمان سليم: المشروع عدّى على قايمة OWASP السبع نقاط من غير ملاحظات"
        )
    engine._save_artifact(run, "build", SEC_CHECKLIST_FILE, "\n".join(lines))
    if remaining:
        engine._activity(
            run, "فحص الأمان: لسه فيه ملاحظات بعد الإصلاح - متسجلة في 05o-security-checklist.md"
        )
    elif to_fix:
        engine._activity(run, "فحص الأمان: كل الملاحظات اتصلحت")
    elif advisories:
        engine._activity(
            run, "فحص الأمان: فيه ملاحظات استرشادية متسجلة في 05o-security-checklist.md"
        )
    else:
        engine._activity(run, "فحص الأمان: المشروع نضيف من قايمة OWASP")
    return output, model


def register(gates: dict, hooks: dict, post_gates: dict) -> None:
    gates.setdefault("build", []).append(gate)
