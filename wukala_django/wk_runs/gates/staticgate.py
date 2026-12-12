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
import json
import re
import shutil
import subprocess
import tempfile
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
            source = p.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            # M155: a file that cannot be read (locked by an editor on
            # Windows, permissions) used to raise out of analyze() and kill
            # the QA stage with a traceback. Record it and keep going.
            findings.append(
                Finding("warning", rel, 1, f"unreadable, skipped ({type(exc).__name__})")
            )
            continue
        try:
            trees[p] = ast.parse(source)
        except SyntaxError as exc:
            findings.append(
                Finding("error", rel, exc.lineno or 1, f"syntax error: {exc.msg}")
            )
        except ValueError as exc:
            # M155: a stray null byte in generated code made ast.parse raise
            # ValueError ("source code string cannot contain null bytes"),
            # which escaped analyze() and killed the stage the same way.
            findings.append(
                Finding("error", rel, 1, f"cannot parse: {exc}")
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
        except (ValueError, RecursionError):
            # M160: a null byte raises ValueError and nesting past the
            # parser limit raises RecursionError out of ast.parse; both
            # killed the whole check with a traceback instead of skipping
            # the one unparseable file (the gate's syntax check owns it).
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
        except (ValueError, RecursionError):
            continue  # M160: same as above - one bad file, not a crash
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



# ---------------------------------------------------------------------------
# M81: Mohamed's 7-point security checklist (OWASP Top 10,
# https://owasp.org/www-project-top-ten/). A fully local static scan of the
# generated project's security POSTURE: (1) hardcoded secrets belong in env
# files, (2) object-level authorization - one user must never read another
# user's rows, (3) server-side input validation, (4) parameterized SQL
# only, no string-built queries, (5) pinned dependencies, (6) DEBUG off in
# production so no error details leak, (7) security testing - semgrep,
# pip-audit and OWASP ZAP run as OPTIONAL steps only when already
# installed. M72's steering gate flags dangerous CALLS (eval, shell=True,
# pickle...); this gate checks posture, and the two never overlap.
# Runtime-posture checks cite CWE-614 (sensitive cookie without the
# Secure attribute), CWE-352 (CSRF) and CWE-770 (missing resource
# throttling) - verified at cwe.mitre.org.


@dataclass
class SecurityFinding:
    check: str       # stable id, e.g. "hardcoded_secret"
    path: str
    line: int
    message: str     # English - feeds the dev repair prompt
    message_ar: str  # Egyptian Arabic - feeds the client report

    def render(self) -> str:
        return f"[{self.check}] {self.path}:{self.line}: {self.message}"


_SECRET_NAME_RE = re.compile(
    r"(?i)(^|_)(SECRET(_KEY)?|PASSWORD|PASSWD|API_?KEY|ACCESS_?TOKEN|"
    r"AUTH_?TOKEN|PRIVATE_?KEY|DB_?PASS(WORD)?|TOKEN)($|_)"
)
_REQUEST_DATA_RE = re.compile(r"\brequest\.(POST|GET|data|body|FILES)\b")
_VALIDATION_RE = re.compile(
    r"\bForm\b|Serializer|is_valid|cleaned_data|form_class|serializer_class"
    r"|BaseModel"
)
_OBJECTS_RE = re.compile(r"\.objects\.(all|filter|get)\(")
_USER_FK_RE = re.compile(r"ForeignKey\([^)]*User")
_ENV_USE_RE = re.compile(r"\bos\.environ\b|\bos\.getenv\b|\benviron\.get\(")
_CSRF_FORM_RE = re.compile(r"<form[^>]*method\s*=\s*['\"]?post", re.I)
_THROTTLE_RE = re.compile(r"throttl|ratelimit|rate_limit", re.I)
_SECURE_FLAG_NAMES = (
    "SESSION_COOKIE_SECURE", "CSRF_COOKIE_SECURE", "SECURE_SSL_REDIRECT"
)
_ENDPOINT_HINT_RE = re.compile(
    r"rest_framework|@api_view|APIView|urlpatterns"
)


def _is_test_module(path: str) -> bool:
    name = Path(path).name
    return name.startswith("test_") or name.endswith("_test.py")


def _secret_literal(value) -> bool:
    return (
        isinstance(value, ast.Constant)
        and isinstance(value.value, str)
        and bool(value.value.strip())
    )


def _dynamic_str(node) -> bool:
    """True when a SQL argument is built from strings at runtime."""
    if isinstance(node, ast.JoinedStr):
        return True
    if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Mod, ast.Add)):
        return True
    if (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "format"
    ):
        return True
    return False


