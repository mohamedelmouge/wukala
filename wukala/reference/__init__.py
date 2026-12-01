"""Vetted reference code for the basics every program needs (M131).

Today: login / signup / logout / private pages, per stack (django, flask,
fastapi). Each stack folder holds real code and its own tests (files end in
.ref so they are data, not importable modules or collected tests). The tests
in tests/test_reference_auth.py copy a stack into a temp project and run its
tests, so the reference is proven every time the suite runs.

Used two ways:
- the pipeline puts the code in the dev's prompt (and a short property list in
  design and review) when the idea needs accounts and the stack has a reference;
- `wukala reference [stack] [--out DIR]` lists or copies the files.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Dict, List

ROOT = Path(__file__).resolve().parent
AUTH_RE = re.compile(
    r"(?i)log.?in|sign.?in|sign.?up|regist|authenticat|\bauth\b|password|user accounts?|"
    r"\baccounts?\b|\broles?\b|permission|"
    r"تسجيل (?:ال)?دخول|تسجيل خروج|حسابات (?:ال)?مستخدم|مستخدمين|باسورد|كلمة (?:ال)?(?:سر|مرور)|صلاحيات|اشتراك"
)


def stacks() -> List[str]:
    return sorted(p.name for p in ROOT.iterdir() if p.is_dir() and not p.name.startswith("_") and p.name != "__pycache__")


def has_reference(stack: str) -> bool:
    return bool(stack) and (ROOT / stack).is_dir()


def needs_auth(idea: str) -> bool:
    return bool(AUTH_RE.search(idea or ""))


def files(stack: str, include_tests: bool = True) -> Dict[str, str]:
    """{relative target path: content}, with the .ref suffix removed."""
    base = ROOT / stack
    out: Dict[str, str] = {}
    for p in sorted(base.rglob("*.ref")):
        rel = p.relative_to(base).as_posix()[: -len(".ref")]
        if not include_tests and Path(rel).name.startswith("test"):
            continue
        out[rel] = p.read_text(encoding="utf-8")
    return out


def properties(stack: str) -> str:
    p = ROOT / stack / "PROPERTIES.txt"
    return p.read_text(encoding="utf-8").strip() if p.exists() else ""


def prompt_text(stack: str, idea: str, stage: str) -> str:
    """The reference message for a pipeline stage, or "" when not applicable."""
    if not has_reference(stack) or not needs_auth(idea):
        return ""
    props = properties(stack)
    if stage in ("design", "review", "qa"):
        return (
            "AUTH REFERENCE (vetted pattern for this stack; the build must keep every "
            "property below):\n" + props
        )
    if stage == "build":
        body = "\n\n".join(
            f"```path:{rel}\n{text.rstrip()}\n```"
            for rel, text in files(stack, include_tests=False).items()
        )
        return (
            "AUTH REFERENCE (vetted, tested pattern for login/signup/logout; adapt names to "
            "the product but keep EVERY security property. Do not invent your own password "
            "storage or session handling):\n" + props + "\n\nREFERENCE FILES:\n" + body
        )
    return ""


def copy_to(stack: str, out_dir: Path) -> List[str]:
    written = []
    for rel, text in files(stack).items():
        target = (Path(out_dir) / rel).resolve()
        if not target.is_relative_to(Path(out_dir).resolve()):
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
        written.append(rel)
    return written
