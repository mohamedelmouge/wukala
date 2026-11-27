"""Structured stage-output validation (M40).

Technique: Reflexion (Shinn et al., 2023, arXiv:2303.11366) - instead of
accepting whatever a stage produced (or crashing the run), each stage's
output is checked against explicit structural criteria. Failures are fed
back to the same role as natural-language feedback and the stage retries,
a bounded number of times. Whatever remains after the last retry is kept
and recorded on the stage record - never silently treated as clean.

The checks are structural, not stylistic: required markers the downstream
pipeline itself depends on (a review without a Verdict line cannot be
parsed, a build without a `path:` file block yields no code), plus a
minimum substance bar and an apology/refusal detector.
"""

from __future__ import annotations

import re
from typing import Callable, List

from .parse import extract_files

# prose stages must say something of substance (chars, stripped)
_MIN_LEN = {
    "research": 50,
    "product": 50,
    "sprint": 50,
    "design": 50,
    "report": 50,
}

_APOLOGY = re.compile(
    r"^\s*(i('m| am) sorry|i cannot|i can't|as an ai|عذراً|عذرا|لا أستطيع|لا استطيع)",
    re.IGNORECASE,
)


def _has_files(text: str) -> bool:
    return bool(extract_files(text))


def _has_review_verdict(text: str) -> bool:
    return bool(re.search(r"Verdict:\s*(APPROVED|CHANGES REQUESTED)", text, re.IGNORECASE))


def _has_qa_verdict(text: str) -> bool:
    return bool(re.search(r"Verdict:\s*(PASS|FAIL)", text, re.IGNORECASE))


# stage -> list of (arabic failure reason, predicate that passes when True)
_STAGE_CHECKS = {
    "build": [
        ("مخرجات البرمجة بدون ملفات كود (path: blocks)", _has_files),
    ],
    "review": [
        ("المراجعة بدون سطر Verdict قابل للقراءة", _has_review_verdict),
    ],
    "qa": [
        ("مخرجات الاختبار بدون ملفات اختبار (path: blocks)", _has_files),
        ("الاختبار بدون سطر Verdict (PASS/FAIL)", _has_qa_verdict),
    ],
    "delivery": [
        ("التسليم بدون ملف README (path: block)", _has_files),
    ],
}


def validate_stage_output(stage: str, output: str) -> List[str]:
    """Return a list of Arabic failure reasons; empty means the output passes."""
    failures: List[str] = []
    text = (output or "").strip()
    min_len = _MIN_LEN.get(stage, 0)
    if min_len and len(text) < min_len:
        failures.append(f"المخرجات أقصر من اللازم ({len(text)} حرف، المطلوب {min_len}+)")
    if _APOLOGY.search(text):
        failures.append("المخرجات اعتذار/رفض من الموديل بدل الشغل المطلوب")
    for reason, check in _STAGE_CHECKS.get(stage, []):
        try:
            ok = check(text)
        except Exception:
            ok = False
        if not ok:
            failures.append(reason)
    return failures