def _security_python(path: str, tree: ast.AST) -> List[SecurityFinding]:
    out: List[SecurityFinding] = []

    def add(check: str, line: int, message: str, message_ar: str) -> None:
        out.append(SecurityFinding(check, path, line, message, message_ar))

    for node in ast.walk(tree):
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = (
                node.targets if isinstance(node, ast.Assign) else [node.target]
            )
            value = node.value
            for target in targets:
                if not isinstance(target, ast.Name):
                    continue
                if _SECRET_NAME_RE.search(target.id) and _secret_literal(value):
                    add(
                        "hardcoded_secret", node.lineno,
                        f"{target.id} is a hardcoded secret - read it from "
                        "os.environ and document it in .env.example",
                        f"{target.id} سر مكتوب في الكود - لازم يتقري من "
                        "متغير بيئة ويتوثق في .env.example",
                    )
                if (
                    target.id == "DEBUG"
                    and isinstance(value, ast.Constant)
                    and value.value is True
                ):
                    add(
                        "debug_on", node.lineno,
                        "DEBUG = True leaks full error details in "
                        "production - read it from the environment, "
                        "default False",
                        "DEBUG شغال - في الإنتاج ده بيسرّب تفاصيل الأخطاء؛ "
                        "خليه False افتراضيًا ويتقري من البيئة",
                    )
                if target.id == "ALLOWED_HOSTS" and isinstance(value, ast.List):
                    if not value.elts:
                        add(
                            "allowed_hosts_empty", node.lineno,
                            "ALLOWED_HOSTS is empty - Django refuses every "
                            "request when DEBUG is off; read the hosts from "
                            "the environment",
                            "ALLOWED_HOSTS فاضية - جانجو هيرفض كل الطلبات "
                            "لما DEBUG يتقفل",
                        )
                    elif any(
                        isinstance(e, ast.Constant) and e.value == "*"
                        for e in value.elts
                    ):
                        add(
                            "allowed_hosts_wildcard", node.lineno,
                            "ALLOWED_HOSTS allows every host - list the "
                            'real domains instead of "*"',
                            "ALLOWED_HOSTS مفتوحة لأي دومين - اكتب "
                            "الدومينات الحقيقية",
                        )
                if target.id == "MIDDLEWARE" and isinstance(value, ast.List):
                    entries = [
                        e.value
                        for e in value.elts
                        if isinstance(e, ast.Constant)
                        and isinstance(e.value, str)
                    ]
                    if entries and not any(
                        "SecurityMiddleware" in e for e in entries
                    ):
                        add(
                            "missing_security_middleware", node.lineno,
                            "MIDDLEWARE is configured without Django's "
                            "SecurityMiddleware - the secure headers "
                            "(SECURE_* / X-Content-Type-Options) never "
                            "reach responses (Django docs, "
                            "docs.djangoproject.com/en/5.2/ref/middleware/)",
                            "ميدلوير الأمان بتاع جانجو مش موجود في "
                            "MIDDLEWARE - الهيدرز الآمنة مش هتوصل "
                            "للمستخدم",
                        )
                if (
                    target.id in _SECURE_FLAG_NAMES
                    and isinstance(value, ast.Constant)
                    and value.value is False
                ):
                    add(
                        "secure_flag_off", node.lineno,
                        f"{target.id} is disabled - session and CSRF "
                        "cookies and the HTTPS redirect must be Secure "
                        "in production (CWE-614)",
                        f"{target.id} متقفلة - الكوكيز والتحويل لـ "
                        "HTTPS لازم يبقوا مفعّلين في الإنتاج",
                    )
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for dec in node.decorator_list:
                dec_name = (
                    dec.attr if isinstance(dec, ast.Attribute)
                    else dec.id if isinstance(dec, ast.Name) else ""
                )
                if dec_name == "csrf_exempt":
                    add(
                        "csrf_exempt", node.lineno,
                        "@csrf_exempt disables Django's CSRF protection "
                        "on this view (CWE-352) - remove it unless the "
                        "endpoint is a verified webhook guarded by a "
                        "shared secret",
                        "csrf_exempt شايل حماية CSRF عن الفيو ده - "
                        "متتشالش إلا لو ويب هوك موثق بسر مشترك",
                    )
        elif isinstance(node, ast.Dict):
            for k, v in zip(node.keys, node.values):
                if (
                    isinstance(k, ast.Constant)
                    and isinstance(k.value, str)
                    and _SECRET_NAME_RE.search(k.value)
                    and _secret_literal(v)
                ):
                    add(
                        "hardcoded_secret", node.lineno,
                        f'"{k.value}" holds a hardcoded secret - read it '
                        "from os.environ",
                        f'"{k.value}" سر مكتوب في الكود - خليه في متغير بيئة',
                    )
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            attr = node.func.attr
            if (
                attr in ("execute", "executemany", "raw")
                and node.args
                and _dynamic_str(node.args[0])
            ):
                add(
                    "string_sql", node.lineno,
                    f"{attr}() builds SQL with string formatting - use "
                    "parameterized queries (%s placeholders with a params "
                    "tuple) so no input ever reaches SQL as text",
                    "استعلام SQL متبني بالنصوص - لازم استعلامات معاملية "
                    "(placeholders) عشان مدخلش حقن SQL",
                )
            elif attr == "extra":
                add(
                    "string_sql", node.lineno,
                    ".extra() injects raw SQL fragments - express the "
                    "query with the ORM or parameterized raw SQL",
                    "دالة .extra() بتدخّل SQL خام - استخدم الـ ORM أو "
                    "استعلام معاملي",
                )
    return out


