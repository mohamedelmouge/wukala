"""Django views for the wukala UI. Ported group by group from web.py."""
from __future__ import annotations

import json

from django.contrib.auth.decorators import login_not_required
from django.http import HttpResponse, JsonResponse

from ..config import Config
from ..llm import OpenAICompatibleClient
from ..web import STATIC_DIR, _CONTENT_TYPES
from .context import CTX


def index(request):
    target = STATIC_DIR / "index.html"
    if not target.is_file():
        return HttpResponse(
            "wukala frontend missing: wukala/static/index.html not found",
            content_type="text/plain; charset=utf-8",
            status=500,
        )
    return HttpResponse(target.read_bytes(), content_type="text/html; charset=utf-8")


@login_not_required
def static_file(request, name: str):
    """Serve one file from wukala/static/. No slashes, no traversal."""
    if not name or "/" in name or "\\" in name or name.startswith("."):
        return JsonResponse({"error": "not found"}, status=404)
    target = STATIC_DIR / name
    if not target.is_file():
        return JsonResponse({"error": "not found"}, status=404)
    content_type = _CONTENT_TYPES.get(target.suffix.lower(), "application/octet-stream")
    return HttpResponse(target.read_bytes(), content_type=content_type)


@login_not_required
def admin_static(request, rest: str):
    """Serve django.contrib.admin static assets on the CLI's wsgiref
    server (M86). DEBUG is off by default, so Django's own dev static
    serving is out; the admin pages would load unstyled. Limited to the
    admin asset namespace through staticfiles finders (Django static
    files how-to, docs.djangoproject.com/en/5.2/howto/static-files/);
    read-only, no traversal.
    """
    import mimetypes

    from django.contrib.staticfiles import finders
    from django.http import FileResponse, HttpResponseNotFound

    if not rest or ".." in rest or rest.startswith("/"):
        return HttpResponseNotFound("not found")
    target = finders.find("admin/" + rest)
    if not target or not target.endswith(rest.split("/")[-1]):
        return HttpResponseNotFound("not found")
    content_type = mimetypes.guess_type(target)[0] or "application/octet-stream"
    return FileResponse(open(target, "rb"), content_type=content_type)


def health(request):
    ops = CTX.ops
    if ops.provider == "mock":
        return JsonResponse({"provider": "mock", "endpoint": None, "reachable": True, "models": []})
    client = OpenAICompatibleClient(
        ops.config.base_url, api_key=ops.config.api_key, timeout=5
    )
    try:
        models = client.list_models()
        return JsonResponse(
            {
                "provider": "openai",
                "endpoint": ops.config.base_url,
                "reachable": True,
                "models": models,
            }
        )
    except Exception:
        return JsonResponse(
            {
                "provider": "openai",
                "endpoint": ops.config.base_url,
                "reachable": False,
                "models": [],
            }
        )
