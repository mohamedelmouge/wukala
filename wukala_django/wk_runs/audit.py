"""wukala audit (M161): a security audit of a delivered project.

Inspired by the *idea* of agentic code-security scanners (map the entry
points, hunt per entry point, verify every finding before it is reported,
patch only after a human approves). It is wukala's own implementation: it
does not call or embed any third-party scanner and needs no paid service.
Engineering feature, no paper cited.

Pipeline, in order:
  1. collect   - read the project's files (never executes anything)
  2. map       - enumerate the entry points attackers use: login, API
                 endpoints / views, forms, file uploads
  3. hunt      - deterministic checks per entry class (AST + regex): login
                 without throttling, IDOR, missing authorization, SQL
                 injection, unrestricted uploads, over-exposed data,
                 secrets in the repo, plus the 7-point OWASP checklist
  4. verify    - an independent second pass over every candidate: the
                 cited line must still say what the finding claims, and a
                 project-wide search for a mitigation the first pass could
                 not see (global throttling, global auth, ...). A finding
                 the verifier cannot confirm is dropped or downgraded.
  5. model     - optional: a skeptical model pass may CONFIRM or REFUTE a
                 surviving finding. The model never adds findings, so a
                 weak local model cannot invent holes; when it is down or
                 answers nonsense the report says so and keeps the
                 deterministic result.
  6. report    - 11-security-audit.md (+ .json) and, for mechanical fixes,
                 a .diff per finding. Nothing is ever applied automatically.

Honest limits: pattern-based. It finds the common, well-shaped holes, not
business-logic flaws, and it can miss a hole written in an unusual style.
"""

from __future__ import annotations

import ast
import difflib
import json
import os
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from .gates import staticgate

REPORT_FILE = "11-security-audit.md"
JSON_FILE = "11-security-audit.json"
PATCH_DIR = "11-audit-patches"

SEVERITIES = ("critical", "high", "medium", "low")
_SEV_RANK = {s: i for i, s in enumerate(SEVERITIES)}
_SEV_AR = {"critical": "حرجة", "high": "عالية", "medium": "متوسطة", "low": "منخفضة"}
_CONF_AR = {"high": "عالية", "medium": "متوسطة", "low": "منخفضة"}

_SKIP_DIRS = {
    "__pycache__", ".git", "node_modules", ".venv", "venv", "env", "dist",
    "build", ".next", ".pytest_cache", ".idea", ".vscode", "site-packages",
}
_EXTS = {
    ".py", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".php", ".html", ".htm",
    ".jinja", ".jinja2", ".j2", ".txt", ".json", ".cfg", ".ini", ".yml",
    ".yaml", ".toml", ".env", ".pem", ".key", ".dart", ".md",
}
_MAX_FILE = 400_000
_MAX_FILES = 3000


# ---------------------------------------------------------------------------
# data


@dataclass
class Entry:
    kind: str          # login | upload | api | view | page
    path: str
    line: int
    name: str
    route: str = ""
    methods: List[str] = field(default_factory=list)
    lang: str = "py"
    text: str = ""
    params: List[str] = field(default_factory=list)
    protected: bool = False      # a handler-level auth guard was found
    explicit_public: bool = False
    is_login: bool = False
    has_upload: bool = False
    mutating: bool = False
    base_names: List[str] = field(default_factory=list)
    start: int = 0               # first line of `text` in the file


@dataclass
class Finding:
    check: str
    family: str
    path: str
    line: int
    severity: str
    confidence: str
    entry: str = ""
    evidence: str = ""
    mitigation: str = ""         # key into _MITIGATIONS for the verifier
    id: str = ""
    status: str = "confirmed"    # confirmed | downgraded
    verified_by: str = "static"  # static | static+model
    note: str = ""
    title_ar: str = ""
    claim: str = ""
    why_ar: str = ""
    fix_ar: str = ""
    patch_file: str = ""
    patch: str = ""


@dataclass
class AuditResult:
    findings: List[Finding] = field(default_factory=list)
    dropped: List[Tuple[Finding, str]] = field(default_factory=list)
    entries: List[Entry] = field(default_factory=list)
    forms: List[Dict[str, object]] = field(default_factory=list)
    files_scanned: int = 0
    model_note: str = ""
    model_used: bool = False


# ---------------------------------------------------------------------------
# texts per check: (title_ar, claim_en, why_ar, fix_ar)

_TEXTS: Dict[str, Tuple[str, str, str, str]] = {
    "login_no_throttle": (
        "تسجيل الدخول من غير حد لمحاولات الباسورد",
        "The login handler has no rate limit or lockout, so an attacker can try unlimited passwords.",
        "أي حد يقدر يجرّب آلاف الباسوردات على نفس الحساب من غير ما حاجة توقفه (تخمين/credential stuffing).",
        "حدّد المحاولات: DRF `DEFAULT_THROTTLE_CLASSES` + scope للـ login، أو `django-axes`، "
        "أو Flask-Limiter `@limiter.limit(\"5/minute\")`، أو express-rate-limit على مسار الـ login. "
        "وكمان قفل مؤقت للحساب بعد عدد محاولات فاشلة.",
    ),
    "idor": (
        "IDOR: الـ endpoint بيرجّع/يعدّل سجل بالـ id من غير ما يتأكد إنه بتاع المستخدم",
        "The handler loads a record by an id taken from the request without checking that it belongs to the current user (IDOR).",
        "مستخدم يغيّر الرقم في الرابط فيشوف أو يعدّل داتا مستخدم تاني.",
        "فلتر دايمًا بالمالك: Django `get_object_or_404(Model, pk=pk, owner=request.user)`، "
        "أو `get_queryset` بيفلتر بـ `request.user`؛ Flask: `Model.query.filter_by(id=id, user_id=current_user.id).first_or_404()`؛ "
        "Express: `Model.findOne({ _id: req.params.id, owner: req.user.id })`.",
    ),
    "missing_auth": (
        "endpoint بيعدّل أو بيرجّع داتا من غير تحقق من تسجيل الدخول",
        "The endpoint changes or returns data and has no authentication or permission check.",
        "أي حد من الإنترنت يقدر ينده الـ endpoint ده من غير ما يسجّل دخول.",
        "ضيف حارس: Django `@login_required` / `LoginRequiredMixin`، DRF `permission_classes = [IsAuthenticated]`، "
        "FastAPI `Depends(get_current_user)`، Flask `@login_required`/`@jwt_required()`، Express middleware للـ auth قبل الـ handler.",
    ),
    "bulk_user_dump": (
        "endpoint بيرجّع كل المستخدمين لأي حد",
        "An API handler returns every user record with no admin or ownership check.",
        "أي زائر ياخد قايمة بكل المستخدمين (إيميلات، بيانات شخصية، ممكن هاشات باسورد).",
        "قصر الـ endpoint على الأدمن (`IsAdminUser`/تحقق من الدور)، أو رجّع بس سجل المستخدم الحالي، "
        "واستخدم serializer بحقول محددة من غير باسورد.",
    ),
    "serializer_all_fields": (
        "serializer بيكشف كل حقول الموديل (`__all__`)",
        "A serializer exposes every model field with fields='__all__', which can leak password hashes or internal fields.",
        "أي حقل يتضاف للموديل بعدين (باسورد، توكن، دور) بيتكشف في الـ API من غير ما حد ياخد باله.",
        "اكتب الحقول المسموحة صراحة: `fields = ['id', 'name', ...]` وسيب الحقول الحساسة بره.",
    ),
    "sqli": (
        "SQL injection: استعلام متبني بدمج نصوص",
        "A SQL statement is built by string concatenation/interpolation instead of bound parameters (SQL injection).",
        "مهاجم يكتب في الحقل SQL فيتنفّذ على قاعدة البيانات: سرقة داتا أو مسحها.",
        "استخدم باراميترات: `cursor.execute(\"SELECT ... WHERE id = %s\", [value])`، أو ORM، "
        "أو Node `db.query('... WHERE id = ?', [id])`، أو PHP prepared statements. ممنوع f-string/دمج في الـ SQL.",
    ),
    "upload_unrestricted": (
        "رفع ملفات من غير فحص النوع أو الحجم",
        "The upload handler accepts files without checking type, extension or size.",
        "مهاجم يرفع سكربت أو ملف ضخم (تنفيذ كود على السيرفر أو إغراقه).",
        "اسمح بامتدادات محددة (قايمة بيضاء) وتحقق من الـ content-type والحجم الأقصى، وخزّن بره مجلد الويب بالاسم العشوائي.",
    ),
    "upload_client_filename": (
        "رفع ملفات بيحفظ بالاسم اللي العميل بعته",
        "Uploaded files are stored under the client-supplied file name without sanitizing it (path traversal / overwrite).",
        "اسم زي `../../app.py` ممكن يكتب فوق ملفات السيرفر.",
        "استخدم `secure_filename` أو اسم عشوائي (uuid) وحافظ على الامتداد المسموح بس.",
    ),
    "secret_in_repo": (
        "سر (مفتاح/باسورد/توكن) مكتوب في الكود",
        "A secret value is committed in the project files.",
        "أي حد يشوف الكود (أو الريبو لو public) ياخد المفتاح ويستخدمه.",
        "شيل السر فورًا، اعتبره اتسرّب وغيّره عند الجهة، واقرأه من متغير بيئة، وضيف `.env.example` بقيم وهمية.",
    ),
    "private_key_file": (
        "ملف مفتاح خاص (private key) داخل المشروع",
        "A private key or credential file is part of the project.",
        "المفتاح الخاص لو اتسرّب يفتح السيرفرات/الخدمات المرتبطة بيه.",
        "شيل الملف من المشروع، ضيفه لـ .gitignore، وغيّر المفتاح لأنه اتعرّض.",
    ),
    "jwt_verify_off": (
        "تحقق توقيع الـ JWT مقفول",
        "JWT signature verification is disabled or the 'none' algorithm is accepted.",
        "مهاجم يألّف توكن بأي هوية أو دور ويتقبل.",
        "فعّل التحقق: حدّد `algorithms=['HS256']` ومتسمحش بـ none، وخلي السر من البيئة.",
    ),
    "password_in_get_form": (
        "فورم فيه باسورد بيتبعت بـ GET",
        "A form with a password field submits with GET, putting the password in the URL.",
        "الباسورد بيظهر في الرابط والـ history وسجلات السيرفر.",
        "غيّر الفورم لـ `method=\"post\"` وضيف CSRF token.",
    ),
    "form_action_http": (
        "فورم الباسورد بيتبعت على http غير مشفر",
        "A password form posts to a plain http:// URL.",
        "الباسورد بيتنقل من غير تشفير ويتشاف على الشبكة.",
        "استخدم https في الـ action أو رابط نسبي، وفعّل التحويل لـ HTTPS.",
    ),
}