_RESET_CTX_RE = re.compile(r"(?i)reset|forgot|otp|recover|verification[_ ]?code|magic[_ ]?link")
_WEAK_CODE_RE = re.compile(
    r"random\.(randint|randrange)\(\s*(10\s*\*\*\s*[345]|1000+|0\s*,\s*999)"
    r"|random\.choices?\(\s*string\.digits"
)
_RANDOM_TOKEN_RE = re.compile(
    r"random\.(choice|choices|random|getrandbits|randbytes)\(|uuid\.uuid1\("
)
_WEAK_HASH_RE = re.compile(
    r"hashlib\.(md5|sha1|sha256)\(.*(password|passwd|pwd)"
    r"|(password|passwd|pwd).*hashlib\.(md5|sha1)\(|UnsaltedMD5|MD5PasswordHasher|SHA1PasswordHasher",
    re.I,
)
_PLAIN_TOKEN_FIELD_RE = re.compile(r"^\s*token\s*=\s*models\.", re.M)


def auth_reset_findings(path: str, body: str) -> List[SecurityFinding]:
    """Password-reset / one-time-code posture (M127), from the security
    video review: no short guessable codes, tokens from `secrets`, only a
    hash of the token stored, an expiry, strong password hashing. Pattern
    checks over generated Python; they flag, the dev repair fixes."""
    out: List[SecurityFinding] = []
    reset = bool(_RESET_CTX_RE.search(body))
    for i, line in enumerate(body.splitlines(), 1):
        if line.lstrip().startswith("#"):
            continue
        if _WEAK_HASH_RE.search(line):
            out.append(SecurityFinding(
                "weak_password_hash", path, i,
                "passwords hashed with MD5/SHA1/plain SHA256 - use Django's "
                "default hashers (Argon2/PBKDF2) via make_password/set_password",
                "الباسورد متخزن بهاش ضعيف (MD5/SHA) - استخدم set_password أو Argon2",
            ))
        if not reset:
            continue
        if _WEAK_CODE_RE.search(line):
            out.append(SecurityFinding(
                "weak_reset_code", path, i,
                "short numeric reset/OTP code from random - guessable; use "
                "secrets.token_urlsafe(32) and a single-use token",
                "كود استرجاع رقمي قصير من random - ممكن يتخمّن؛ استخدم "
                "secrets.token_urlsafe(32) لمرة واحدة",
            ))
        elif _RANDOM_TOKEN_RE.search(line):
            out.append(SecurityFinding(
                "insecure_token_random", path, i,
                "reset/verification token from random/uuid1 is predictable - "
                "use the secrets module",
                "التوكن بيتولّد بـ random/uuid1 وده متوقّع - استخدم secrets",
            ))
    if reset and _PLAIN_TOKEN_FIELD_RE.search(body) and "hash" not in body.lower():
        out.append(SecurityFinding(
            "reset_token_plaintext", path, 0,
            "reset token stored as plain text - store only its SHA-256 hash",
            "توكن الاسترجاع متخزن كنص صريح - خزّن الهاش بس",
        ))
    if reset and _PLAIN_TOKEN_FIELD_RE.search(body) and not re.search(
        r"(?i)expire|expiry|expires|ttl|timedelta", body
    ):
        out.append(SecurityFinding(
            "reset_token_no_expiry", path, 0,
            "reset token has no expiry - add an expires_at (10-15 minutes) "
            "and mark it used after one use",
            "توكن الاسترجاع من غير صلاحية - ضيف expires_at (10-15 دقيقة) "
            "ومرة واحدة بس",
        ))
    return out


