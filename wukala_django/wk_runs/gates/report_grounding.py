"""Every file the client report mentions must exist (M83, ALCE citation
recall - arXiv:2305.14627).

The client report is the run's user-facing surface and a small local
reporter invents file names. The deterministic part of citation recall:
every path-like token in the report must name a real deliverable file or
a real run artifact. One bounded reporter repair; a run is never blocked -
whatever stays phantom is recorded in 09a-report-grounding.md.

Paper: arXiv:2305.14627 (ALCE). Method reused: the citation-recall idea
only; the check here is a local name check, not their metric.
"""
from __future__ import annotations

import re
from typing import List, Set

REPORT_GROUNDING_FILE = "09a-report-grounding.md"

REPORT_PATH_RE = re.compile(
    r"`([^`\s]+)`"
    r"|(?<![\w/.])([\w][\w./-]*\.(?:py|jsx?|tsx?|html?|css|json|ya?ml"
    r"|toml|txt|md|sql|env|sh|php|dart|kt|ini|cfg|example))\b"
)
CODE_EXTS = (
    ".py", ".js", ".jsx", ".ts", ".tsx", ".html", ".htm", ".css",
    ".json", ".yml", ".yaml", ".toml", ".txt", ".md", ".sql", ".env",
    ".sh", ".php", ".dart", ".kt", ".ini", ".cfg", ".example",
)


def phantom_report_paths(report_text: str, real_names: Set[str]) -> List[str]:
    """Path-like tokens in the report that name no real file.

    real_names holds deliverable relative paths, deliverable basenames and
    run-artifact basenames. Backticked tokens count only with "/" or a code
    extension; bare tokens need a code extension. URLs never count.
    """
    found: List[str] = []
    seen: Set[str] = set()
    for match in REPORT_PATH_RE.finditer(report_text or ""):
        token = (match.group(1) or match.group(2) or "").strip()
        token = token.strip("(),;:\"'")
        if not token or "://" in token or token.startswith("www."):
            continue
        base = token.split("/")[-1]
        if "." not in base or not base.endswith(CODE_EXTS):
            continue
        if token in real_names or base in real_names:
            continue
        if token not in seen:
            seen.add(token)
            found.append(token)
    return found


def report_grounding_on(config) -> bool:
    return bool(config.raw.get("pipeline", {}).get("report_grounding", True))


def gate(engine, run, stage, output, messages, model, temperature, ctx=None):
    if stage != "report" or not report_grounding_on(engine.config):
        return output, model
    deliv = run.dir / "deliverable"
    real: Set[str] = set()
    if deliv.exists():
        for f in deliv.rglob("*"):
            if f.is_file():
                real.add(f.relative_to(deliv).as_posix())
                real.add(f.name)
    for f in run.dir.glob("*.md"):
        real.add(f.name)
    phantoms = phantom_report_paths(output, real)
    repaired = False
    if phantoms:
        engine._activity(
            run,
            f"فحص التقرير: التقرير بيذكر {len(phantoms)} ملف مش موجود في التسليم - المراسل بيصحح",
        )
        listing = ", ".join(sorted(real)[:40])
        fix_msgs = messages + [
            {"role": "assistant", "content": output},
            {
                "role": "user",
                "content": (
                    "REPORT GROUNDING (attribution check, ALCE). You mentioned files "
                    "that do NOT exist: " + ", ".join(phantoms) + ". The real files "
                    "are: " + listing + ". Rewrite the COMPLETE report mentioning "
                    "only real files - same language, same structure."
                ),
            },
        ]
        text, model = engine._chat_with_fallback(
            run, "reporter", model, fix_msgs, temperature
        )
        if text.strip():
            output = text
            repaired = True
            phantoms = phantom_report_paths(output, real)
    lines = ["# Report grounding (ALCE citation recall, arXiv:2305.14627)", ""]
    if phantoms:
        lines += ["Phantom files still mentioned after the check:"] + [
            f"- {p}" for p in phantoms
        ]
    else:
        lines.append("- (no phantom files - every mention is real)")
    lines.append("")
    lines.append("Report rewritten by the gate: " + ("yes" if repaired else "no"))
    engine._save_artifact(run, "report", REPORT_GROUNDING_FILE, "\n".join(lines))
    if phantoms:
        engine._activity(
            run,
            "فحص التقرير: لسه فيه ملفات مش موجودة بعد التصحيح - متسجلة في 09a-report-grounding.md",
        )
    elif repaired:
        engine._activity(run, "فحص التقرير: التقرير اتصحح")
    return output, model


def register(gates: dict, hooks: dict, post_gates: dict) -> None:
    gates.setdefault("report", []).append(gate)