# baseline OWASP checklist findings -> (family, severity, confidence)
_BASELINE_MAP: Dict[str, Tuple[str, str]] = {
    "string_sql": ("sqli", "critical"),
    "missing_owner_filter": ("idor", "high"),
    "hardcoded_secret": ("secret", "high"),
    "env_file_committed": ("secret", "high"),
    "plaintext_password_compare": ("auth", "high"),
    "weak_password_hash": ("auth", "high"),
    "insecure_token_random": ("auth", "high"),
    "weak_reset_code": ("auth", "high"),
    "reset_token_plaintext": ("auth", "high"),
    "reset_token_no_expiry": ("auth", "medium"),
    "role_from_client": ("authz", "high"),
    "price_from_client": ("logic", "high"),
    "upload_path_from_client_name": ("upload", "high"),
    "credentials_in_url": ("auth", "high"),
    "password_in_session": ("auth", "medium"),
    "debug_on": ("config", "medium"),
    "allowed_hosts_wildcard": ("config", "medium"),
    "allowed_hosts_empty": ("config", "low"),
    "csrf_exempt": ("csrf", "medium"),
    "missing_csrf_token": ("csrf", "medium"),
    "form_post_without_csrf": ("csrf", "medium"),
    "missing_security_middleware": ("config", "medium"),
    "secure_flag_off": ("config", "medium"),
    "insecure_session_cookie": ("config", "medium"),
    "logout_no_invalidation": ("auth", "medium"),
    "login_error_distinguishes_users": ("auth", "low"),
    "unvalidated_input": ("input", "medium"),
    "unpinned_dep": ("hygiene", "low"),
    "missing_env_example": ("hygiene", "low"),
    "no_rate_limiting": ("auth", "low"),
}


# ---------------------------------------------------------------------------
# collecting


def _is_test_path(rel: str) -> bool:
    parts = rel.replace("\\", "/").split("/")
    name = parts[-1]
    return (
        name.startswith("test_") or name.endswith("_test.py")
        or ".test." in name or ".spec." in name or name == "conftest.py"
        or any(p in ("tests", "test", "__tests__", "spec") for p in parts[:-1])
    )


def collect_files(root: Path) -> List[Tuple[str, str]]:
    """(relative path, text) for every readable project file. Never follows
    symlinks, skips vendored/build dirs and huge or unreadable files."""
    root = Path(root)
    out: List[Tuple[str, str]] = []
    for base, dirs, names in os.walk(root, followlinks=False):
        dirs[:] = sorted(d for d in dirs if d not in _SKIP_DIRS)
        for name in sorted(names):
            if len(out) >= _MAX_FILES:
                return out
            full = Path(base) / name
            try:
                if full.is_symlink() or not full.is_file():
                    continue
                suffix = full.suffix.lower()
                if suffix not in _EXTS and name not in (".env", "id_rsa", "id_ed25519"):
                    continue
                if full.stat().st_size > _MAX_FILE:
                    continue
                raw = full.read_bytes()
            except OSError:
                continue
            rel = full.relative_to(root).as_posix()
            if suffix in (".pem", ".key") or name in ("id_rsa", "id_ed25519"):
                text = raw[:200].decode("utf-8", errors="replace")
            else:
                text = raw.decode("utf-8-sig", errors="replace")
            out.append((rel, text.replace("\x00", "")))
    return out


# ---------------------------------------------------------------------------
# entry-point mapping

