"""Extract files from agent output.

Agents emit files as fenced code blocks whose info string is
`path:<relative/path>`, e.g.

    ```path:src/main.py
    print("hi")
    ```

Small local models deviate from the format regularly, so the parser is
deliberately tolerant: it also accepts `path=<x>`, `# path: x` as the first
line of a plain block, and falls back to a single main.py when the dev
stage produced code but no parseable block.
"""

from __future__ import annotations

import re
import json
from typing import List, Optional, Tuple  # M141: Optional was used unimported

_FENCE_RE = re.compile(r"```([^\n`]*)\n(.*?)```", re.DOTALL)
_PATH_INFO_RE = re.compile(r"^path[:=]\s*(\S+)", re.IGNORECASE)
_PATH_FIRSTLINE_RE = re.compile(r"^(?:#|//|--)\s*path[:=]\s*(\S+)\s*$", re.IGNORECASE)

_SAFE_PATH_RE = re.compile(r"^[\w./-]+$")
# M128: a model-written .git/config or hook runs code the moment the user
# runs git in the deliverable; ssh/gnupg dirs are credential locations.
_FORBIDDEN_DIRS = {".git", ".hg", ".svn", ".ssh", ".gnupg"}


def _sanitize(path: str) -> str:
    # M81: keep dotfiles (.env.example survives); still no traversal,
    # no absolute paths.
    path = path.strip().lstrip("/")
    while path.startswith("./"):
        path = path[2:]
    parts = [x for x in path.split("/") if x]
    if (
        not path
        or ".." in parts
        or not _SAFE_PATH_RE.match(path)
        or any(x.lower() in _FORBIDDEN_DIRS for x in parts)
    ):
        return "unnamed.txt"
    path = "/".join(parts)
    return path


def extract_files(text: str) -> List[Tuple[str, str]]:
    files: List[Tuple[str, str]] = []
    for info, body in _FENCE_RE.findall(text):
        path = None
        m = _PATH_INFO_RE.match(info.strip())
        if m:
            path = m.group(1)
        else:
            lines = body.splitlines()
            if lines:
                fm = _PATH_FIRSTLINE_RE.match(lines[0].strip())
                if fm:
                    path = fm.group(1)
                    body = "\n".join(lines[1:])
        if path:
            files.append((_sanitize(path), body.rstrip() + "\n"))
    return files


def parse_guided_critique(text: str) -> Tuple[Optional[bool], str]:
    """Parse a guided self-critique reply into (problems_found, critique).

    Same constrained-decoding approach as the verdict (Outlines,
    arXiv:2307.09702): the model answers with one JSON object
    {"problems_found": true|false, "critique": "..."}.
    Returns (None, "") when the text is not such an object (older servers
    without response_format fall back to prose) - the caller then keeps
    the classic behavior and always runs the rewrite. A missing
    problems_found key counts as True (safe: the rewrite still runs).
    """
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end <= start:
        return None, ""
    try:
        data = json.loads(text[start : end + 1])
    except (ValueError, TypeError):
        return None, ""
    if not isinstance(data, dict):
        return None, ""
    if "problems_found" not in data and "critique" not in data:
        return None, ""
    found = data.get("problems_found", True)
    return bool(found), str(data.get("critique", ""))


def parse_guided_verdict(text: str) -> Tuple[str, str]:
    """Parse a guided-decoding verdict reply into (verdict, feedback).

    Constrained decoding (Outlines, Willard & Louf, arXiv:2307.09702)
    makes the model answer with one JSON object:
    {"verdict": "APPROVED"|"CHANGES REQUESTED", "feedback": "..."}.
    Returns ("", "") when the text is not such an object - the caller
    then falls back to the classic verdict parser. Tolerates ```json
    fences and prose around the object.
    """
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end <= start:
        return "", ""
    try:
        data = json.loads(text[start : end + 1])
    except (ValueError, TypeError):
        return "", ""
    if not isinstance(data, dict):
        return "", ""
    verdict = str(data.get("verdict", "")).upper().replace("_", " ").strip()
    if verdict.startswith("APPROVED"):
        verdict = "APPROVED"
    elif verdict.startswith("CHANGES REQUESTED"):
        verdict = "CHANGES REQUESTED"
    else:
        return "", ""
    feedback = str(data.get("feedback", "")).strip()
    return verdict, feedback


def strip_verdict(text: str) -> str:
    for line in reversed(text.splitlines()):
        if line.strip().lower().startswith("verdict:"):
            return line.split(":", 1)[1].strip()
    return ""


def verdict_passed(verdict: str, positive: str) -> bool:
    return verdict.upper().startswith(positive.upper())
