"""Per-language code map, used during development (M41).

Grounding: the aider repo-map pattern (https://aider.chat/docs/repomap.html)
and RepoGraph (ICLR 2025, arXiv:2410.14684) - LLM agents navigate a codebase
through a compact structural map (files, classes, functions, imports)
instead of reading every raw file. The user asked for this as "graphee":
a local setup, one map per language, consulted by the tool while it builds.

Strict zero-install v1, pure python only (no tree-sitter wheels):
- Python files: real parsing via the stdlib `ast` module.
- JavaScript/TypeScript, PHP, Dart, Kotlin: tolerant regex extraction.

Framework-aware (user steering 1:54 AM - the maps are the most important
part): Django models and URL routes, Flask/FastAPI endpoints, React
components, Express/Laravel routes and Eloquent models, Flutter widgets,
and Android/Kotlin activities and composables are all called out
explicitly, not just classes and functions.

The map is deliberately compact - one line per symbol - so it can be
injected into prompts on modest local models without eating the context.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path
from typing import Dict, List

MAX_MAP_CHARS = 4000  # context budget on small local models
MAX_FILES = 60

_EXT_LANG: Dict[str, str] = {
    ".py": "python",
    ".js": "javascript",
    ".jsx": "javascript",
    ".ts": "typescript",
    ".tsx": "typescript",
    ".mjs": "javascript",
    ".php": "php",
    ".dart": "dart",
    ".kt": "kotlin",
    ".kts": "kotlin",
}

_SKIP_DIRS = {"__pycache__", "node_modules", ".git", "vendor", "venv", ".venv"}


def map_python(source: str) -> List[str]:
    """Symbols from real parsing: imports, classes (+methods), functions."""
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError, RecursionError):
        # M157: a stray null byte makes ast.parse raise ValueError (not
        # SyntaxError), and deeply nested generated code raises
        # RecursionError. Either one used to escape build_map() and kill the
        # stage that was only asking for a navigation aid.
        return ["  (unparseable python)"]
    lines: List[str] = []
    for node in tree.body:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            if isinstance(node, ast.Import):
                names = ", ".join(a.name for a in node.names)
            else:
                mod = node.module or ""
                names = f"{mod}: " + ", ".join(a.name for a in node.names)
            lines.append(f"  imports {names}")
        elif isinstance(node, ast.ClassDef):
            methods = [
                n.name
                for n in node.body
                if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
            ]
            bases = [ast.unparse(b) for b in node.bases] if node.bases else []
            if any("Model" in b for b in bases):
                # Django-style model: name the fields, they are the contract
                fields = []
                for n in node.body:
                    if isinstance(n, ast.Assign) and isinstance(n.value, ast.Call):
                        func = ast.unparse(n.value.func)
                        if "Field" in func:
                            fields.extend(ast.unparse(t) for t in n.targets)
                lines.append(
                    f"  model {node.name}(fields: {', '.join(fields)})"
                    if fields else f"  model {node.name}"
                )
                continue
            head = f"  class {node.name}"
            if bases:
                head += "(" + ", ".join(bases) + ")"
            lines.append(head)
            for m in methods:
                lines.append(f"    def {m}()")
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            args = ", ".join(a.arg for a in node.args.args)
            route = _route_from_decorators(node)
            if route:
                lines.append(f"  endpoint {route} -> {node.name}({args})")
            else:
                lines.append(f"  def {node.name}({args})")
        elif isinstance(node, ast.Expr) and isinstance(node.value, ast.Call):
            func = node.value.func
            fname = func.attr if isinstance(func, ast.Attribute) else (
                func.id if isinstance(func, ast.Name) else ""
            )
            if fname in ("path", "re_path") and node.value.args:
                first = node.value.args[0]
                if isinstance(first, ast.Constant):
                    view = (
                        ast.unparse(node.value.args[1])
                        if len(node.value.args) > 1 else "?"
                    )
                    lines.append(f"  route '{first.value}' -> {view}")
    return lines


_ROUTE_DECORATORS = {"get", "post", "put", "delete", "patch", "route", "websocket"}


def _route_from_decorators(node) -> str:
    """'GET /items' from @app.get('/items') / @router.post(...) / @app.route."""
    for dec in node.decorator_list:
        if not isinstance(dec, ast.Call):
            continue
        func = dec.func
        method = ""
        if isinstance(func, ast.Attribute) and func.attr.lower() in _ROUTE_DECORATORS:
            method = func.attr.upper()
        if not method:
            continue
        path = ""
        if dec.args and isinstance(dec.args[0], ast.Constant):
            path = str(dec.args[0].value)
        return f"{method} {path}".strip()
    return ""


_JS_PATTERNS = [
    (re.compile(r"(?:app|router)\.(get|post|put|delete|patch)\(\s*['\"]([^'\"]+)['\"]"), "endpoint {0} {1}"),
    (re.compile(r"^\s*(?:export\s+)?(?:default\s+)?function\s+([A-Z]\w*)\s*\(", re.M), "component {0}"),
    (re.compile(r"^\s*import\s+(.+?)\s+from\s+['\"](.+?)['\"]", re.M), "imports {1} ({0})"),
    (re.compile(r"^\s*(?:const|let|var)\s+(\w+)\s*=\s*require\(['\"](.+?)['\"]\)", re.M), "imports {1} ({0})"),
    (re.compile(r"^\s*(?:export\s+)?(?:abstract\s+)?class\s+(\w+)(?:\s+extends\s+(\w+))?", re.M), "class {0}"),
    (re.compile(r"^\s*(?:export\s+)?(?:async\s+)?function\s+(\w+)\s*\((.*?)\)", re.M), "def {0}({1})"),
    (re.compile(r"^\s*(?:export\s+)?const\s+(\w+)\s*=\s*(?:async\s*)?\((.*?)\)\s*=>", re.M), "def {0}({1})"),
]

_PHP_PATTERNS = [
    (re.compile(r"Route::(get|post|put|delete|patch)\(\s*['\"]([^'\"]+)['\"]"), "endpoint {0} {1}"),
    (re.compile(r"^\s*class\s+(\w+)\s+extends\s+Model\b", re.M), "model {0}"),
    (re.compile(r"^\s*use\s+([\w\\]+)", re.M), "imports {0}"),
    (re.compile(r"^\s*(?:abstract\s+|final\s+)?class\s+(\w+)(?:\s+extends\s+(\w+))?", re.M), "class {0}"),
    (re.compile(r"^\s*(?:public|private|protected)?\s*(?:static\s+)?function\s+(\w+)\s*\((.*?)\)", re.M), "def {0}({1})"),
]

_DART_PATTERNS = [
    (re.compile(r"^\s*import\s+['\"](.+?)['\"]", re.M), "imports {0}"),
    (re.compile(r"^\s*class\s+(\w+)\s+extends\s+(StatelessWidget|StatefulWidget)", re.M), "widget {0} ({1})"),
    (re.compile(r"^\s*(?:abstract\s+)?class\s+(?!\w+\s+extends\s+(?:StatelessWidget|StatefulWidget|State<))(\w+)(?:\s+extends\s+(\w+))?", re.M), "class {0}"),
    (re.compile(r"^\s*(?:[\w<>\[\]?]+\s+)?(\w+)\s*\((.*?)\)\s*(?:async\s*)?\{", re.M), "def {0}({1})"),
]

_KOTLIN_PATTERNS = [
    (re.compile(r"^\s*package\s+([\w.]+)", re.M), "package {0}"),
    (re.compile(r"^\s*import\s+([\w.]+)", re.M), "imports {0}"),
    (re.compile(r"class\s+(\w+)\s*:\s*[\w.]*(?:AppCompatActivity|ComponentActivity|Activity)\b", re.M), "activity {0}"),
    (re.compile(r"@Composable[\s\n]+fun\s+(\w+)\s*\((.*?)\)", re.M), "composable {0}({1})"),
    (re.compile(r"^\s*object\s+(\w+)", re.M), "object {0}"),
    (re.compile(r"^\s*(?:data\s+|sealed\s+)?class\s+(\w+)", re.M), "class {0}"),
    (re.compile(r"^\s*(?:override\s+)?fun\s+(\w+)\s*\((.*?)\)", re.M), "def {0}({1})"),
]

_REGEX_MAPS = {
    "javascript": _JS_PATTERNS,
    "typescript": _JS_PATTERNS,
    "php": _PHP_PATTERNS,
    "dart": _DART_PATTERNS,
    "kotlin": _KOTLIN_PATTERNS,
}


def map_with_regex(source: str, lang: str) -> List[str]:
    lines: List[str] = []
    for pattern, template in _REGEX_MAPS.get(lang, []):
        for match in pattern.finditer(source):
            groups = [g or "" for g in match.groups()]
            line = "  " + template.format(*groups)
            if line.endswith("()"):
                line = line[:-2]
            if line not in lines:
                lines.append(line)
    return lines


def map_file(path: Path, source: str) -> List[str]:
    lang = _EXT_LANG.get(path.suffix.lower())
    if lang == "python":
        return map_python(source)
    if lang == "kotlin":
        lines = map_with_regex(source, lang)
        # the generic class/fun patterns also match activities/composables;
        # keep only the specific line for those names
        special = {l.split()[1].split("(")[0] for l in lines
                   if l.startswith(("  activity ", "  composable "))}
        return [
            l for l in lines
            if not (l.startswith(("  class ", "  def "))
                    and l.split()[1].split("(")[0] in special)
        ]
    if lang in _REGEX_MAPS:
        return map_with_regex(source, lang)
    return []


def map_from_sources(sources: Dict[str, str], header: str = "") -> str:
    """Compact map from {relative_path: source}; '' when nothing mappable."""
    blocks: List[str] = []
    file_count = 0
    total = 0
    for rel in sorted(sources):
        if file_count >= MAX_FILES:
            blocks.append(f"... (map truncated at {MAX_FILES} files)")
            break
        try:
            symbols = map_file(Path(rel), sources[rel])
        except Exception:  # one bad file must never cost the whole map
            symbols = ["  (map failed)"]
        block = rel + ":\n" + ("\n".join(symbols) if symbols else "  (no symbols)")
        if total + len(block) > MAX_MAP_CHARS:
            blocks.append(f"... (map truncated at {MAX_MAP_CHARS} chars)")
            break
        blocks.append(block)
        total += len(block)
        file_count += 1
    if not blocks:
        return ""
    if not header:
        header = (
            f"CODE MAP of the current codebase ({file_count} files, "
            "RepoGraph-style navigation aid - trust this structure and open "
            "specific files only when needed):"
        )
    return header + "\n" + "\n\n".join(blocks)


def build_map(root: Path) -> str:
    """Compact repo map for a directory of code; '' when nothing mappable."""
    root = Path(root)
    if not root.is_dir():
        return ""
    sources: Dict[str, str] = {}
    for path in sorted(root.rglob("*")):
        if not path.is_file() or path.suffix.lower() not in _EXT_LANG:
            continue
        if any(part in _SKIP_DIRS for part in path.parts):
            continue
        try:
            sources[path.relative_to(root).as_posix()] = path.read_text(
                encoding="utf-8", errors="replace"
            )
        except OSError:
            continue
    return map_from_sources(sources)


def language_of(path: Path) -> str:
    return _EXT_LANG.get(Path(path).suffix.lower(), "")