_HTTP_ATTRS = {"get", "post", "put", "patch", "delete", "route", "api_route", "head", "options"}
_MUTATING = {"POST", "PUT", "PATCH", "DELETE"}
_LOGIN_NAME_RE = re.compile(r"(?i)log_?in|sign_?in|authenticate|obtain_?token|token_?auth|^auth$|session_?create")
_LOGIN_BODY_RE = re.compile(r"(?i)\bauthenticate\(|check_password|password_verify|bcrypt\.compare|comparePassword|verify_password|checkpw\(")
_PUBLIC_NAME_RE = re.compile(
    r"(?i)log_?in|log_?out|register|sign_?up|sign_?in|health|ping|index|home|static|docs|openapi|"
    r"swagger|password_?reset|reset|forgot|verify|callback|webhook|csrf|token|contact|about|robots"
)
_AUTH_DECOR_RE = re.compile(
    r"(?i)login_required|jwt_required|permission_required|requires_auth|auth_required|token_required|"
    r"authenticated|permission_classes|user_passes_test|staff_member_required|roles_required|"
    r"protected|verify_jwt|require_auth|@auth\b|admin_required"
)
_AUTH_BODY_RE = re.compile(
    r"(?i)is_authenticated|current_user|get_jwt_identity|get_current_user|request\.user\.(is_|has_perm)|"
    r"session\[|session\.get\(|\bg\.user\b|abort\(40[13]|PermissionDenied|HTTPException\(\s*status_code\s*=\s*40[13]|"
    r"raise\s+Unauthorized|status\s*=\s*40[13]|status\.HTTP_40[13]|HttpResponseForbidden|check_auth|verify_token|"
    r"req\.user|req\.session|res\.status\(40[13]\)|\$_SESSION\[\s*['\"](user|uid|id|admin|logged)"
)
_OWNER_RE = re.compile(
    r"(?i)request\.user|current_user|req\.user|\bowner\b|user_id|userId|\.user\b|g\.user|get_jwt_identity|"
    r"created_by|req\.session|\$_SESSION|\buser\s*=|author"
)
_ID_PARAM_RE = re.compile(r"^(id|pk|uuid|slug|\w+_id|\w+_pk|\w+Id)$")
_PY_LOOKUP_RE = re.compile(
    r"\.objects\.(get|filter)\([^)]*\b(pk|id)\s*=|get_object_or_404\(|\.query\.get\(|filter_by\(\s*id|"
    r"session\.get\(\s*\w+\s*,|\.get_or_404\(|\.first_or_404\(|\.where\([^)]*\.id\s*=="
)
_JS_LOOKUP_RE = re.compile(r"findById\(|findByPk\(|findOne\(|findUnique\(|\.findOne\b|where:\s*\{\s*id|\.get\(\s*req\.params")
_READ_RE = re.compile(r"get_object_or_404|get_list_or_404|\.get_object\(|\.objects\.|\.query\.|\bexecute\(|\.find\(|\.findAll\(|\.findMany\(|\bSELECT\b|\.all\(\)")
_UPLOAD_PY_RE = re.compile(r"request\.FILES|UploadFile|request\.files|FileField|FileUploadParser|MultiPartParser")
_UPLOAD_JS_RE = re.compile(r"multer|req\.files?\b|formidable|busboy|express-fileupload|\.mv\(")
_UPLOAD_PHP_RE = re.compile(r"\$_FILES|move_uploaded_file")
_ROUTE_JS_RE = re.compile(
    r"""\b(?:app|router|server|\w+Router|api)\.(get|post|put|patch|delete|all)\(\s*(['"`])([^'"`]+)\2\s*(,.*)?$"""
)
_URL_PATH_RE = re.compile(r"""\b(?:re_)?path\(\s*r?['"]([^'"]*)['"]\s*,\s*(?:[\w.]+\.)?(\w+)""")
_VIEW_BASES = ("APIView", "ViewSet", "GenericAPIView", "View", "ListAPIView", "CreateAPIView",
               "RetrieveAPIView", "UpdateAPIView", "DestroyAPIView", "TemplateView", "FormView",
               "CreateView", "UpdateView", "DeleteView", "DetailView", "ListView", "Resource")
_CLASS_METHODS = {
    "get": "GET", "post": "POST", "put": "PUT", "patch": "PATCH", "delete": "DELETE",
    "list": "GET", "retrieve": "GET", "create": "POST", "update": "PUT",
    "partial_update": "PATCH", "destroy": "DELETE",
}


def _start(node) -> int:
    return min([node.lineno] + [d.lineno for d in getattr(node, "decorator_list", [])])


def _src(lines: List[str], node) -> str:
    start = _start(node)
    end = getattr(node, "end_lineno", None) or node.lineno
    return "\n".join(lines[start - 1:end])


def _dec_route(dec) -> Optional[Tuple[str, List[str]]]:
    """(route, methods) when the decorator registers an HTTP route."""
    call = dec if isinstance(dec, ast.Call) else None
    func = call.func if call else dec
    attr = func.attr if isinstance(func, ast.Attribute) else (func.id if isinstance(func, ast.Name) else "")
    if attr == "api_view":
        methods: List[str] = []
        if call and call.args and isinstance(call.args[0], (ast.List, ast.Tuple)):
            methods = [
                str(e.value).upper() for e in call.args[0].elts
                if isinstance(e, ast.Constant) and isinstance(e.value, str)
            ]
        return "", methods or ["GET"]
    if attr not in _HTTP_ATTRS or not call:
        return None
    route = ""
    if call.args and isinstance(call.args[0], ast.Constant) and isinstance(call.args[0].value, str):
        route = call.args[0].value
    elif attr in ("route", "api_route"):
        return None
    methods = []
    if attr in ("route", "api_route"):
        for kw in call.keywords:
            if kw.arg == "methods" and isinstance(kw.value, (ast.List, ast.Tuple)):
                methods = [
                    str(e.value).upper() for e in kw.value.elts
                    if isinstance(e, ast.Constant) and isinstance(e.value, str)
                ]
        methods = methods or ["GET"]
    else:
        methods = [attr.upper()]
    return route, methods


def _arg_names(node) -> List[str]:
    a = node.args
    return [x.arg for x in list(getattr(a, "posonlyargs", [])) + list(a.args) + list(a.kwonlyargs)]


def _finish_py_entry(e: Entry) -> Entry:
    text = e.text
    e.is_login = bool(_LOGIN_NAME_RE.search(e.name) or _LOGIN_NAME_RE.search(e.route)
                      or _LOGIN_BODY_RE.search(text))
    e.has_upload = bool(_UPLOAD_PY_RE.search(text))
    e.mutating = bool(set(e.methods) & _MUTATING)
    e.explicit_public = bool(re.search(r"permission_classes[^\n]*AllowAny|AllowAny", text))
    if e.explicit_public:
        e.protected = False
    else:
        e.protected = bool(
            _AUTH_DECOR_RE.search(text)
            or re.search(r"Depends\([^)]*(user|auth|token|current|security|oauth)", text, re.I)
            or _AUTH_BODY_RE.search(text)
            or any("LoginRequired" in b or "PermissionRequired" in b for b in e.base_names)
        )
    e.kind = "login" if e.is_login else ("upload" if e.has_upload else e.kind)
    return e


def _py_entries(path: str, src: str, urlmap: Dict[str, str]) -> List[Entry]:
    try:
        tree = ast.parse(src)
    except (SyntaxError, ValueError, RecursionError):
        return []
    lines = src.splitlines()
    out: List[Entry] = []
    claimed = set()
    base = Path(path).name
    for node in ast.walk(tree):
        if not isinstance(node, ast.ClassDef):
            continue
        bases = []
        for b in node.bases:
            bases.append(b.attr if isinstance(b, ast.Attribute) else (b.id if isinstance(b, ast.Name) else ""))
        if not any(any(v in b for v in _VIEW_BASES) for b in bases):
            continue
        methods: List[str] = []
        for item in node.body:
            if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                claimed.add(id(item))
                if item.name in _CLASS_METHODS:
                    methods.append(_CLASS_METHODS[item.name])
        joined = " ".join(bases)
        if "ModelViewSet" in joined:
            methods += ["GET", "POST", "PUT", "PATCH", "DELETE"]
        elif re.search(r"Create|Update|Destroy|Delete", joined):
            methods += [m for m, k in (("POST", "Create"), ("PUT", "Update"), ("DELETE", "Destroy"), ("DELETE", "Delete"))
                        if k in joined]
        methods = sorted(set(methods)) or ["GET"]
        e = Entry(
            kind="view", path=path, line=node.lineno, name=node.name,
            route=urlmap.get(node.name, ""), methods=methods, lang="py",
            text=_src(lines, node), base_names=bases, start=_start(node),
        )
        e.params = [
            a for item in node.body
            if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef))
            for a in _arg_names(item) if _ID_PARAM_RE.match(a)
        ][:1]
        # class-level id lookups (RetrieveUpdateDestroy / ModelViewSet) are
        # id-addressed even though the id is not a function argument
        if not e.params and (re.search(r"Retrieve|Update|Destroy|ModelViewSet|Detail", joined) or "<" in e.route):
            e.params = ["pk"]
        out.append(_finish_py_entry(e))
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) or id(node) in claimed:
            continue
        route_info = None
        for dec in node.decorator_list:
            route_info = _dec_route(dec) or route_info
        args = _arg_names(node)
        is_view_file = "view" in base.lower() and bool(args) and args[0] in ("request", "req")
        if not route_info and not is_view_file and node.name not in urlmap:
            continue
        route, methods = route_info or ("", [])
        route = route or urlmap.get(node.name, "")
        text = _src(lines, node)
        if not methods:
            methods = ["POST"] if re.search(r"request\.method\s*==\s*['\"]POST|request\.POST\b|request\.FILES", text) else ["GET"]
        e = Entry(
            kind="api" if route_info else "view", path=path, line=node.lineno,
            name=node.name, route=route, methods=methods, lang="py", text=text,
            params=[a for a in args if _ID_PARAM_RE.match(a)], start=_start(node),
        )
        out.append(_finish_py_entry(e))
    return out


