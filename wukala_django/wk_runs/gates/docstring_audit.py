"""Docstring completeness audit of the delivered code (08b).

Ported from the original pipeline (M109): a local, model-free check over the
delivered Python with ast. Public functions, async functions and classes are
counted; a missing docstring, or a function docstring that never names one of
its parameters, is a gap. Reports and changes nothing, never blocks a run.
"""
from __future__ import annotations

import ast
from typing import List

DOCSTRING_FILE = "08b-docstring-audit.md"


def audit(root) -> tuple:
    """(total, documented, complete, gaps) for the delivered code."""
    if not root.is_dir():
        return 0, 0, 0, []
    total = documented = complete = 0
    gaps: List[str] = []
    for path in sorted(root.rglob("*.py")):
        rel = path.relative_to(root).as_posix()
        if rel.startswith("tests/") or "/tests/" in rel or path.name.startswith("test_"):
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except (SyntaxError, ValueError, OSError):
            continue
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                continue
            if node.name.startswith("_"):
                continue
            total += 1
            doc = ast.get_docstring(node)
            if not doc:
                gaps.append(f"- {rel}:{node.lineno} `{node.name}`: بدون docstring")
                continue
            documented += 1
            if isinstance(node, ast.ClassDef):
                complete += 1
                continue
            names = [
                a.arg
                for a in node.args.args + node.args.kwonlyargs
                if a.arg not in ("self", "cls")
            ]
            miss = [n for n in names if n not in doc]
            if miss:
                gaps.append(
                    f"- {rel}:{node.lineno} `{node.name}`: الـ docstring "
                    f"مش بتذكر: {', '.join(miss)}"
                )
            else:
                complete += 1
    return total, documented, complete, gaps


def gate(engine, run, stage, output, messages, model, temperature, ctx=None):
    if stage != "delivery":
        return output, model
    if not bool(engine.config.raw.get("pipeline", {}).get("docstring_audit", True)):
        return output, model
    total, documented, complete, gaps = audit(run.dir / "deliverable")
    if not total:
        return output, model
    report = (
        "# فحص اكتمال التوثيق (docstrings)\n\n"
        f"- عام (public): {total}\n"
        f"- موثّق: {documented}\n"
        f"- موثّق بالكامل (كل المعاملات مذكورة): {complete}\n\n"
    )
    report += ("## الفجوات\n" + "\n".join(gaps[:40]) + "\n") if gaps else "مفيش فجوات.\n"
    engine._save_artifact(run, "delivery", DOCSTRING_FILE, report)
    engine._activity(
        run, f"فحص التوثيق: {complete}/{total} دوال وكلاسات موثّقة بالكامل (08b)"
    )
    return output, model


def register(gates: dict, hooks: dict, post_gates: dict) -> None:
    post_gates.setdefault("delivery", []).append(gate)
