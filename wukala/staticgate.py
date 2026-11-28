"""Execution-free static analysis gate for generated deliverables.

Grounded in self-repair research (Olausson et al., "Is Self-Repair a
Silver Bullet for Code Generation?", arXiv:2306.09896, ICLR 2024): when
code execution is unavailable - and in wukala it is OFF by default for
safety - repair feedback must come from static signals instead. The gate
reads the deliverable and reports interface mismatches an interpreter or
compiler would catch, without running anything.

Only near-zero-false-positive checks are ERRORS, and only errors trigger
a fix round:

- Python: syntax errors (ast.parse); imports that match a sibling module
  file but reference a name that module does not define; relative imports
  whose target module file is missing.
- JS/TS: relative imports (./ or ../) or require() calls that resolve to
  no file in the deliverable.
- PHP: require/include of a literal relative path that resolves to no file.
- Dart: import/part of a literal path (not dart: or package:) that resolves
  to no file.

Anything a file does NOT reference is never flagged, so third-party
packages (django, react, fastapi...) are never touched. Brace-balance
mismatches in C-like languages are reported as WARNINGS only: recorded in
the artifact, never looping the build (string/comment stripping is
heuristic and not worth burning fix rounds on).
"""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

CODE_EXTS = {
    ".py", ".js", ".jsx", ".ts", ".tsx", ".php", ".dart", ".kt", ".kts",
}
_JS_EXTS = ["", ".js", ".jsx", ".ts", ".tsx", ".json", ".mjs"]
_JS_INDEX = ["/index.js", "/index.jsx", "/index.ts", "/index.tsx"]
_C_LIKE = {".js", ".jsx", ".ts", ".tsx", ".php", ".dart", ".kt", ".kts"}


@dataclass
class Finding:
    severity: str  # "error" | "warning"
    path: str      # deliverable-relative, posix style
    line: int
    message: str

    def render(self) -> str:
        return f"[{self.severity}] {self.path}:{self.line}: {self.message}"


# ---------------------------------------------------------------------------
# file discovery


def _code_files(root: Path) -> List[Path]:
    files: List[Path] = []
    for p in sorted(root.rglob("*")):
        if p.is_file() and p.suffix.lower() in CODE_EXTS:
            files.append(p)
    return files


def _rel(root: Path, p: Path) -> str:
    return p.relative_to(root).as_posix()


# ---------------------------------------------------------------------------
# python checks


def _module_names(tree: ast.AST) -> Set[str]:
    """Top-level names a module defines (classes, functions, assigns, imports)."""
    names: Set[str] = set()
    for node in getattr(tree, "body", []):
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            names.add(node.name)
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                for inner in ast.walk(target):
                    if isinstance(inner, ast.Name):
                        names.add(inner.id)
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            names.add(node.target.id)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                names.add(alias.asname or alias.name.split(".")[0])
    return names


def _python_stem_index(root: Path, py_files: List[Path]) -> Dict[str, List[Path]]:
    """Module stem -> files with that stem, for sibling/root resolution."""
    index: Dict[str, List[Path]] = {}
    for p in py_files:
        index.setdefault(p.stem, []).append(p)
    return index


def _resolve_py_module(
    root: Path,
    index: Dict[str, List[Path]],
    source: Path,
    level: int,
    module: Optional[str],
) -> Optional[Path]:
    """Resolve an import to a deliverable file, or None when it is not local.

    Only resolves to files that actually exist in the deliverable - an
    import that matches nothing local is assumed third-party and is never
    flagged.
    """
    if level > 0:
        base = source.parent
        for _ in range(level - 1):
            base = base.parent
        if module:
            first = module.split(".")[0]
            for cand in (base / f"{first}.py", base / first / "__init__.py"):
                if cand.is_file():
                    return cand
            return None
        # "from . import X": resolve to the package directory itself
        return base if base.is_dir() else None
    if module:
        first = module.split(".")[0]
        cands = index.get(first, [])
        same_dir = [c for c in cands if c.parent == source.parent]
        at_root = [c for c in cands if c.parent == root]
        if same_dir:
            return same_dir[0]
        if at_root:
            return at_root[0]
        pkg = source.parent / first / "__init__.py"
        if pkg.is_file():
            return pkg
    return None