def _js_entries(path: str, src: str) -> List[Entry]:
    lines = src.splitlines()
    hits = []
    for i, line in enumerate(lines):
        m = _ROUTE_JS_RE.search(line)
        if m:
            hits.append((i, m))
    out: List[Entry] = []
    for n, (i, m) in enumerate(hits):
        end = hits[n + 1][0] if n + 1 < len(hits) else min(len(lines), i + 60)
        end = min(end, i + 60)
        text = "\n".join(lines[i:end])
        route = m.group(3)
        method = m.group(1).upper()
        argpart = m.group(4) or ""
        e = Entry(
            kind="api", path=path, line=i + 1, name=route, route=route,
            methods=[method] if method != "ALL" else ["GET", "POST"], lang="js", text=text, start=i + 1,
            params=[p for p in re.findall(r":(\w+)", route) if _ID_PARAM_RE.match(p)],
        )
        e.is_login = bool(_LOGIN_NAME_RE.search(route) or _LOGIN_BODY_RE.search(text))
        e.has_upload = bool(_UPLOAD_JS_RE.search(text))
        e.mutating = bool(set(e.methods) & _MUTATING)
        e.protected = bool(
            re.search(r"(?i)auth|protect|verifyToken|jwt|passport\.authenticate|requireLogin|isLoggedIn|ensureLoggedIn|guard|session", argpart)
            or _AUTH_BODY_RE.search(text)
        )
        e.kind = "login" if e.is_login else ("upload" if e.has_upload else "api")
        out.append(e)
    return out


def _php_entry(path: str, src: str) -> List[Entry]:
    if not re.search(r"\$_(POST|GET|REQUEST|FILES)\b", src):
        return []
    e = Entry(kind="page", path=path, line=1, name=Path(path).name, route=path, lang="php", text=src, start=1)
    e.methods = ["POST"] if re.search(r"\$_(POST|FILES)\b", src) else ["GET"]
    e.mutating = "POST" in e.methods
    e.is_login = bool(_LOGIN_BODY_RE.search(src) or re.search(r"\$_POST\[\s*['\"]pass", src))
    e.has_upload = bool(_UPLOAD_PHP_RE.search(src))
    e.protected = bool(_AUTH_BODY_RE.search(src))
    e.params = [p for p in re.findall(r"\$_(?:GET|REQUEST)\[\s*['\"](\w+)['\"]", src) if _ID_PARAM_RE.match(p)]
    e.kind = "login" if e.is_login else ("upload" if e.has_upload else "page")
    return [e]


_FORM_RE = re.compile(r"(?is)<form\b([^>]*)>(.*?)(?:</form>|$)")


def _forms(path: str, src: str) -> List[Dict[str, object]]:
    out = []
    for m in _FORM_RE.finditer(src):
        attrs, inner = m.group(1), m.group(2)[:4000]
        method = re.search(r"""method\s*=\s*['"]?(\w+)""", attrs, re.I)
        action = re.search(r"""action\s*=\s*['"]([^'"]*)""", attrs, re.I)
        out.append({
            "path": path,
            "line": src.count("\n", 0, m.start()) + 1,
            "method": (method.group(1).upper() if method else "GET"),
            "action": action.group(1) if action else "",
            "has_password": bool(re.search(r"""type\s*=\s*['"]?password""", inner, re.I)),
            "has_file": bool(re.search(r"""type\s*=\s*['"]?file""", inner, re.I)),
        })
    return out


def map_entries(files: List[Tuple[str, str]]) -> Tuple[List[Entry], List[Dict[str, object]]]:
    urlmap: Dict[str, str] = {}
    for rel, body in files:
        if rel.endswith("urls.py"):
            for route, name in _URL_PATH_RE.findall(body):
                urlmap.setdefault(name, "/" + route.lstrip("/"))
    entries: List[Entry] = []
    forms: List[Dict[str, object]] = []
    for rel, body in files:
        if _is_test_path(rel):
            continue
        low = rel.lower()
        if low.endswith(".py"):
            entries.extend(_py_entries(rel, body, urlmap))
        elif low.endswith((".js", ".jsx", ".ts", ".tsx", ".mjs")):
            entries.extend(_js_entries(rel, body))
        elif low.endswith(".php"):
            entries.extend(_php_entry(rel, body))
        elif low.endswith((".html", ".htm", ".jinja", ".jinja2", ".j2")):
            forms.extend(_forms(rel, body))
    return entries, forms


# ---------------------------------------------------------------------------
# hunting

