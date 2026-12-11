"""wukala bench (M122): pipeline output vs a single-prompt baseline.

The user's goal is a tool that beats a plain one-prompt answer from a
model. This module makes that gap measurable instead of felt: the SAME
model gets the idea in ONE prompt (the baseline), and both that output
and the pipeline's deliverable/ go through the SAME deterministic
scorecard built from gates the pipeline already owns (static gate, stub
gate M80, test depth M79, security checklist, a11y lint M118).

Honest limits: the scorecard counts mechanical defects, it does not judge
whether the app is good. Zero model calls except the one baseline call.
Methodology idea (compare against a matched single-call baseline rather
than against nothing) is my adaptation; no paper's numbers are claimed.
"""

from __future__ import annotations

import ast
import shutil
import tempfile
from pathlib import Path
from typing import Dict, List

from .gates import staticgate
from .a11y import audit_deliverable
from wk_core.parse import extract_files

BASELINE_SYSTEM = (
    "You are a senior software engineer. Build the whole project the client "
    "asks for. Reply with every file as a fenced code block whose info string "
    "is path=<relative path>, e.g. ```path=app/main.py ... ```."
)


def write_files(files, root: Path) -> None:
    for rel, body in files:
        dest = root / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(body, encoding="utf-8")


def _read_all(root: Path):
    out = []
    for p in sorted(root.rglob("*")):
        if p.is_file() and p.suffix.lower() in (
            ".py", ".js", ".jsx", ".ts", ".tsx", ".html", ".md", ".json", ".css", ".php", ".dart"
        ):
            try:
                out.append((p.relative_to(root).as_posix(), p.read_text(encoding="utf-8")))
            except (OSError, ValueError):
                pass
    return out


def scorecard(root: Path) -> Dict[str, int]:
    """Lower is better for every *_defects / issues number."""
    root = Path(root)
    files = _read_all(root)
    py = [(p, b) for p, b in files if p.endswith(".py")]
    syntax = 0
    for _p, body in py:
        try:
            ast.parse(body)
        except SyntaxError:
            syntax += 1
        except (ValueError, RecursionError):
            # M160: a null byte in a file (ValueError) or an expression
            # nested past the parser limit (RecursionError) is a real
            # defect in that file, but it used to kill the whole bench
            # with a traceback instead of counting one bad file.
            syntax += 1
    gate_errors = len(staticgate.errors_only(staticgate.analyze(root)))
    is_test = lambda p: Path(p).name.startswith("test_") or Path(p).name.endswith("_test.py")
    tests = [p for p, _ in py if is_test(p)]
    return {
        "files": len(files),
        "python_files": len(py),
        "syntax_errors": syntax,
        "gate_errors": gate_errors,
        "stub_functions": len(staticgate.stub_functions(py)),
        "shallow_tests": len(staticgate.shallow_test_functions(py)),
        "security_findings": len(staticgate.security_checklist(py)),
        "a11y_findings": len(audit_deliverable(root)),
        "has_tests": 1 if tests else 0,
        "has_readme": 1 if any(p.lower() == "readme.md" for p, _ in files) else 0,
    }


_BAD = ("syntax_errors", "gate_errors", "stub_functions", "shallow_tests",
        "security_findings", "a11y_findings")
_GOOD = ("has_tests", "has_readme")


def defects(card: Dict[str, int]) -> int:
    missing = sum(1 for k in _GOOD if not card.get(k))
    return sum(card.get(k, 0) for k in _BAD) + missing


def baseline_deliverable(llm, model: str, idea: str, dest: Path) -> int:
    """One model call, no pipeline. Returns the number of files parsed."""
    out = llm.chat(
        model,
        [{"role": "system", "content": BASELINE_SYSTEM},
         {"role": "user", "content": idea}],
        temperature=0.2,
    )
    files = extract_files(out)
    write_files(files, dest)
    return len(files)


def compare(pipeline_card: Dict[str, int], baseline_card: Dict[str, int]) -> str:
    """Arabic comparison table (markdown)."""
    labels = {
        "files": "عدد الملفات", "python_files": "ملفات بايثون",
        "syntax_errors": "أخطاء صياغة", "gate_errors": "أخطاء فحص ثابت",
        "stub_functions": "دوال فاضية (stub)", "shallow_tests": "اختبارات سطحية",
        "security_findings": "ملاحظات أمان", "a11y_findings": "ملاحظات إتاحة",
        "has_tests": "فيه اختبارات", "has_readme": "فيه README",
    }
    lines = ["| المقياس | الأداة (pipeline) | برومبت واحد |", "|---|---|---|"]
    for k, ar in labels.items():
        lines.append(f"| {ar} | {pipeline_card.get(k, 0)} | {baseline_card.get(k, 0)} |")
    dp, db = defects(pipeline_card), defects(baseline_card)
    lines.append(f"| **إجمالي العيوب (أقل أحسن)** | **{dp}** | **{db}** |")
    verdict = (
        "الأداة أنضف من البرومبت الواحد على الفحوصات الميكانيكية." if dp < db
        else "تعادل على الفحوصات الميكانيكية." if dp == db
        else "البرومبت الواحد طلع أنضف هنا: ده فجوة نشتغل عليها."
    )
    lines += ["", verdict,
              "تنبيه: ده عدّ لعيوب ميكانيكية فقط، مش حكم على جودة التطبيق."]
    return "\n".join(lines) + "\n"


def _write_report(path: Path, text: str) -> None:
    """Write-then-rename (M160): a crash mid-write left a truncated report."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    from wk_core.fsutil import replace_with_retry

    replace_with_retry(tmp, path)


NO_DELIVERABLE = (
    "التشغيلة دي مفيهاش ملفات في مجلد deliverable، فمفيش حاجة نقارنها.\n"
    "شوف هي وقفت فين في 00-activity.log جوّه مجلد التشغيلة،\n"
    "وشغّل المقارنة تاني بعد ما التشغيلة تخلص.\n"
)


def run_bench(llm, config, idea: str, run_dir: Path, out_path: Path = None) -> str:
    """Score an existing run's deliverable against a one-call baseline."""
    run_dir = Path(run_dir)
    deliv = run_dir / "deliverable"
    out_path = Path(out_path) if out_path else (run_dir / "10-bench-vs-single-prompt.md")
    # M160: a run that failed before delivery used to score as a nearly
    # clean card (no files = no gate errors) and print a comparison table
    # that read like a verdict. Say plainly there is nothing to compare,
    # and skip the baseline model call.
    has_files = deliv.is_dir() and any(p.is_file() for p in deliv.rglob("*"))
    if not has_files:
        _write_report(out_path, NO_DELIVERABLE)
        return NO_DELIVERABLE
    tmp = Path(tempfile.mkdtemp(prefix="wukala-bench-"))
    try:
        baseline_deliverable(llm, config.model_for("dev"), idea, tmp)
        text = compare(scorecard(deliv), scorecard(tmp))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    _write_report(out_path, "# مقارنة: الأداة مقابل برومبت واحد\n\n" + text)
    return text