def _check_python(root: Path, py_files: List[Path]) -> List[Finding]:
    findings: List[Finding] = []
    index = _python_stem_index(root, py_files)
    trees: Dict[Path, ast.AST] = {}
    for p in py_files:
        rel = _rel(root, p)
        try:
            trees[p] = ast.parse(p.read_text(encoding="utf-8", errors="replace"))
        except SyntaxError as exc:
            findings.append(
                Finding("error", rel, exc.lineno or 1, f"syntax error: {exc.msg}")
            )
    for p, tree in trees.items():
        rel = _rel(root, p)
        for node in ast.walk(tree):
            # plain `import x` needs no name check: when x matches a sibling
            # module the import itself resolves, and when it does not we
            # assume third-party and never flag it.
            if isinstance(node, ast.Import):
                continue
            if isinstance(node, ast.ImportFrom):
                target = _resolve_py_module(root, index, p, node.level, node.module)
                mod_display = ("." * node.level) + (node.module or "")
                if node.level > 0 and target is None:
                    # relative import that matches no deliverable file
                    names = ", ".join(a.name for a in node.names)
                    findings.append(
                        Finding(
                            "error",
                            rel,
                            node.lineno,
                            f"relative import 'from {mod_display} import {names}' "
                            "matches no file in the deliverable",
                        )
                    )
                    continue
                if target is None:
                    continue  # third-party: never flagged
                if node.level > 0 and not node.module and target.is_dir():
                    # from . import store -> store.py must exist alongside
                    for alias in node.names:
                        sib = target / f"{alias.name}.py"
                        sibpkg = target / alias.name / "__init__.py"
                        if not (sib.is_file() or sibpkg.is_file()):
                            findings.append(
                                Finding(
                                    "error",
                                    rel,
                                    node.lineno,
                                    f"'from . import {alias.name}' - no sibling "
                                    f"module {alias.name}.py in the deliverable",
                                )
                            )
                    continue
                if target == p:
                    continue  # self-import edge, ignore
                target_tree = trees.get(target)
                if target_tree is None:
                    continue  # target itself has a syntax error, already reported
                defined = _module_names(target_tree)
                for alias in node.names:
                    if alias.name == "*":
                        continue
                    if alias.name not in defined:
                        findings.append(
                            Finding(
                                "error",
                                rel,
                                node.lineno,
                                f"imports '{alias.name}' from "
                                f"'{_rel(root, target)}', which does not define it "
                                f"(defines: {', '.join(sorted(defined)) or 'nothing'})",
                            )
                        )
    return findings


# ---------------------------------------------------------------------------
# js/ts, php, dart path checks


_JS_IMPORT_RE = re.compile(
    r"""(?:import\s[^'"]*?from\s*|import\s*|require\(\s*)['"]([^'"]+)['"]"""
)
_PHP_REQUIRE_RE = re.compile(
    r"""(?:require|include)(?:_once)?\s*\(?\s*['"]([^'"]+)['"]"""
)
_DART_IMPORT_RE = re.compile(r"""(?:import|part)\s+['"]([^'"]+)['"]""")


def _resolve_js(base: Path, spec: str) -> bool:
    if not spec.startswith("."):
        return True  # bare specifier: node_modules, never flagged
    target = base / spec
    for cand in [*[Path(str(target) + ext) for ext in _JS_EXTS],
                 *[Path(str(target) + suffix) for suffix in _JS_INDEX]]:
        if cand.is_file():
            return True
    return False


