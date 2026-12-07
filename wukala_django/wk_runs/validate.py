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

from wk_core.parse import extract_files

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
    # M141: accept CHANGES_REQUESTED too - parse_guided_verdict already
    # normalizes underscores, so validation must not reject (and burn a
    # retry on) a verdict the parser itself would read fine.
    return bool(re.search(r"Verdict:\s*(APPROVED|CHANGES[ _]REQUESTED)", text, re.IGNORECASE))


def _has_qa_verdict(text: str) -> bool:
    return bool(re.search(r"Verdict:\s*(PASS|FAIL)", text, re.IGNORECASE))


# M115: user-story quality gate. Generated user stories meet the acceptance
# quality criteria less often than human ones, regardless of model scale,
# while LLMs judge story quality reliably when given explicit criteria
# (Can LLMs Generate User Stories and Assess Their Quality?, arXiv:2507.15157).
# Our adaptation is a local, deterministic check of two of the PO prompt's own
# criteria, fed into the existing bounded Reflexion retry; it is not the
# paper's LLM-based assessment. Tolerant: no 'As a' story lines (e.g. a model
# that wrote Arabic stories) means nothing to judge, so it passes.
_STORY = re.compile(r"\bas an?\b[^\n]{0,200}\bI want\b[^\n]*", re.IGNORECASE)
_CRITERION = re.compile(r"\bwhen\b[^\n]*\bthen\b", re.IGNORECASE)


def _stories_have_benefit(text: str) -> bool:
    stories = _STORY.findall(text)
    return all(re.search(r"\bso that\b", st, re.IGNORECASE) for st in stories)


def _criteria_cover_stories(text: str) -> bool:
    stories = _STORY.findall(text)
    if not stories:
        return True
    return len(_CRITERION.findall(text)) >= len(stories)


# stage -> list of (arabic failure reason, predicate that passes when True)
_STAGE_CHECKS = {
    "product": [
        ("قصة مستخدم من غير 'so that' (الفايدة)", _stories_have_benefit),
        ("معايير القبول (when/then) أقل من عدد القصص", _criteria_cover_stories),
    ],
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
