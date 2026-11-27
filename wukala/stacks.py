"""Specialized tech-stack teams (M38).

Each profile tailors the architect/dev/reviewer/QA agents to one language
or framework: conventions, project layout, and test tooling go straight
into their system prompts, so a Django idea gets a Django team and a
React idea gets a React team. The stack is auto-detected from the idea
(Arabic and English keywords), forced with a #tag in the idea text, or
forced with --stack / the API "stack" field. Every team staffs named
members, each owning exactly one responsibility.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List


@dataclass(frozen=True)
class MemberSpec:
    """One named member of a stack team, with a single responsibility."""

    key: str
    title_en: str
    title_ar: str
    responsibility: str
    route_keywords: tuple  # planned files matching these go to this member


@dataclass(frozen=True)
class StackProfile:
    key: str
    title_en: str
    title_ar: str
    keywords: List[str]
    prompt_suffix: str
    members: tuple = ()


_STACKS: List[StackProfile] = [
    StackProfile(
        key="django",
        title_en="Django",
        title_ar="Django (جانجو)",
        keywords=["django", "جانجو", "دجانجو", "جنجو"],
        prompt_suffix=(
            " STACK: Django (Python). Use Django 5 conventions: a project "
            "package plus apps, models.py with proper field types and "
            "__str__, views.py (class-based where it helps), urls.py per app, "
            "templates/ with Django template syntax, settings kept minimal, "
            "and manage.py. Tests use Django's test runner (python manage.py "
            "test) with TestCase classes. Follow the Django tutorial-style "
            "layout a Django developer would recognize instantly."
        ),
        members=(
            MemberSpec(
                "models", "Models & Migrations Dev", "مطور الموديلات",
                "Django models, migrations, admin registration, and managers. Nothing else.",
                ("model", "migration", "admin", "manager"),
            ),
            MemberSpec(
                "views", "Views & URLs Dev", "مطور الفيوز",
                "Django views, URL routing, forms, and API endpoints. Nothing else.",
                ("view", "url", "form", "api", "endpoint"),
            ),
            MemberSpec(
                "templates", "Templates & Static Dev", "مطور القوالب",
                "Django templates, template tags, and static assets (CSS/JS). Nothing else.",
                ("template", "html", "static", "css", "js/"),
            ),
            MemberSpec(
                "tests", "Tests Dev", "مطور الاختبارات",
                "Django TestCase suites for the whole app. Nothing else.",
                ("test",),
            ),
        ),
    ),
    StackProfile(
        key="flask",
        title_en="Flask",
        title_ar="Flask (فلاسك)",
        keywords=["flask", "فلاسك"],
        prompt_suffix=(
            " STACK: Flask (Python). Use Flask conventions: an app factory, "
            "blueprints per feature, Jinja2 templates, and requirements.txt. "
            "Tests use pytest with a test client fixture."
        ),
        members=(
            MemberSpec(
                "blueprints", "Blueprints Dev", "مطور البلوبرنتس",
                "Flask blueprints, routes, and request handling. Nothing else.",
                ("route", "blueprint", "view", "api"),
            ),
            MemberSpec(
                "models", "Models Dev", "مطور الموديلات",
                "Data models and storage layer. Nothing else.",
                ("model", "db", "store", "data"),
            ),
            MemberSpec(
                "templates", "Templates Dev", "مطور القوالب",
                "Jinja2 templates and static assets. Nothing else.",
                ("template", "html", "static", "css"),
            ),
            MemberSpec(
                "tests", "Tests Dev", "مطور الاختبارات",
                "pytest suites with a test client fixture. Nothing else.",
                ("test",),
            ),
        ),
    ),
    StackProfile(
        key="fastapi",
        title_en="FastAPI",
        title_ar="FastAPI (فاست إيه بي آي)",
        keywords=["fastapi", "فاست اي بي اي", "fast api"],
        prompt_suffix=(
            " STACK: FastAPI (Python). Use FastAPI conventions: APIRouter per "
            "resource, Pydantic v2 models for request/response schemas, typed "
            "dependencies, and an OpenAPI-friendly layout. Tests use pytest "
            "with fastapi.testclient.TestClient."
        ),
        members=(
            MemberSpec(
                "routers", "Routers Dev", "مطور الراوترز",
                "FastAPI APIRouters and endpoint handlers. Nothing else.",
                ("router", "route", "api", "endpoint", "main"),
            ),
            MemberSpec(
                "schemas", "Schemas Dev", "مطور المخططات",
                "Pydantic v2 schemas/models for requests and responses. Nothing else.",
                ("schema", "model", "pydantic"),
            ),
            MemberSpec(
                "services", "Services Dev", "مطور الخدمات",
                "Business logic and storage services behind the routers. Nothing else.",
                ("service", "db", "store", "crud"),
            ),
            MemberSpec(
                "tests", "Tests Dev", "مطور الاختبارات",
                "pytest suites with TestClient. Nothing else.",
                ("test",),
            ),
        ),
    ),
    StackProfile(
        key="react",
        title_en="React",
        title_ar="React (ريأكت)",
        keywords=["react", "رياكت", "ريأكت", "ري اكت", "next.js", "nextjs", "نكست"],
        prompt_suffix=(
            " STACK: React (JavaScript). Use a Vite + React 18 layout: "
            "package.json with real dependencies, index.html, src/main.jsx, "
            "one component per file under src/components/, hooks instead of "
            "class components, and plain CSS per component. Tests use "
            "vitest + @testing-library/react. No CDN script tags."
        ),
        members=(
            MemberSpec(
                "components", "Components Dev", "مطور المكونات",
                "React components and pages (JSX). Nothing else.",
                ("component", "jsx", "page", "app."),
            ),
            MemberSpec(
                "state", "Hooks & State Dev", "مطور الحالة",
                "Custom hooks, state management, and API/data fetching. Nothing else.",
                ("hook", "state", "store", "api", "context"),
            ),
            MemberSpec(
                "styling", "Styling Dev", "مطور التنسيقات",
                "CSS files, theme, and responsive layout. Nothing else.",
                ("css", "style", "theme"),
            ),
            MemberSpec(
                "tests", "Tests Dev", "مطور الاختبارات",
                "vitest + Testing Library suites. Nothing else.",
                ("test",),
            ),
        ),
    ),
    StackProfile(
        key="node",
        title_en="Node.js",
        title_ar="Node.js (نود)",
        keywords=["node", "نود", "express", "اكسبرس", "إكسبريس", "javascript backend"],
        prompt_suffix=(
            " STACK: Node.js + Express (JavaScript). Use Express 4 "
            "conventions: src/ with routes/, controllers/, and models/ "
            "folders, a real package.json, and environment config via "
            "process.env with a .env.example. Tests use node:test or jest "
            "with supertest against the app."
        ),
        members=(
            MemberSpec(
                "routes", "Routes & Controllers Dev", "مطور الراوتس",
                "Express routes and controllers. Nothing else.",
                ("route", "controller", "api", "server", "app."),
            ),
            MemberSpec(
                "models", "Models & Data Dev", "مطور البيانات",
                "Data models and storage layer. Nothing else.",
                ("model", "db", "store", "data"),
            ),
            MemberSpec(
                "middleware", "Middleware Dev", "مطور الوسائط",
                "Express middleware: auth, validation, error handling. Nothing else.",
                ("middleware", "auth", "valid", "util"),
            ),
            MemberSpec(
                "tests", "Tests Dev", "مطور الاختبارات",
                "jest/node:test suites with supertest. Nothing else.",
                ("test",),
            ),
        ),
    ),
    StackProfile(
        key="laravel",
        title_en="Laravel",
        title_ar="Laravel (لارافيل)",
        keywords=["laravel", "لارافيل", "لارافل", "php", "بي اتش بي"],
        prompt_suffix=(
            " STACK: Laravel (PHP). Use Laravel 11 conventions: Eloquent "
            "models with migrations, resource controllers, FormRequest "
            "validation, Blade templates, and routes/web.php. Tests use "
            "PHPUnit feature tests with RefreshDatabase."
        ),
        members=(
            MemberSpec(
                "models", "Models & Migrations Dev", "مطور الموديلات",
                "Eloquent models, migrations, and factories. Nothing else.",
                ("model", "migration", "factory"),
            ),
            MemberSpec(
                "controllers", "Controllers Dev", "مطور الكنترولرز",
                "Resource controllers, FormRequests, and routes. Nothing else.",
                ("controller", "request", "route"),
            ),
            MemberSpec(
                "views", "Blade Views Dev", "مطور القوالب",
                "Blade templates and layout. Nothing else.",
                ("blade", "view", "template"),
            ),
            MemberSpec(
                "tests", "Tests Dev", "مطور الاختبارات",
                "PHPUnit feature tests. Nothing else.",
                ("test",),
            ),
        ),
    ),
    StackProfile(
        key="android",
        title_en="Android (Kotlin)",
        title_ar="Android native (Kotlin)",
        keywords=["android", "أندرويد", "اندرويد", "kotlin", "كوتلن", "كوتلين"],
        prompt_suffix=(
            " STACK: native Android (Kotlin). Use Android conventions: "
            "app/src/main/java/<package>/ for Activities or Jetpack Compose "
            "screens, ViewModel + StateFlow for logic, resources under "
            "app/src/main/res/ (layouts, strings, themes), AndroidManifest.xml, "
            "build.gradle.kts. Tests use JUnit4 + Espresso/Compose UI tests."
        ),
        members=(
            MemberSpec(
                "screens", "Activities & UI Dev", "مطور الشاشات",
                "Activities / Compose screens and navigation. Nothing else.",
                ("activity", "screen", "compose", "ui", "nav"),
            ),
            MemberSpec(
                "logic", "ViewModel & Logic Dev", "مطور المنطق",
                "ViewModels, repositories, data layer. Nothing else.",
                ("viewmodel", "repo", "data", "store", "model", "logic"),
            ),
            MemberSpec(
                "resources", "Resources Dev", "مطور الموارد",
                "res/ resources, manifest, gradle config. Nothing else.",
                ("res", "layout", "xml", "string", "theme", "manifest", "gradle"),
            ),
            MemberSpec(
                "tests", "Tests Dev", "مطور الاختبارات",
                "JUnit/Espresso tests. Nothing else.",
                ("test",),
            ),
        ),
    ),
    StackProfile(
        key="flutter",
        title_en="Flutter",
        title_ar="Flutter (فلاتر)",
        keywords=["flutter", "فلاتر", "فلتر", "dart", "دارت", "موبايل", "تطبيق موبايل", "mobile app"],
        prompt_suffix=(
            " STACK: Flutter (Dart). Use Flutter conventions: lib/main.dart, "
            "one widget per file under lib/widgets/ and lib/screens/, "
            "stateless widgets where possible, and pubspec.yaml. Tests use "
            "flutter_test widget tests."
        ),
        members=(
            MemberSpec(
                "screens", "Screens Dev", "مطور الشاشات",
                "App screens and navigation. Nothing else.",
                ("screen", "page", "main"),
            ),
            MemberSpec(
                "widgets", "Widgets Dev", "مطور الودجتس",
                "Reusable widgets. Nothing else.",
                ("widget", "component"),
            ),
            MemberSpec(
                "services", "State & Services Dev", "مطور الخدمات",
                "State management, models, and API services. Nothing else.",
                ("service", "state", "model", "api"),
            ),
            MemberSpec(
                "tests", "Tests Dev", "مطور الاختبارات",
                "flutter_test widget tests. Nothing else.",
                ("test",),
            ),
        ),
    ),
    StackProfile(
        key="python",
        title_en="Python",
        title_ar="Python (بايثون)",
        keywords=[],  # the default; never matched by keywords
        prompt_suffix=(
            " STACK: Python. Use a plain, dependency-light Python layout: "
            "type hints, dataclasses where they help, a main.py entry point, "
            "and tests/ with unittest or pytest-style tests runnable without "
            "third-party packages."
        ),
        members=(
            MemberSpec(
                "core", "Core Logic Dev", "مطور المنطق",
                "Core domain logic and data structures. Nothing else.",
                ("model", "core", "logic", "service", "store"),
            ),
            MemberSpec(
                "io", "CLI & IO Dev", "مطور الواجهة",
                "CLI entry point, parsing, and file IO. Nothing else.",
                ("main", "cli", "io", "util", "parser"),
            ),
            MemberSpec(
                "tests", "Tests Dev", "مطور الاختبارات",
                "unittest/pytest suites. Nothing else.",
                ("test",),
            ),
        ),
    ),
]

STACKS: Dict[str, StackProfile] = {p.key: p for p in _STACKS}
DEFAULT_STACK = "python"

# Team tags: typing #tag in the idea forces that team for the run.
TAG_ALIASES: Dict[str, str] = {
    "django": "django", "جانجو": "django", "جنگو": "django",
    "flask": "flask", "فلاسك": "flask",
    "fastapi": "fastapi", "فاست": "fastapi",
    "react": "react", "رياكت": "react", "ريأكت": "react",
    "node": "node", "نود": "node", "express": "node",
    "laravel": "laravel", "لارافيل": "laravel", "php": "laravel",
    "flutter": "flutter", "فلاتر": "flutter", "فلتر": "flutter",
    "android": "android", "أندرويد": "android", "اندرويد": "android",
    "kotlin": "android", "كوتلن": "android",
    "python": "python", "بايثون": "python",
}


def detect_stack(text: str) -> str:
    """Pick the stack matching the idea/client text. Default: python."""
    haystack = (text or "").lower()
    for profile in _STACKS:
        if any(keyword in haystack for keyword in profile.keywords):
            return profile.key
    return DEFAULT_STACK


def extract_stack_tag(text: str):
    """Pull a #team tag out of the idea. Returns (stack_key, cleaned_text).

    stack_key is "" when the text carries no known tag; cleaned_text has
    the tag token removed so it never leaks into artifacts.
    """
    import re

    match = re.search(r"#([\w؀-ۿ]+)", text or "")
    if not match:
        return "", text
    key = TAG_ALIASES.get(match.group(1).lower(), "")
    if not key:
        return "", text
    cleaned = (text[: match.start()] + text[match.end():]).strip()
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    return key, cleaned


def profile_for(key: str) -> StackProfile:
    return STACKS.get(key) or STACKS[DEFAULT_STACK]


def valid_stack(key: str) -> bool:
    return key in STACKS