_THROTTLE_HANDLER_RE = re.compile(
    r"(?i)throttl|ratelimit|rate_limit|lockout|lock_out|failed_attempt|login_attempts|attempts|axes|limiter|"
    r"slowDown|cooldown|too_many|429"
)
_UPLOAD_VALID_RE = re.compile(
    r"(?i)extension|\.suffix|splitext|content_type|mimetype|\bmime\b|allowed|magic|imghdr|"
    r"FileExtensionValidator|max_size|MAX_|\.size\b|limits|fileFilter|getimagesize|finfo|endswith\("
)
_UPLOAD_SAFE_NAME_RE = re.compile(r"(?i)secure_filename|uuid|random|hashlib|slugify|basename|sanitize|crypto|randomBytes")
_UPLOAD_CLIENT_NAME_RE = re.compile(
    r"(?i)\.name\b|\bfilename\b|originalname|getClientOriginalName|\$_FILES\[[^\]]+\]\[\s*['\"]name"
)
_DUMP_USERS_RE = re.compile(
    r"\b(?:User|Account|Customer|Member|Profile)\w*\.(?:objects\.all\(\)|query\.all\(\)|find\(\s*\{\s*\}\s*\)|findAll\(\s*\)|find\(\s*\))"
)
_ADMIN_RE = re.compile(r"(?i)is_staff|is_superuser|IsAdminUser|admin|role|has_perm|permission|staff")
_SECRET_PATTERNS = [
    (re.compile(r"AKIA[0-9A-Z]{16}"), "AWS access key"),
    (re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----"), "private key"),
    (re.compile(r"\bghp_[A-Za-z0-9]{36}\b"), "GitHub token"),
    (re.compile(r"\bsk-[A-Za-z0-9]{32,}\b"), "API secret key"),
    (re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b"), "Slack token"),
    (re.compile(r"\bAIza[0-9A-Za-z_\-]{35}\b"), "Google API key"),
]
_SECRET_ASSIGN_RE = re.compile(
    r"""(?i)\b(secret|password|passwd|api[_-]?key|access[_-]?token|auth[_-]?token|private[_-]?key)\w*\s*[:=]\s*['"]([^'"\n]{8,})['"]"""
)
_PLACEHOLDER_RE = re.compile(r"(?i)change|your[_-]|xxx|example|<|placeholder|dummy|todo|env|\$\{|process\.|os\.|secret_here|\*\*\*")
_JWT_OFF_RE = re.compile(
    r"""(?i)verify_signature['"]?\s*[:=]\s*False|algorithms\s*=\s*\[[^\]]*['"]none['"]|jwt\.decode\([^)]*verify\s*=\s*False|alg['"]?\s*:\s*['"]none"""
)
_REQ_DATA_RE = re.compile(r"request\.(POST|GET|data|args|form|json|values)|req\.(body|query|params)|\$_(GET|POST|REQUEST)")


def _mask(text: str) -> str:
    return re.sub(r"([A-Za-z0-9_\-]{4})[A-Za-z0-9_\-]{4,}", r"\1***", text)[:160]


def _line_of(text: str, regex, start: int = 0) -> int:
    m = regex.search(text)
    return start + text.count("\n", 0, m.start()) if m else start


def _line_text(files_by_path: Dict[str, str], path: str, line: int) -> str:
    body = files_by_path.get(path)
    if body is None or line < 1:
        return ""
    lines = body.splitlines()
    return lines[line - 1].strip() if line <= len(lines) else ""


def _mk(check: str, family: str, entry: Optional[Entry], path: str, line: int,
        severity: str, confidence: str, evidence: str = "", mitigation: str = "") -> Finding:
    title, claim, why, fix = _TEXTS.get(check, (check, check, "", ""))
    return Finding(
        check=check, family=family, path=path, line=line, severity=severity,
        confidence=confidence, entry=(f"{entry.methods[0] if entry and entry.methods else ''} {entry.route or entry.name}".strip() if entry else ""),
        evidence=evidence, mitigation=mitigation, title_ar=title, claim=claim,
        why_ar=why, fix_ar=fix,
    )


def _entry_findings(e: Entry, files_by_path: Dict[str, str]) -> List[Finding]:
    out: List[Finding] = []
    text = e.text
    name_route = f"{e.name} {e.route}"
    public_name = bool(_PUBLIC_NAME_RE.search(name_route)) or e.is_login

    def ev(regex) -> Tuple[int, str]:
        line = _line_of(text, regex, e.start or e.line)
        return line, _line_text(files_by_path, e.path, line)

    if e.is_login and not _THROTTLE_HANDLER_RE.search(text):
        line, evid = e.line, _line_text(files_by_path, e.path, e.line)
        out.append(_mk("login_no_throttle", "auth", e, e.path, line, "high", "high", evid, "throttle"))

    lookup = _JS_LOOKUP_RE if e.lang == "js" else _PY_LOOKUP_RE
    if e.lang == "php":
        lookup = re.compile(r"(?i)WHERE\s+\w*id\s*=")
    if e.params and lookup.search(text) and not _OWNER_RE.search(text):
        line, evid = ev(lookup)
        out.append(_mk("idor", "idor", e, e.path, line, "high", "medium", evid, "object_perm"))
    elif e.lang == "js" and not e.params:
        m = re.search(r"req\.params\.(id|\w+Id)\b", text)
        if m and _JS_LOOKUP_RE.search(text) and not _OWNER_RE.search(text):
            line, evid = ev(_JS_LOOKUP_RE)
            out.append(_mk("idor", "idor", e, e.path, line, "high", "medium", evid, "object_perm"))

    if not e.protected and not public_name:
        reads = bool(_READ_RE.search(text))
        if e.mutating and (reads or e.kind in ("api", "view")):
            sev = "high"
        elif reads and not e.mutating:
            sev = "medium"
        else:
            sev = ""
        if sev:
            line, evid = e.line, _line_text(files_by_path, e.path, e.line)
            if e.explicit_public:
                line, evid = ev(_ALLOWANY_RE)
            out.append(_mk("missing_auth", "authz", e, e.path, line, sev, "medium", evid, "auth_global"))

    if _DUMP_USERS_RE.search(text) and not _ADMIN_RE.search(text) and not public_name:
        line, evid = ev(_DUMP_USERS_RE)
        out.append(_mk("bulk_user_dump", "data", e, e.path, line, "high", "medium", evid, "auth_global"))

    if e.has_upload:
        valid = bool(_UPLOAD_VALID_RE.search(text))
        safe = bool(_UPLOAD_SAFE_NAME_RE.search(text))
        client = bool(_UPLOAD_CLIENT_NAME_RE.search(text))
        if not valid:
            out.append(_mk("upload_unrestricted", "upload", e, e.path, e.line, "high", "high",
                           _line_text(files_by_path, e.path, e.line), "upload_global"))
        elif client and not safe:
            line, evid = ev(_UPLOAD_CLIENT_NAME_RE)
            out.append(_mk("upload_client_filename", "upload", e, e.path, line, "medium", "medium", evid))
    return out


def _py_sql_findings(path: str, src: str, files_by_path: Dict[str, str]) -> List[Finding]:
    try:
        tree = ast.parse(src)
    except (SyntaxError, ValueError, RecursionError):
        return []
    out: List[Finding] = []
    for fn in [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))] + [tree]:
        tainted = set()
        body_nodes = list(ast.walk(fn)) if fn is not tree else [n for n in tree.body if not isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))]
        for node in body_nodes:
            if isinstance(node, ast.Assign) and any(
                isinstance(x, ast.Attribute) and "request" in ast.dump(x)[:200] for x in ast.walk(node.value)
            ):
                for t in node.targets:
                    if isinstance(t, ast.Name):
                        tainted.add(t.id)
        for node in body_nodes:
            if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
                continue
            if node.func.attr not in ("execute", "executemany", "raw", "extra", "text") or not node.args:
                continue
            arg = node.args[0]
            if not staticgate._dynamic_str(arg):
                continue
            names = {x.id for x in ast.walk(arg) if isinstance(x, ast.Name)}
            from_request = bool(names & tainted) or any(
                isinstance(x, ast.Attribute) and isinstance(x.value, ast.Name) and x.value.id in ("request", "req")
                for x in ast.walk(arg)
            )
            line = node.lineno
            out.append(_mk(
                "sqli", "sqli", None, path, line,
                "critical" if from_request else "high",
                "high" if from_request else "medium",
                _line_text(files_by_path, path, line),
            ))
    seen = set()
    uniq = []
    for f in out:
        if (f.path, f.line) not in seen:
            seen.add((f.path, f.line))
            uniq.append(f)
    return uniq


_JS_SQL_RE = re.compile(r"""\.(query|execute|raw)\(\s*(`[^`]*\$\{|['"][^'"]*['"]\s*\+)""")
_PHP_SQL_RE = re.compile(r"""(?i)(select|insert|update|delete)\b[^;\n]*['"\s.]\$_(GET|POST|REQUEST)\[|mysqli?_query\([^;\n]*\$_(GET|POST|REQUEST)""")


def _regex_sql_findings(path: str, src: str, files_by_path: Dict[str, str]) -> List[Finding]:
    low = path.lower()
    regex = _JS_SQL_RE if low.endswith((".js", ".jsx", ".ts", ".tsx", ".mjs")) else (
        _PHP_SQL_RE if low.endswith(".php") else None)
    if regex is None:
        return []
    out = []
    for i, line in enumerate(src.splitlines(), 1):
        if regex.search(line):
            req = bool(_REQ_DATA_RE.search(line)) or bool(re.search(r"\$\{\s*(req\.|\w*id\b|\w*name\b)", line))
            out.append(_mk("sqli", "sqli", None, path, i, "critical" if req else "high",
                           "high" if req else "medium", line.strip()))
    return out


