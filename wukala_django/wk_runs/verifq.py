"""Targeted verification questions over generated Python code (M63).

Chain of Targeted Verification Questions (CTV), Nguyen et al.,
arXiv:2405.13932: instead of asking a model to "check the code" (an
open-ended reflection small models handle badly), walk the AST of each
generated Python file, find nodes that commonly host LLM bug patterns,
and ask one concrete question per node. A localized yes/no question is
exactly what a small local model can answer reliably.

Pure stdlib (ast), no execution - the security posture holds: this reads
generated code, it never runs it.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass
from typing import List, Tuple

from wk_core.parse import extract_files

MAX_QUESTIONS = 5


@dataclass
class Question:
    path: str
    line: int
    text: str


def _mutable_default_questions(tree: ast.AST, path: str) -> List[Question]:
    out: List[Question] = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        defaults = list(node.args.defaults) + [
            d for d in node.args.kw_defaults if d is not None
        ]
        for d in defaults:
            mutable = isinstance(d, (ast.List, ast.Dict, ast.Set)) or (
                isinstance(d, ast.Call)
                and isinstance(d.func, ast.Name)
                and d.func.id in {"list", "dict", "set"}
            )
            if mutable:
                out.append(
                    Question(
                        path,
                        node.lineno,
                        f"Function `{node.name}` in {path}:{node.lineno} has "
                        "a mutable default argument. If the default is ever "
                        "mutated, every later call shares the same object - "
                        "is the default mutated or stored anywhere?",
                    )
                )
                break  # one question per function is enough
    return out


def _bare_except_questions(tree: ast.AST, path: str) -> List[Question]:
    out: List[Question] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.ExceptHandler):
            continue
        swallows = len(node.body) == 1 and isinstance(node.body[0], ast.Pass)
        if node.type is None or swallows:
            kind = (
                "a bare `except:`"
                if node.type is None
                else "an `except` block that silently `pass`es"
            )
            out.append(
                Question(
                    path,
                    node.lineno,
                    f"{path}:{node.lineno} has {kind}. Every error - "
                    "including bugs and KeyboardInterrupt - is swallowed "
                    "silently. Should errors be caught more narrowly, "
                    "logged, or re-raised?",
                )
            )
    return out


def _none_equality_questions(tree: ast.AST, path: str) -> List[Question]:
    out: List[Question] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Compare):
            continue
        for op, comp in zip(node.ops, node.comparators):
            if (
                isinstance(op, (ast.Eq, ast.NotEq))
                and isinstance(comp, ast.Constant)
                and comp.value is None
            ):
                out.append(
                    Question(
                        path,
                        node.lineno,
                        f"{path}:{node.lineno} compares a value to None with "
                        f"'{'==' if isinstance(op, ast.Eq) else '!='}'. "
                        "Identity ('is None') is the correct and faster "
                        "check; '==' calls __eq__ which user classes can "
                        "override. Is value comparison really intended?",
                    )
                )
    return out


def _open_without_with_questions(tree: ast.AST, path: str) -> List[Question]:
    out: List[Question] = []
    with_items = {
        id(item.context_expr)
        for node in ast.walk(tree)
        if isinstance(node, (ast.With, ast.AsyncWith))
        for item in node.items
    }
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "open"
            and id(node) not in with_items
        ):
            out.append(
                Question(
                    path,
                    node.lineno,
                    f"{path}:{node.lineno} calls open() outside a 'with' "
                    "block. If an exception hits before close(), the file "
                    "handle leaks. Is the handle guaranteed to be closed "
                    "on every path?",
                )
            )
    return out


def targeted_questions(build_output: str) -> List[Question]:
    """Up to MAX_QUESTIONS targeted questions for the generated Python.

    Empty when the build has no Python files, no parseable file, or no
    bug-prone nodes - in those cases the caller makes no model calls.
    Unparseable Python is skipped: the static gate and the reviewer own
    syntax-level problems; this layer asks about behavior.
    """
    questions: List[Question] = []
    for path, body in extract_files(build_output):
        if not path.endswith(".py"):
            continue
        try:
            tree = ast.parse(body)
        except SyntaxError:
            continue
        except (ValueError, RecursionError):
            continue  # M160: null byte / too deep is one unparseable file
        questions.extend(_mutable_default_questions(tree, path))
        questions.extend(_bare_except_questions(tree, path))
        questions.extend(_none_equality_questions(tree, path))
        questions.extend(_open_without_with_questions(tree, path))
        if len(questions) >= MAX_QUESTIONS:
            break
    return questions[:MAX_QUESTIONS]


def render_questions(questions: List[Question]) -> str:
    return "\n".join(f"Q{i + 1}: {q.text}" for i, q in enumerate(questions))


def parse_answers(text: str, count: int) -> List[Tuple[int, bool]]:
    """(question_index, is_bug) pairs the model answered NO to.

    Accepts 'Q2: NO ...' lines; unparseable answers are ignored (treated
    as not-a-bug), so a confused model can only skip a repair, never
    trigger a wrong one.
    """
    import re

    bugs: List[Tuple[int, bool]] = []
    for m in re.finditer(r"Q(\d+)\s*[:.)]\s*(YES|NO)\b", text, re.IGNORECASE):
        idx = int(m.group(1)) - 1
        if 0 <= idx < count and m.group(2).upper() == "NO":
            bugs.append((idx, True))
    return bugs