# --- M132: the rules in wukala/rules, the mechanically checkable half.
# Each finding names the rule id so the dev repair prompt aims at the rule.
_PLAIN_PW_COMPARE_RE = re.compile(
    r"(?i)\b(u|user|account|acc|row|rec|profile|owner|obj|record)\s*\.\s*"
    r"(password|passwd|pwd|password_hash)\s*(==|!=)"
    r"|(==|!=)\s*\b(u|user|account|acc|row|rec|profile|owner|obj|record)\s*\.\s*"
    r"(password|passwd|pwd|password_hash)\b"
)
_PW_IN_SESSION_RE = re.compile(
    r"(?i)(request\.)?session\s*\[[^\]]{0,40}(password|passwd|pwd)"
    r"|set_cookie\([^)]{0,90}(password|passwd|pwd)"
)
_INSECURE_COOKIE_RE = re.compile(
    r"SESSION_COOKIE_HTTPONLY\s*=\s*False"
    r"|SESSION_COOKIE_SECURE\s*=\s*False"
    r"|SESSION_COOKIE_SAMESITE\s*=\s*(None|['\"]None['\"])"
    r"|httponly\s*=\s*False"
    r"|samesite\s*=\s*['\"]?none['\"]?"
)
_LOGOUT_ROUTE_RE = re.compile(
    r"(?i)def\s+logout|path\(\s*['\"]/?logout|['\"]/?logout/?['\"]\s*[,)]"
    r"|@app\.(route|post|get)\(\s*['\"]/?logout"
)
_LOGOUT_INVALIDATE_RE = re.compile(
    r"(?i)session\.(clear|flush|invalidate|cycle_key|regenerate)"
    r"|sign_out|signOut|\.logout\("
    r"|session\[[^\]]+\]\s*=\s*None"
)
_UNKNOWN_USER_RE = re.compile(
    r"(?i)no such user|unknown user|user (does not|doesn.t) exist|"
    r"not registered|(email|username) not found|"
    r"(المستخدم|اليوزر|الحساب) (مش|غير) موجود"
)
_WRONG_PW_RE = re.compile(
    r"(?i)wrong password|incorrect password|invalid password|"
    r"password (is )?(incorrect|wrong|invalid)|password doesn.t match|"
    r"(كلمة|كلمه) (ال)?(سر|مرور) (مش|غير) صحيحة"
)
_ROLE_FROM_CLIENT_RE = re.compile(
    r"(?i)if\s+[^:\n]{0,60}request\.(GET|POST|args|form|data|query_params)"
    r"[^:\n]{0,40}(role|is_admin|permission)"
)
_CREDS_IN_URL_RE = re.compile(
    r"(?i)redirect\([^)]{0,120}(password|passwd|pwd)=|"
    r"['\"]/log-?in\?[^'\"]{0,80}(password|passwd)="
)
_FORM_POST_RE = re.compile(r"(?i)<form\b[^>]*method\s*=\s*['\"]?post")
_CSRF_RE = re.compile(r"(?i)csrf|authenticity_token|_token")


_UPLOAD_CLIENT_NAME_RE = re.compile(
    r"(?i)(?:os\.path\.join|open|Path)\([^)\n]{0,100}\.(?:name|filename)\b"
)
_CLIENT_AMOUNT_RE = re.compile(
    r"(?i)request\.(?:POST|GET|data|json)\s*(?:\[|\.get\()\s*['\"]"
    r"(?:amount|price|total|cost)"
)