def _misc_findings(path: str, src: str, files_by_path: Dict[str, str]) -> List[Finding]:
    out: List[Finding] = []
    low = path.lower()
    name = Path(path).name.lower()
    if low.endswith((".pem", ".key")) or name in ("id_rsa", "id_ed25519"):
        out.append(_mk("private_key_file", "secret", None, path, 1, "critical", "high", "[file]"))
        return out
    if low.endswith(".md") or _is_test_path(path):
        return out
    if name.startswith("requirements") or name in ("package-lock.json",):
        return out
    for i, line in enumerate(src.splitlines(), 1):
        for regex, label in _SECRET_PATTERNS:
            if regex.search(line):
                out.append(_mk("secret_in_repo", "secret", None, path, i,
                               "critical" if "private" in label or "AWS" in label else "high",
                               "high", f"{label}: {_mask(line.strip())}"))
                break
        else:
            if not low.endswith(".py"):
                m = _SECRET_ASSIGN_RE.search(line)
                if m and not _PLACEHOLDER_RE.search(m.group(2)):
                    out.append(_mk("secret_in_repo", "secret", None, path, i, "high", "medium",
                                   _mask(line.strip())))
        if _JWT_OFF_RE.search(line):
            out.append(_mk("jwt_verify_off", "auth", None, path, i, "high", "high", line.strip()))
    return out


def _serializer_findings(path: str, src: str, files_by_path: Dict[str, str]) -> List[Finding]:
    if not path.endswith(".py"):
        return []
    try:
        tree = ast.parse(src)
    except (SyntaxError, ValueError, RecursionError):
        return []
    out: List[Finding] = []
    for cls in ast.walk(tree):
        if not isinstance(cls, ast.ClassDef):
            continue
        base_names = " ".join(
            (b.attr if isinstance(b, ast.Attribute) else getattr(b, "id", "")) for b in cls.bases
        )
        if "Serializer" not in base_names:
            continue
        for meta in cls.body:
            if not (isinstance(meta, ast.ClassDef) and meta.name == "Meta"):
                continue
            model = ""
            all_line = 0
            for item in meta.body:
                if isinstance(item, ast.Assign) and isinstance(item.targets[0], ast.Name):
                    if item.targets[0].id == "model":
                        v = item.value
                        model = v.id if isinstance(v, ast.Name) else (v.attr if isinstance(v, ast.Attribute) else "")
                    if item.targets[0].id == "fields" and isinstance(item.value, ast.Constant) and item.value.value == "__all__":
                        all_line = item.lineno
            if all_line:
                sensitive = bool(re.search(r"(?i)user|account|customer|member|profile|auth", model))
                out.append(_mk("serializer_all_fields", "data", None, path, all_line,
                               "high" if sensitive else "medium", "medium",
                               _line_text(files_by_path, path, all_line)))
    return out


def _form_findings(forms: List[Dict[str, object]], files_by_path: Dict[str, str]) -> List[Finding]:
    out = []
    for f in forms:
        path, line = str(f["path"]), int(f["line"])  # type: ignore[arg-type]
        evid = _line_text(files_by_path, path, line)
        if f["has_password"] and f["method"] == "GET":
            out.append(_mk("password_in_get_form", "auth", None, path, line, "high", "high", evid))
        if f["has_password"] and str(f["action"]).lower().startswith("http://"):
            out.append(_mk("form_action_http", "auth", None, path, line, "high", "high", evid))
    return out


def _baseline_findings(files: List[Tuple[str, str]], files_by_path: Dict[str, str]) -> List[Finding]:
    out: List[Finding] = []
    for sf in staticgate.security_checklist(files):
        if sf.check == "upload_path_from_client_name" and _UPLOAD_SAFE_NAME_RE.search(
            files_by_path.get(sf.path, "")
        ):
            continue  # the checklist matches the name; the file does sanitize it
        family, sev = _BASELINE_MAP.get(sf.check, ("other", "medium"))
        title = sf.message_ar
        out.append(Finding(
            check=sf.check, family=family, path=sf.path, line=sf.line, severity=sev,
            confidence="high", entry="", evidence=_line_text(files_by_path, sf.path, sf.line),
            title_ar=title, claim=sf.message, why_ar="", fix_ar=sf.message,
        ))
    return out


# ---------------------------------------------------------------------------
# independent verification (second pass)

_MITIGATIONS: Dict[str, Tuple[re.Pattern, str, str]] = {
    "throttle": (
        re.compile(
            r"(?i)django-axes|\baxes\b|DEFAULT_THROTTLE|flask[-_]limiter|\bLimiter\(|express-rate-limit|rateLimit\(|"
            r"slowapi|fastapi-limiter|ratelimit|rate_limit|throttle_classes"
        ),
        "drop",
        "فيه حد للمحاولات على مستوى المشروع (throttling/rate limit/axes)",
    ),
    "auth_global": (
        re.compile(
            r"DEFAULT_PERMISSION_CLASSES[^\]]{0,120}IsAuthenticated|LoginRequiredMiddleware|"
            r"(?:app|router)\.use\(\s*(?:authenticate|auth|protect|requireAuth|verifyToken|jwt|passport)|"
            r"dependencies\s*=\s*\[\s*Depends\(|before_request"
        ),
        "drop",
        "فيه حماية auth عامة على مستوى المشروع",
    ),
    "object_perm": (
        re.compile(r"has_object_permission|guardian|rules\.predicate|check_object_permissions"),
        "downgrade",
        "فيه نظام صلاحيات على مستوى الكائن في المشروع، محتاج مراجعة يدوية",
    ),
    "upload_global": (
        re.compile(r"(?i)FileExtensionValidator|ALLOWED_EXTENSIONS|fileFilter|DATA_UPLOAD_MAX|MAX_CONTENT_LENGTH|limits\s*:\s*\{"),
        "downgrade",
        "فيه حدود رفع عامة على مستوى المشروع، محتاج مراجعة يدوية",
    ),
}


def verify_findings(
    findings: List[Finding], files_by_path: Dict[str, str]
) -> Tuple[List[Finding], List[Tuple[Finding, str]]]:
    """Second, independent pass. Pass 1 judged each handler locally; this
    pass (a) re-reads the cited line and requires it to still hold the
    evidence the finding quotes, and (b) searches the WHOLE project for a
    mitigation pass 1 could not see. A candidate that fails (a) is dropped;
    one with a project-wide mitigation is dropped or downgraded."""
    project_text = "\n".join(
        body for p, body in files_by_path.items() if not _is_test_path(p)
    )
    kept: List[Finding] = []
    dropped: List[Tuple[Finding, str]] = []
    for f in findings:
        if f.line >= 1 and f.evidence and f.evidence != "[file]":
            actual = _line_text(files_by_path, f.path, f.line)
            ev = f.evidence
            if ev.split(": ", 1)[-1][:40] not in actual and actual[:60] not in ev and ev[:60] not in actual:
                if f.family not in ("secret",):
                    dropped.append((f, "السطر المذكور مبقاش يطابق الدليل"))
                    continue
        mit = _MITIGATIONS.get(f.mitigation) if f.mitigation else None
        if mit and mit[0].search(project_text):
            _rx, action, why = mit
            if action == "drop":
                dropped.append((f, why))
                continue
            f.status = "downgraded"
            f.confidence = "low"
            f.note = why
        kept.append(f)
    return kept, dropped


