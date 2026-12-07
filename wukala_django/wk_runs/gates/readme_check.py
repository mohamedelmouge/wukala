"""README/deliverable consistency (M71, READU - arXiv:2607.15780).

The README is the first thing the client runs; a small model happily
writes `python main.py` when the entry point is app.py, or
`pip install -r requirements.txt` with no requirements file. The gate
scans only the README's commands (fenced blocks and inline code), and
every referenced file must exist in the deliverable or among the
packaging files the stage emitted. Drift costs one targeted repair; a run
is never blocked - whatever stays broken is written to
08a-readme-check.md, which also feeds the report's known-gaps section.

Paper: arXiv:2607.15780 (READU). Method reused: the internal
consistency idea only; the model call is the same role's fallback chain.
"""
from __future__ import annotations

import re
from pathlib import Path

from wk_core.parse import extract_files

README_CHECK_FILE = "08a-readme-check.md"
SKIP_DIRS = {"__pycache__", ".pytest_cache", ".git", "node_modules", ".venv", "venv"}

_CODE_RE = re.compile(r"```[^\n]*\n(.*?)```|`([^`\n]+)`", re.DOTALL)
_PATH_RE = re.compile(
    r"(?<![\w./-])([\w][\w./-]*\.(?:py|txt|md|js|jsx|ts|tsx|json|"
    r"toml|cfg|ini|html|css|sh|yml|yaml))(?![\w/-])"
)


def readme_check_on(config) -> bool:
    return bool(config.raw.get("pipeline", {}).get("readme_check", True))


def readme_references(readme_text: str) -> list:
    """File paths referenced in the README's commands, in first-appearance
    order. Only fenced blocks and inline `code` spans are scanned - prose
    never counts - and URLs and absolute paths are skipped."""
    refs: list = []
    for m in _CODE_RE.finditer(readme_text):
        span = m.group(1) if m.group(1) is not None else m.group(2)
        for tok in _PATH_RE.findall(span):
            if "://" in tok or tok.startswith("/"):
                continue
            if tok.startswith("./"):
                tok = tok[2:]
            if tok not in refs:
                refs.append(tok)
    return refs


def deliverable_paths(run) -> set:
    """Relative paths and basenames of every file in the deliverable."""
    paths: set = set()
    deliv = run.dir / "deliverable"
    if deliv.exists():
        for p in deliv.rglob("*"):
            if p.is_file() and not any(part in SKIP_DIRS for part in p.parts):
                paths.add(p.relative_to(deliv).as_posix())
                paths.add(p.name)
    return paths


def gate(engine, run, stage, output, messages, model, temperature, ctx=None):
    if stage != "delivery" or not readme_check_on(engine.config):
        return output, model
    refs = readme_references(output)
    if not refs:
        return output, model

    def known_paths(text: str) -> set:
        known = deliverable_paths(run)
        for p, _ in extract_files(text):
            known.add(p)
            known.add(Path(p).name)
        return known

    missing = [r for r in refs if r not in known_paths(output)]
    repaired = False
    if missing:
        rev_msgs = messages + [
            {"role": "assistant", "content": output},
            {
                "role": "user",
                "content": (
                    "README CHECK FAILED (documentation consistency). These files "
                    "are referenced in your instructions but do not exist in the "
                    "deliverable: " + ", ".join(missing) + ". Point the instructions "
                    "at the real files (exact paths), add any missing packaging file "
                    "(like requirements.txt), or drop the stale reference. Re-emit "
                    "ALL packaging files in full."
                ),
            },
        ]
        engine._activity(
            run,
            "فحص التعليمات: ملفات مش موجودة في التسليم ("
            + ", ".join(missing)
            + ") - التسليم بيصلح",
        )
        text, model = engine._chat_with_fallback(
            run, "devops", model, rev_msgs, temperature
        )
        if text.strip() and extract_files(text):
            output = text
            repaired = True
            known = known_paths(output)
            missing = [r for r in readme_references(output) if r not in known]
    lines = ["# README check (READU, arXiv:2607.15780)", ""]
    for r in refs:
        lines.append(f"- {r}: {'exists' if r not in missing else 'MISSING'}")
    lines += ["", "README repaired by the gate: " + ("yes" if repaired else "no")]
    engine._save_artifact(run, "delivery", README_CHECK_FILE, "\n".join(lines))
    if missing:
        engine._activity(
            run, "فحص التعليمات: لسه فيه مراجع ناقصة بعد الإصلاح - مسجل في 08a ومكملين"
        )
    elif repaired:
        engine._activity(run, "فحص التعليمات: كل المراجع سليمة بعد الإصلاح")
    return output, model


def register(gates: dict, hooks: dict, post_gates: dict) -> None:
    gates.setdefault("delivery", []).append(gate)