def upload_payment_findings(path: str, body: str) -> List[SecurityFinding]:
    """The upload and payment rules from wukala/rules that a pattern can
    catch in generated Python (M134). Same discipline as auth_rule_findings:
    one pattern is one violation, never a style opinion."""
    out: List[SecurityFinding] = []
    for i, line in enumerate(body.splitlines(), 1):
        if line.lstrip().startswith("#"):
            continue
        if _UPLOAD_CLIENT_NAME_RE.search(line):
            out.append(SecurityFinding(
                "upload_path_from_client_name", path, i,
                "rule files.upload.name: a stored path is built from the "
                "client's filename - generate a random name and keep only "
                "the allowlisted extension",
                "قاعدة files.upload.name: مسار التخزين متبني من اسم ملف "
                "العميل - ولّد اسم عشوائي وخُد الامتداد المسموح بس",
            ))
        if _CLIENT_AMOUNT_RE.search(line):
            out.append(SecurityFinding(
                "price_from_client", path, i,
                "rule pay.amount.server: an amount or price is read from "
                "the client's request - money figures come from the "
                "server's own records only",
                "قاعدة pay.amount.server: مبلغ أو سعر مقروء من طلب العميل "
                "- الفلوس تيجي من سجلات السيرفر بس",
            ))
    return out


def auth_rule_findings(path: str, body: str) -> List[SecurityFinding]:
    """The rules from wukala/rules that a pattern can catch in generated
    Python (M132). Deliberately narrow: each pattern is a violation on its
    own, not a style opinion, because a false finding costs a repair round."""
    out: List[SecurityFinding] = []
    lines = body.splitlines()
    for i, line in enumerate(lines, 1):
        if line.lstrip().startswith("#"):
            continue
        if _PLAIN_PW_COMPARE_RE.search(line):
            out.append(SecurityFinding(
                "plaintext_password_compare", path, i,
                "rule auth.password.verify_api: a password is compared with == "
                "against a stored value - use the hasher's verify function",
                "الباسورد بيتقارن بـ == مع القيمة المتخزنة - لازم دالة التحقق "
                "بتاعة الهاش",
            ))
        if _PW_IN_SESSION_RE.search(line):
            out.append(SecurityFinding(
                "password_in_session", path, i,
                "rule auth.session.minimal / auth.password.never_plain: the "
                "password is written into a session or cookie - the session "
                "holds only the user id, a CSRF token and flash data",
                "الباسورد بيتخزن في الجلسة أو الكوكي - الجلسة فيها user id "
                "وتوكن CSRF وبس",
            ))
        if _INSECURE_COOKIE_RE.search(line):
            out.append(SecurityFinding(
                "insecure_session_cookie", path, i,
                "rule auth.session.cookie_flags: the session cookie is set "
                "without HttpOnly/Secure/SameSite - all three are required",
                "كوكي الجلسة من غير HttpOnly أو Secure أو SameSite - التلاتة "
                "لازمين",
            ))
        if _ROLE_FROM_CLIENT_RE.search(line):
            out.append(SecurityFinding(
                "role_from_client", path, i,
                "rule auth.access.server_side_roles: an authorization decision "
                "reads the role from request data - read it from the session "
                "or the user record",
                "قرار صلاحيات بيقرا الدور من بيانات الطلب - لازم من الجلسة "
                "أو من بيانات المستخدم",
            ))
        if _CREDS_IN_URL_RE.search(line):
            out.append(SecurityFinding(
                "credentials_in_url", path, i,
                "rule auth.login.post_only: credentials are put in a URL - "
                "they land in logs and history; POST body only",
                "الباسورد بيتحط في اللينك - بيتسجل في اللوجات والتاريخ؛ "
                "POST بس",
            ))
    calls_logout = any(
        not line.lstrip().startswith(("def ", "async def ", "class "))
        and re.search(r"\blogout\(", line)
        for line in lines
    )
    if (
        _LOGOUT_ROUTE_RE.search(body)
        and not calls_logout
        and not _LOGOUT_INVALIDATE_RE.search(body)
    ):
        line_no = next(
            (i for i, line in enumerate(lines, 1) if _LOGOUT_ROUTE_RE.search(line)), 0
        )
        out.append(SecurityFinding(
            "logout_no_invalidation", path, line_no,
            "rule auth.logout.invalidate: there is a logout route but "
            "nothing invalidates the session on the server - clearing the "
            "cookie is not logout",
            "في راوت خروج بس مفيش إلغاء للجلسة في السيرفر - مسح الكوكي "
            "مش خروج",
        ))
    if _UNKNOWN_USER_RE.search(body) and _WRONG_PW_RE.search(body):
        line_no = next(
            (i for i, line in enumerate(lines, 1) if _UNKNOWN_USER_RE.search(line)), 0
        )
        out.append(SecurityFinding(
            "login_error_distinguishes_users", path, line_no,
            "rule auth.login.single_response: unknown user and wrong password "
            "have different messages - use one message for both",
            "رسالة المستخدم غير الموجود مختلفة عن رسالة الباسورد الغلط - "
            "رسالة واحدة للحالتين",
        ))
    return out


