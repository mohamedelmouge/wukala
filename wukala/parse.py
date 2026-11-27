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
from typing import List, Tuple

_FENCE_RE = re.compile(r"```([^\n`]*)\n(.*?)```", re.DOTALL)
_PATH_INFO_RE = re.compile(r"^path[:=]\s*(\S+)", re.IGNORECASE)
_PATH_FIRSTLINE_RE = re.compile(r"^(?:#|//|--)\s*path[:=]\s*(\S+)\s*$", re.IGNORECASE)

_SAFE_PATH_RE = re.compile(r"^[\w./-]+$")


def _sanitize(path: str) -> str:
    path = path.strip().lstrip("./")
    if not path or ".." in path.split("/") or not _SAFE_PATH_RE.match(path):
        return "unnamed.txt"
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


def strip_verdict(text: str) -> str:
    for line in reversed(text.splitlines()):
        if line.strip().lower().startswith("verdict:"):
            return line.split(":", 1)[1].strip()
    return ""


def verdict_passed(verdict: str, positive: str) -> bool:
    return verdict.upper().startswith(positive.upper())