# ---------------------------------------------------------------------------
# optional skeptical model pass (verify only, never add)

_VERDICT_RE = re.compile(r"(?im)^\W*(CONFIRMED|REFUTED|UNSURE)\b")


def _snippet(files_by_path: Dict[str, str], f: Finding, radius: int = 14) -> str:
    body = files_by_path.get(f.path, "")
    lines = body.splitlines()
    if not lines:
        return ""
    lo = max(0, f.line - 1 - radius)
    hi = min(len(lines), f.line + radius)
    return "\n".join(f"{i + 1}: {lines[i]}" for i in range(lo, hi))[:2500]


def model_verify(
    findings: List[Finding], files_by_path: Dict[str, str], llm, model: str,
    limit: int = 12,
) -> Tuple[str, bool]:
    """Ask a skeptical model to CONFIRM or REFUTE the strongest findings.
    Returns (note, used). REFUTED downgrades (a small model must not be
    able to erase a real hole); CONFIRMED marks static+model; anything
    else leaves the finding exactly as it was."""
    from wk_core.llm import LLMError

    ranked = sorted(findings, key=lambda f: (_SEV_RANK.get(f.severity, 9), f.path, f.line))
    checked = unparsed = 0
    for f in ranked[:limit]:
        code = _snippet(files_by_path, f)
        if not code:
            continue
        prompt = (
            "You are a skeptical application-security reviewer. Decide whether the claim below is a REAL, exploitable "
            "problem in this code, or a false alarm (for example a check you can see in the excerpt, or a framework "
            "default that already prevents it).\n\n"
            f"CLAIM: {f.claim}\nFILE: {f.path} (cited line {f.line})\n\nCODE:\n{code}\n\n"
            "Reply with the first line exactly one word: CONFIRMED, REFUTED or UNSURE. Then one short sentence why."
        )
        try:
            reply = llm.chat(
                model,
                [{"role": "system", "content": "You verify security findings. Be strict and brief."},
                 {"role": "user", "content": prompt}],
                temperature=0.0,
                max_tokens=120,
            )
        except LLMError as exc:
            return (f"الموديل مش متاح ({str(exc)[:80]}): التحقق اتعمل بالفحص الثابت بس", checked > 0)
        except Exception as exc:  # noqa: BLE001 - a broken backend must not kill the audit
            return (f"الموديل رمى خطأ ({type(exc).__name__}): التحقق اتعمل بالفحص الثابت بس", checked > 0)
        checked += 1
        m = _VERDICT_RE.search(reply if isinstance(reply, str) else "")
        if not m:
            unparsed += 1
            continue
        verdict = m.group(1).upper()
        if verdict == "CONFIRMED":
            f.verified_by = "static+model"
        elif verdict == "REFUTED":
            f.status = "downgraded"
            f.confidence = "low"
            f.note = "الموديل شكّك في الملاحظة دي: محتاجة مراجعة بشرية قبل ما تتصلّح"
    if checked and unparsed == checked:
        return ("الموديل مردّش بصيغة مفهومة على أي ملاحظة: تجاهلت رأيه والنتيجة ثابتة بس", False)
    if checked == 0:
        return ("", False)
    note = f"الموديل راجع {checked} ملاحظة" + (f" ({unparsed} ردود مش مفهومة اتتجاهلت)" if unparsed else "")
    return (note, True)


# ---------------------------------------------------------------------------
# patches (mechanical fixes only; never applied)

_DEBUG_RE = re.compile(r"^(\s*)DEBUG\s*=\s*True\b.*$")
_SECRET_LINE_RE = re.compile(r"""^(\s*)([A-Za-z_]\w*)\s*=\s*(['"]).+\3\s*(#.*)?$""")
_ALLOWANY_RE = re.compile(r"AllowAny")


def _with_import_os(lines: List[str]) -> List[str]:
    if any(re.match(r"\s*import\s+os\b", ln) for ln in lines):
        return lines
    idx = 0
    for i, ln in enumerate(lines):
        if ln.startswith("from __future__"):
            idx = i + 1
    return lines[:idx] + ["import os"] + lines[idx:]


def make_patch(f: Finding, body: str) -> str:
    """A unified diff when the fix is mechanical, else ''."""
    if f.line < 1 or not f.path.endswith(".py"):
        return ""
    lines = body.splitlines()
    if f.line > len(lines):
        return ""
    old = lines[f.line - 1]
    new_lines = list(lines)
    if f.check == "debug_on" and _DEBUG_RE.match(old):
        ind = _DEBUG_RE.match(old).group(1)  # type: ignore[union-attr]
        new_lines[f.line - 1] = f'{ind}DEBUG = os.environ.get("DEBUG", "0") == "1"'
        new_lines = _with_import_os(new_lines)
    elif f.check in ("hardcoded_secret", "secret_in_repo") and _SECRET_LINE_RE.match(old):
        m = _SECRET_LINE_RE.match(old)
        ind, var = m.group(1), m.group(2)  # type: ignore[union-attr]
        new_lines[f.line - 1] = f'{ind}{var} = os.environ["{var}"]'
        new_lines = _with_import_os(new_lines)
    elif f.check == "missing_auth" and _ALLOWANY_RE.search(old) and "import" not in old:
        new_lines[f.line - 1] = old.replace("AllowAny", "IsAuthenticated")
        for i, ln in enumerate(new_lines):
            if re.match(r"\s*from\s+\S*permissions\S*\s+import\b", ln) and "IsAuthenticated" not in ln:
                new_lines[i] = ln.rstrip() + ", IsAuthenticated"
                break
    else:
        return ""
    if new_lines == lines:
        return ""
    diff = difflib.unified_diff(
        lines, new_lines, f"a/{f.path}", f"b/{f.path}", lineterm="", n=2
    )
    return "\n".join(diff) + "\n"


# ---------------------------------------------------------------------------
# orchestration


def run_audit(root: Path, llm=None, model: str = "", model_limit: int = 12) -> AuditResult:
    files = collect_files(Path(root))
    return audit_files(files, llm=llm, model=model, model_limit=model_limit)


def audit_files(files: List[Tuple[str, str]], llm=None, model: str = "", model_limit: int = 12) -> AuditResult:
    files_by_path = dict(files)
    result = AuditResult(files_scanned=len(files))
    entries, forms = map_entries(files)
    result.entries, result.forms = entries, forms

    candidates: List[Finding] = []
    for e in entries:
        candidates.extend(_entry_findings(e, files_by_path))
    for rel, body in files:
        if _is_test_path(rel):
            continue
        candidates.extend(_py_sql_findings(rel, body, files_by_path))
        candidates.extend(_regex_sql_findings(rel, body, files_by_path))
        candidates.extend(_serializer_findings(rel, body, files_by_path))
        candidates.extend(_misc_findings(rel, body, files_by_path))
    candidates.extend(_form_findings(forms, files_by_path))
    py_for_checklist = [(p, b) for p, b in files if not _is_test_path(p)]
    have_throttle_finding = any(c.check == "login_no_throttle" for c in candidates)
    for bf in _baseline_findings(py_for_checklist, files_by_path):
        if bf.check == "no_rate_limiting" and have_throttle_finding:
            continue
        candidates.append(bf)

    # one finding per (family, location)
    seen = set()
    unique: List[Finding] = []
    for c in sorted(candidates, key=lambda f: (_SEV_RANK.get(f.severity, 9), f.path, f.line)):
        key = (c.family, c.path, c.line if c.line else c.check)
        if key in seen:
            continue
        seen.add(key)
        unique.append(c)

    kept, dropped = verify_findings(unique, files_by_path)
    if llm is not None and kept:
        result.model_note, result.model_used = model_verify(kept, files_by_path, llm, model, model_limit)

    kept.sort(key=lambda f: (_SEV_RANK.get(f.severity, 9), f.status == "downgraded", f.path, f.line))
    for i, f in enumerate(kept, 1):
        f.id = f"SEC-{i:03d}"
        patch = make_patch(f, files_by_path.get(f.path, ""))
        if patch:
            f.patch = patch
            f.patch_file = f"{f.id}.diff"
    result.findings, result.dropped = kept, dropped
    return result