def _check_paths(root: Path, files: List[Path]) -> List[Finding]:
    findings: List[Finding] = []
    for p in files:
        rel = _rel(root, p)
        ext = p.suffix.lower()
        try:
            text = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if ext in {".js", ".jsx", ".ts", ".tsx"}:
            for m in _JS_IMPORT_RE.finditer(text):
                spec = m.group(1)
                if spec.startswith(".") and not _resolve_js(p.parent, spec):
                    line = text.count("\n", 0, m.start()) + 1
                    findings.append(
                        Finding(
                            "error",
                            rel,
                            line,
                            f"relative import '{spec}' resolves to no file "
                            "in the deliverable",
                        )
                    )
        elif ext == ".php":
            for m in _PHP_REQUIRE_RE.finditer(text):
                spec = m.group(1)
                if "://" in spec:
                    continue
                if not (p.parent / spec).is_file():
                    line = text.count("\n", 0, m.start()) + 1
                    findings.append(
                        Finding(
                            "error",
                            rel,
                            line,
                            f"require/include '{spec}' resolves to no file "
                            "in the deliverable",
                        )
                    )
        elif ext == ".dart":
            for m in _DART_IMPORT_RE.finditer(text):
                spec = m.group(1)
                if spec.startswith(("dart:", "package:")):
                    continue
                if not (p.parent / spec).is_file():
                    line = text.count("\n", 0, m.start()) + 1
                    findings.append(
                        Finding(
                            "error",
                            rel,
                            line,
                            f"dart import '{spec}' resolves to no file "
                            "in the deliverable",
                        )
                    )
    return findings


# ---------------------------------------------------------------------------
# brace balance (warnings only, C-like languages)


def _brace_balance(text: str) -> int:
    """Net { minus } after stripping comments and string literals."""
    out: List[str] = []
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        nxt = text[i + 1] if i + 1 < n else ""
        if ch == "/" and nxt == "/":
            j = text.find("\n", i)
            i = n if j == -1 else j
        elif ch == "/" and nxt == "*":
            j = text.find("*/", i + 2)
            i = n if j == -1 else j + 2
        elif ch in "'\"`":
            j = i + 1
            while j < n:
                if text[j] == "\\":
                    j += 2
                    continue
                if text[j] == ch:
                    break
                j += 1
            i = j + 1
        else:
            out.append(ch)
            i += 1
    stripped = "".join(out)
    return stripped.count("{") - stripped.count("}")


def _check_braces(root: Path, files: List[Path]) -> List[Finding]:
    findings: List[Finding] = []
    for p in files:
        if p.suffix.lower() not in _C_LIKE:
            continue
        try:
            text = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        net = _brace_balance(text)
        if net != 0:
            findings.append(
                Finding(
                    "warning",
                    _rel(root, p),
                    1,
                    f"unbalanced braces (net {net:+d}); heuristic check, "
                    "verify by reading the file",
                )
            )
    return findings


# ---------------------------------------------------------------------------
# public API


def analyze(root: Path) -> List[Finding]:
    """Run every gate check over the deliverable directory."""
    root = Path(root)
    if not root.is_dir():
        return []
    files = _code_files(root)
    py_files = [p for p in files if p.suffix.lower() == ".py"]
    findings: List[Finding] = []
    findings.extend(_check_python(root, py_files))
    findings.extend(_check_paths(root, files))
    findings.extend(_check_braces(root, files))
    findings.sort(key=lambda f: (f.severity != "error", f.path, f.line))
    return findings


def errors_only(findings: List[Finding]) -> List[Finding]:
    return [f for f in findings if f.severity == "error"]


def format_report(findings: List[Finding]) -> str:
    """Markdown artifact body for 07b-static-gate.md."""
    errs = errors_only(findings)
    warns = [f for f in findings if f.severity == "warning"]
    lines = [
        "# Static Gate Report (execution-free analysis)",
        "",
        "No code was executed for these findings; they come from reading the",
        "code the way a compiler/interpreter front-end would (self-repair",
        "feedback signal; Olausson et al., arXiv:2306.09896).",
        "",
        f"- errors: {len(errs)}",
        f"- warnings: {len(warns)}",
        "",
    ]
    if errs:
        lines.append("## Errors (trigger a fix round)")
        lines += [f"- {f.render()}" for f in errs]
        lines.append("")
    if warns:
        lines.append("## Warnings (advisory only)")
        lines += [f"- {f.render()}" for f in warns]
        lines.append("")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# M79: test-depth check (mutation-testing adequacy - Petrović et al.,
# arXiv:2102.11378). Mutation analysis is the strongest test-adequacy
# criterion: a test that cannot kill any mutant verifies nothing. The
# degenerate case is deterministic to catch without executing anything:
# a test function with NO real assertion (or only a constant one like
# `assert True`) kills zero mutants by construction. Small models emit
# exactly these when they run out of steam on the test file.