_RAW_PASSWORD_HASH_RE = re.compile(
    r"(?i)hashlib\.(sha256|sha1|md5)\(\s*[a-z_]*pass|"
    r"(sha256|sha1|md5)\(\s*password|"
    r"password\s*==\s*[a-z_]*hash|hash\s*==\s*[a-z_]*password"
)
_FAST_HASH_NAME_RE = re.compile(r"(?i)pbkdf2_sha256\(|make_password\([^)]*hasher=\s*['\"]md5")
_LOGIN_ROUTE_RE = re.compile(
    r"(?i)def\s+(log.?in|sign.?in|authenticate)\s*\(|"
    r"path\(\s*['\"][^'\"]*log.?in|@app\.(route|post)\(\s*['\"][^'\"]*log.?in"
)
_RATE_LIMIT_RE = re.compile(
    r"(?i)rate.?limit|throttl|lockout|too many attempts|max_attempts|attempts\s*\+|"
    r"ratelimit|Limiter\(|slowapi|django.?ratelimit|axes|"
    r"محاولات|تقييد (?:ال)?محاولات"
)
_TOKEN_EXPIRY_RE = re.compile(
    r"(?i)exp(?:ires?|iry)?\s*[=:]\s*(?:timedelta\()?\s*(?:days\s*=\s*\d+|\d+\s*\*\s*24\s*\*\s*60)|"
    r"['\"]exp['\"]\s*:\s*[^,\n]*\+\s*(?:60\s*\*\s*60\s*\*\s*24|86400)"
)
_ROTATE_RE = re.compile(r"(?i)rotate|refresh_token\s*=|new_refresh|token_version|revoke")


def auth_flow_findings(path: str, body: str) -> List[SecurityFinding]:
    """The auth rules a pattern can catch: the fast hash of a password, a login
    route with no limiter, and a long-lived access token."""
    findings: List[SecurityFinding] = []
    m = _RAW_PASSWORD_HASH_RE.search(body) or _FAST_HASH_NAME_RE.search(body)
    if m:
        findings.append(SecurityFinding(
            "auth.password.argon2", path, body.count("\n", 0, m.start()) + 1,
            "a password goes through a fast hash; hash with Argon2id and keep "
            "bcrypt as the fallback",
            "الباسورد بيتعمله hash سريع - استخدم Argon2id وbcrypt كبديل",
        ))
    if _LOGIN_ROUTE_RE.search(body) and not _RATE_LIMIT_RE.search(body):
        findings.append(SecurityFinding(
            "auth.login.verify_and_limit", path, 0,
            "a login path with no rate limit; add a per-account and per-IP "
            "limiter with a lockout or a backoff",
            "مسار تسجيل الدخول من غير تقييد محاولات - ضيف حد للمحاولات "
            "لكل حساب ولكل IP",
        ))
    m = _TOKEN_EXPIRY_RE.search(body)
    if m and not _ROTATE_RE.search(body):
        findings.append(SecurityFinding(
            "auth.token.short_lived", path, body.count("\n", 0, m.start()) + 1,
            "an access token with a day-scale expiry and no rotation; keep it to "
            "10-30 minutes and rotate the refresh token",
            "التوكن عمره طويل ومفيش تدوير - خليه 10-30 دقيقة وبدّل الـ refresh",
        ))
    return findings


def csrf_form_findings(path: str, body: str) -> List[SecurityFinding]:
    """rule auth.login.csrf, template side (M132): a POST form with no token."""
    out: List[SecurityFinding] = []
    for match in _FORM_POST_RE.finditer(body):
        start = match.start()
        line_no = body.count("\n", 0, start) + 1
        rest = body[start:]
        end = rest.lower().find("</form>")
        chunk = rest[: end if end != -1 else 1200]
        if _CSRF_RE.search(chunk):
            continue
        out.append(SecurityFinding(
            "form_post_without_csrf", path, line_no,
            "rule auth.login.csrf: a POST form has no CSRF token - add the "
            "framework's token inside the form",
            "فورم POST من غير توكن CSRF - ضيف توكن الفريمورك جوه الفورم",
        ))
    return out