# ---------------------------------------------------------------------------
# report


def _loc(f: Finding) -> str:
    return f"{f.path}:{f.line}" if f.line else f.path


def render_report(r: AuditResult) -> str:
    confirmed = [f for f in r.findings if f.status == "confirmed"]
    down = [f for f in r.findings if f.status == "downgraded"]
    counts = {s: sum(1 for f in confirmed if f.severity == s) for s in SEVERITIES}
    out = ["# تقرير الفحص الأمني", ""]
    out.append(
        f"اتفحص {r.files_scanned} ملف، واتلقى {len(r.entries)} نقطة دخول و{len(r.forms)} فورم. "
        "الفحص بيقرا الكود بس، مبيشغّلش حاجة ومبيعدّلش حاجة."
    )
    out.append("")
    out.append("| الخطورة | العدد (مؤكدة) |")
    out.append("|---|---|")
    for s in SEVERITIES:
        out.append(f"| {_SEV_AR[s]} | {counts[s]} |")
    out.append("")
    out.append(
        f"مؤكدة: {len(confirmed)} | محتاجة مراجعة بشرية: {len(down)} | "
        f"اتشالت بعد التحقق: {len(r.dropped)}"
    )
    if r.model_note:
        out.append(f"الموديل: {r.model_note}")
    elif not r.model_used:
        out.append("التحقق بالموديل: مش شغّال في الفحص ده (الفحص الثابت والتحقق المستقل بس).")
    out.append("")

    if not r.findings:
        out.append("## النتيجة")
        out.append("")
        out.append(
            "مفيش ملاحظات اتأكدت. ده مش ضمان إن المشروع آمن: الفحص بيمسك الأنماط الشائعة بس "
            "(راجع قسم «حدود الفحص»)."
        )
        out.append("")

    def block(f: Finding) -> List[str]:
        b = [f"### {f.id} - {f.title_ar}", ""]
        b.append(f"- الخطورة: **{_SEV_AR[f.severity]}** | الثقة: {_CONF_AR[f.confidence]} | "
                 f"التحقق: {'ثابت + موديل' if f.verified_by == 'static+model' else 'ثابت (مستقل)'}")
        b.append(f"- المكان: `{_loc(f)}`" + (f" | نقطة الدخول: `{f.entry}`" if f.entry else ""))
        if f.evidence:
            b.append(f"- الدليل: `{f.evidence[:140]}`")
        if f.why_ar:
            b.append(f"- ليه ينفع يتستغل: {f.why_ar}")
        if f.note:
            b.append(f"- ملاحظة التحقق: {f.note}")
        b.append(f"- الإصلاح المقترح: {f.fix_ar}")
        if f.patch_file:
            b.append(f"- باتش جاهز للمراجعة: `{PATCH_DIR}/{f.patch_file}` (مبيتطبّقش لوحده)")
        b.append("")
        return b

    if confirmed:
        out.append("## الملاحظات المؤكدة")
        out.append("")
        for f in confirmed:
            out.extend(block(f))
    if down:
        out.append("## محتاجة مراجعة بشرية (التحقق مقدرش يأكدها)")
        out.append("")
        for f in down:
            out.extend(block(f))
    if r.dropped:
        out.append("## اتشالت بعد التحقق")
        out.append("")
        for f, why in r.dropped[:30]:
            out.append(f"- `{_loc(f)}` ({f.check}): {why}")
        out.append("")

    out.append("## خريطة نقاط الدخول")
    out.append("")
    if r.entries or r.forms:
        out.append("| النوع | المسار | الطرق | الملف | الحماية |")
        out.append("|---|---|---|---|---|")
        kind_ar = {"login": "تسجيل دخول", "upload": "رفع ملفات", "api": "API", "view": "صفحة/View", "page": "صفحة"}
        for e in r.entries[:80]:
            guard = "اتلقت حماية" if e.protected else ("عامة صراحة" if e.explicit_public else "مفيش حماية ظاهرة")
            out.append(f"| {kind_ar.get(e.kind, e.kind)} | `{e.route or e.name}` | {'/'.join(e.methods)} | `{e.path}:{e.line}` | {guard} |")
        for fm in r.forms[:40]:
            tag = "فورم باسورد" if fm["has_password"] else ("فورم رفع" if fm["has_file"] else "فورم")
            out.append(f"| {tag} | `{fm['action'] or '(نفس الصفحة)'}` | {fm['method']} | `{fm['path']}:{fm['line']}` | - |")
    else:
        out.append("مفيش نقاط دخول اتلقت (ممكن الإطار مش من المدعومين: Django/DRF/Flask/FastAPI/Express/PHP).")
    out.append("")
    out.append("## حدود الفحص")
    out.append("")
    out.append("- ده فحص أنماط (AST وregex) على الأنماط الشائعة: مش بيكتشف أخطاء منطق الشغل ولا بيثبت إن الكود آمن.")
    out.append("- الحماية اللي معمولة بأسلوب غير تقليدي ممكن متتشافش فتتسجّل ملاحظة زيادة، والعكس ممكن يفوت ثغرة.")
    out.append("- الموديل بيراجع بس (يأكد أو يشكّك) ومبيألّفش ملاحظات؛ لو ضعيف أو واقف، النتيجة بتفضل ثابتة.")
    out.append("- مفيش باتش بيتطبّق لوحده: راجع كل ملف في `" + PATCH_DIR + "` وطبّقه بنفسك لو مقتنع.")
    out.append("")
    return "\n".join(out)


def _atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    from wk_core.fsutil import replace_with_retry

    replace_with_retry(tmp, path)


def write_outputs(r: AuditResult, out_dir: Path) -> Path:
    """Write the report, a JSON twin and one .diff per mechanical fix."""
    out_dir = Path(out_dir)
    pdir = out_dir / PATCH_DIR
    if pdir.is_dir():
        for old in pdir.glob("*.diff"):
            try:
                old.unlink()
            except OSError:
                pass
    for f in r.findings:
        if f.patch:
            _atomic(pdir / f.patch_file, f.patch)
    data = {
        "files_scanned": r.files_scanned,
        "entries": len(r.entries),
        "model_used": r.model_used,
        "model_note": r.model_note,
        "dropped": len(r.dropped),
        "findings": [
            {k: v for k, v in asdict(f).items() if k not in ("patch", "mitigation")}
            for f in r.findings
        ],
    }
    _atomic(out_dir / JSON_FILE, json.dumps(data, ensure_ascii=False, indent=2))
    report = out_dir / REPORT_FILE
    _atomic(report, render_report(r))
    return report


def summary_line(r: AuditResult) -> str:
    confirmed = [f for f in r.findings if f.status == "confirmed"]
    top = {s: sum(1 for f in confirmed if f.severity == s) for s in SEVERITIES}
    if not r.findings:
        return "الفحص الأمني: مفيش ملاحظات مؤكدة (فحص أنماط، مش ضمان)"
    return (
        f"الفحص الأمني: {len(confirmed)} ملاحظة مؤكدة "
        f"(حرجة {top['critical']}، عالية {top['high']}، متوسطة {top['medium']}، منخفضة {top['low']}) "
        f"و{len(r.findings) - len(confirmed)} محتاجة مراجعة - التفاصيل في {REPORT_FILE}"
    )
