"""Local accessibility lint of the delivered HTML (M118).

Grounding: arXiv:2503.15885 (Human or LLM? A Comparative Study on Accessible
Code Generation Capability) finds LLMs handle basic features (alternative
text, contrast) better than complex ones and that feedback-driven repair
(their FeedA11y) beats plain prompting. This module is the cheap, honest
slice: a deterministic lint with the stdlib HTML parser, report-only. It is
NOT FeedA11y (no repair loop) and its gains do not transfer. Zero model
calls. Checks: img without alt; form control without any label; a full HTML
document without lang; Arabic text in a full document without dir="rtl".
"""

from __future__ import annotations

from html.parser import HTMLParser
from pathlib import Path
from typing import List, Tuple
import re

_SKIP_INPUT_TYPES = {"hidden", "submit", "button", "reset", "image"}
_ARABIC = re.compile(r"[\u0600-\u06FF]")


class _Lint(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.findings: List[str] = []
        self.label_for: set = set()
        self.controls: List[Tuple[str, dict, bool]] = []
        self._label_depth = 0
        self.has_html = False
        self.html_attrs: dict = {}
        self.body_attrs: dict = {}
        self.arabic = 0

    def handle_starttag(self, tag, attrs):
        a = {k: (v or "") for k, v in attrs}
        if tag == "html":
            self.has_html = True
            self.html_attrs = a
        elif tag == "body":
            self.body_attrs = a
        elif tag == "label":
            self._label_depth += 1
            if a.get("for"):
                self.label_for.add(a["for"])
        elif tag == "img":
            if "alt" not in a:
                self.findings.append("صورة (img) من غير alt")
        elif tag in ("input", "select", "textarea"):
            if tag == "input" and a.get("type", "text").lower() in _SKIP_INPUT_TYPES:
                return
            self.controls.append((tag, a, self._label_depth > 0))

    def handle_endtag(self, tag):
        if tag == "label" and self._label_depth:
            self._label_depth -= 1

    def handle_data(self, data):
        self.arabic += len(_ARABIC.findall(data))

    def finish(self) -> List[str]:
        for tag, a, wrapped in self.controls:
            if wrapped or a.get("aria-label") or a.get("aria-labelledby") or a.get("title"):
                continue
            if a.get("id") and a["id"] in self.label_for:
                continue
            self.findings.append(f"حقل ({tag}) من غير label")
        if self.has_html:
            if not self.html_attrs.get("lang"):
                self.findings.append("وسم html من غير lang")
            rtl = "rtl" in (
                self.html_attrs.get("dir", "") + self.body_attrs.get("dir", "")
            ).lower()
            if self.arabic >= 10 and not rtl:
                self.findings.append('الصفحة فيها نص عربي من غير dir="rtl"')
        return self.findings


def lint_html(text: str) -> List[str]:
    p = _Lint()
    try:
        p.feed(text)
        p.close()
    except Exception:
        return []
    return p.finish()


def audit_deliverable(root: Path) -> List[Tuple[str, str]]:
    """Return (relative path, finding) pairs for every HTML file."""
    out: List[Tuple[str, str]] = []
    if not root.is_dir():
        return out
    for path in sorted(root.rglob("*.html")):
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, ValueError):
            continue
        rel = path.relative_to(root).as_posix()
        seen = set()
        for f in lint_html(text):
            if f not in seen:
                seen.add(f)
                out.append((rel, f))
    return out