def security_checklist(files) -> List[SecurityFinding]:
    """The 7-point scan over (path, body) pairs as extract_files returns
    them. Test modules are skipped (tests legitimately hold fake
    credentials); unparseable files are skipped (the gate's syntax check
    owns those)."""
    findings: List[SecurityFinding] = []
    uses_env = False
    has_env_example = False
    user_owned = False
    py_files: List[Tuple[str, str]] = []
    trees: Dict[str, ast.AST] = {}
    for path, body in files:
        name = Path(path).name
        if name in (".env", "env"):
            findings.append(SecurityFinding(
                "env_file_committed", path, 0,
                "a real .env file must never ship - secrets live on the "
                "machine only; ship .env.example instead",
                "ملف .env حقيقي اتولّد - ده ميتسلّمش أبدًا؛ المفروض "
                ".env.example بس",
            ))
        if name in (".env.example", "env.example"):
            has_env_example = True
        if not name.endswith(".py") or _is_test_module(path):
            continue
        py_files.append((path, body))
        if _ENV_USE_RE.search(body):
            uses_env = True
        if _USER_FK_RE.search(body):
            user_owned = True
        try:
            trees[path] = ast.parse(body)
        except SyntaxError:
            continue  # the static gate owns syntax errors
        except (ValueError, RecursionError):
            continue  # M160: unparseable (null byte / too deep), not a crash

    for path, body in py_files:
        tree = trees.get(path)
        if tree is None:
            continue
        findings.extend(_security_python(path, tree))
        findings.extend(auth_reset_findings(path, body))
        findings.extend(auth_rule_findings(path, body))
        findings.extend(auth_flow_findings(path, body))
        findings.extend(upload_payment_findings(path, body))
        first_req = None
        for i, line in enumerate(body.splitlines(), 1):
            if _REQUEST_DATA_RE.search(line):
                first_req = i
                break
        if first_req is not None and not _VALIDATION_RE.search(body):
            findings.append(SecurityFinding(
                "unvalidated_input", path, first_req,
                "request data is used with no Form/Serializer validation "
                "- validate everything on the server, never trust the "
                "client",
                "بيانات جاية من الطلب مستخدمة من غير تحقق في السيرفر - "
                "لازم Form أو Serializer",
            ))
        if (
            user_owned
            and "request" in body
            and "request.user" not in body
            and _OBJECTS_RE.search(body)
        ):
            line_no = next(
                i
                for i, line in enumerate(body.splitlines(), 1)
                if _OBJECTS_RE.search(line)
            )
            findings.append(SecurityFinding(
                "missing_owner_filter", path, line_no,
                "querysets are not filtered by request.user - with "
                "user-owned models in the project, one user could read "
                "another user's rows (broken object-level authorization)",
                "الاستعلامات مش متفلترة بالمستخدم الحالي - ممكن مستخدم "
                "يوصل لداتا مستخدم تاني",
            ))

    for path, body in files:
        name = Path(path).name.lower()
        if name.endswith((".html", ".htm", ".jinja", ".jinja2", ".j2")):
            findings.extend(csrf_form_findings(path, body))
        if name.startswith("requirements") and name.endswith(".txt"):
            unpinned = []
            for i, line in enumerate(body.splitlines(), 1):
                s = line.strip()
                if not s or s.startswith(("#", "-", "git", "http", ".")):
                    continue
                if "==" not in s and " @ " not in s:
                    unpinned.append((i, s))
            for i, s in unpinned[:5]:
                findings.append(SecurityFinding(
                    "unpinned_dep", path, i,
                    f'dependency "{s}" is not pinned - pin with == so '
                    "builds are reproducible and every version is "
                    "reviewed",
                    f'المكتبة "{s}" من غير رقم نسخة مثبت - ثبّتها بـ ==',
                ))
            if len(unpinned) > 5:
                findings.append(SecurityFinding(
                    "unpinned_dep", path, 0,
                    f"... and {len(unpinned) - 5} more unpinned "
                    "dependencies",
                    f"... و {len(unpinned) - 5} مكتبة تانية من غير "
                    "تثبيت نسخة",
                ))

    has_throttling = any(_THROTTLE_RE.search(body) for _, body in files)
    has_endpoints = False
    for path, body in files:
        name = Path(path).name.lower()
        if name.endswith((".html", ".htm")):
            if _CSRF_FORM_RE.search(body) and "csrf_token" not in body:
                findings.append(SecurityFinding(
                    "missing_csrf_token", path, 0,
                    "a POST form without {% csrf_token %} - CSRF "
                    "protection is missing (CWE-352)",
                    "فورم POST من غير csrf_token - حماية CSRF مش موجودة",
                ))
        if name.endswith(".py") and (
            name in ("views.py", "urls.py", "api.py")
            or _ENDPOINT_HINT_RE.search(body)
        ):
            has_endpoints = True
    if has_endpoints and not has_throttling:
        findings.append(SecurityFinding(
            "no_rate_limiting", "project", 0,
            "no rate limiting found - public endpoints can be abused "
            "without throttling (CWE-770). DRF: "
            "DEFAULT_THROTTLE_CLASSES; plain Django: django-ratelimit "
            "(pinned) or middleware. Advisory: recorded, not "
            "auto-repaired - the right mechanism depends on the "
            "framework in play",
            "مفيش تحديد لمعدل الطلبات - الاندبوينتس العامة ممكن "
            "تتضرب من غير throttling. ملاحظة استرشادية بتتسجل بس",
        ))

    if uses_env and not has_env_example:
        findings.append(SecurityFinding(
            "missing_env_example", ".env.example", 0,
            "environment variables are read but no .env.example "
            "documents them - add one listing every variable with a "
            "placeholder value",
            "فيه متغيرات بيئة مستخدمة من غير ملف .env.example يشرحها",
        ))
    return findings