_ASSERTION_CTX_MANAGERS = ("raises", "warns", "deprecated_call")


def _has_real_assertion(func: ast.AST) -> bool:
    for n in ast.walk(func):
        if isinstance(n, ast.Assert):
            t = n.test
            if isinstance(t, ast.Constant) and bool(t.value):
                continue  # assert True / assert 1 verifies nothing
            return True
        if isinstance(n, ast.Call):
            f = n.func
            if isinstance(f, ast.Attribute) and f.attr.startswith("assert"):
                return True  # self.assertEqual(...) and friends
            if isinstance(f, ast.Name) and f.id.startswith("assert"):
                return True
        if isinstance(n, (ast.With, ast.AsyncWith)):
            for item in n.items:
                call = item.context_expr
                if isinstance(call, ast.Call):
                    cf = call.func
                    if (
                        isinstance(cf, ast.Attribute)
                        and cf.attr in _ASSERTION_CTX_MANAGERS
                    ):
                        return True  # with pytest.raises(...)
    return False


def shallow_test_functions(files) -> List[Tuple[str, str]]:
    """(path, test function) pairs with no real assertion.

    files: (path, body) pairs as extract_files returns them. Only python
    test modules count (test_*.py / *_test.py, conftest excluded).
    Unparseable files are skipped - the gate's syntax check owns those.
    """
    shallow: List[Tuple[str, str]] = []
    for path, body in files:
        name = Path(path).name
        if not name.endswith(".py") or name == "conftest.py":
            continue
        if not (name.startswith("test_") or name.endswith("_test.py")):
            continue
        try:
            tree = ast.parse(body)
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if (
                isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                and node.name.startswith("test")
                and not _has_real_assertion(node)
            ):
                shallow.append((path, node.name))
    return shallow


# ---------------------------------------------------------------------------
# M80: stub-function check - the classic static-analysis rule "functions
# should not be empty" (SonarQube S1186; pylint W0107). A stub body
# (`pass`, `...`, a bare `return`, or `raise NotImplementedError`) passes
# syntax, imports, traceability and interface grounding - the name IS
# defined - yet does nothing, and with execution off by default nothing
# downstream catches it. Deterministic to detect without running anything.

_STUB_DECORATORS = ("abstractmethod", "abstractproperty", "overload")


def _is_stub_body(body: List[ast.stmt]) -> bool:
    stmts = list(body)
    if stmts and isinstance(stmts[0], ast.Expr) and isinstance(
        stmts[0].value, ast.Constant
    ) and isinstance(stmts[0].value.value, str):
        stmts = stmts[1:]  # a lone docstring does not make a body real
    if not stmts:
        return True  # docstring-only
    for st in stmts:
        if isinstance(st, ast.Pass):
            continue
        if isinstance(st, ast.Expr) and isinstance(st.value, ast.Constant) and st.value.value is Ellipsis:
            continue
        if isinstance(st, ast.Return) and (st.value is None or (
            isinstance(st.value, ast.Constant) and st.value.value is None
        )):
            continue
        if isinstance(st, ast.Raise):
            exc = st.exc
            if isinstance(exc, ast.Call):
                exc = exc.func
            if isinstance(exc, ast.Name) and exc.id == "NotImplementedError":
                continue
        return False
    return True


def stub_functions(files) -> List[Tuple[str, str]]:
    """(path, function) pairs whose body does nothing.

    files: (path, body) pairs as extract_files returns them. Skips test
    modules (the test-depth check, M79, owns those), dunder methods,
    abstract/overload declarations, and unparseable files (the gate's
    syntax check owns those).
    """
    stubs: List[Tuple[str, str]] = []
    for path, body in files:
        name = Path(path).name
        if not name.endswith(".py"):
            continue
        if name.startswith("test_") or name.endswith("_test.py"):
            continue
        try:
            tree = ast.parse(body)
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            if node.name.startswith("__") and node.name.endswith("__"):
                continue
            decorators = {
                d.attr if isinstance(d, ast.Attribute) else (
                    d.id if isinstance(d, ast.Name) else ""
                )
                for d in node.decorator_list
            }
            if decorators & set(_STUB_DECORATORS):
                continue
            if _is_stub_body(node.body):
                stubs.append((path, node.name))
    return stubs