def optional_security_scanners(files) -> List[str]:
    """Point 7 of the checklist: real security tooling, run ONLY when the
    tool is already installed (never installed on demand), always
    bounded, and its failure never breaks a run. semgrep runs against the
    bundled local ruleset (wukala/vendor/semgrep-wukala.yml, no registry
    access); pip-audit checks the pinned requirements against its
    advisory database; OWASP ZAP needs a running app, so it is a
    recorded recommendation, never executed here."""
    lines: List[str] = []
    rules = Path(__file__).resolve().parent / "vendor" / "semgrep-wukala.yml"
    if shutil.which("semgrep") and rules.exists():
        try:
            with tempfile.TemporaryDirectory(prefix="wukala-semgrep-") as tmp:
                count = 0
                for path, body in files:
                    if not path.endswith(".py"):
                        continue
                    target = Path(tmp) / path
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_text(body, encoding="utf-8")
                    count += 1
                if count:
                    proc = subprocess.run(
                        ["semgrep", "scan", "--config", str(rules),
                         "--json", "--quiet", "--metrics", "off", tmp],
                        capture_output=True, text=True, encoding="utf-8",
                        errors="replace", timeout=90,
                    )
                    data = json.loads(proc.stdout or "{}")
                    results = data.get("results", [])
                    lines.append(
                        "semgrep (bundled local rules): "
                        f"{len(results)} finding(s)"
                    )
                    for r in results[:10]:
                        start = r.get("start", {})
                        lines.append(
                            f"  - {r.get('path')}:{start.get('line')}: "
                            f"{r.get('check_id')}"
                        )
                else:
                    lines.append("semgrep: no python files to scan")
        except Exception as exc:  # timeout, parse and OS errors
            lines.append(f"semgrep: unavailable ({type(exc).__name__})")
    else:
        lines.append("semgrep: not installed - skipped (optional tool)")

    reqs = next(
        (
            body
            for p, body in files
            if Path(p).name.lower().startswith("requirements")
            and p.endswith(".txt")
        ),
        None,
    )
    if shutil.which("pip-audit") and reqs:
        try:
            with tempfile.TemporaryDirectory(prefix="wukala-pipaudit-") as tmp:
                req_path = Path(tmp) / "requirements.txt"
                req_path.write_text(reqs, encoding="utf-8")
                proc = subprocess.run(
                    ["pip-audit", "-r", str(req_path),
                     "--progress-spinner", "off"],
                    capture_output=True, text=True, encoding="utf-8",
                    errors="replace", timeout=120,
                )
                tail = (proc.stdout + proc.stderr).strip().splitlines()
                summary = tail[-1] if tail else "no output"
                lines.append(f"pip-audit: {summary}")
        except Exception as exc:
            lines.append(f"pip-audit: unavailable ({type(exc).__name__})")
    else:
        lines.append(
            "pip-audit: not installed or no requirements file - skipped "
            "(optional tool)"
        )

    if shutil.which("zaproxy") or shutil.which("zap.sh"):
        lines.append(
            "OWASP ZAP detected: after deploying, run a baseline scan "
            "against the running app (zap-baseline.py -t <url>)"
        )
    else:
        lines.append(
            "OWASP ZAP: not installed - run a baseline scan after "
            "deploy when available (optional tool)"
        )
    return lines
