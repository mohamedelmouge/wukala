"""Django views for the wukala UI. Ported group by group from web.py."""
from __future__ import annotations

import json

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


def static_file(request, name: str):
    """Serve one file from wukala/static/. No slashes, no traversal."""
    if not name or "/" in name or "\\" in name or name.startswith("."):
        return JsonResponse({"error": "not found"}, status=404)
    target = STATIC_DIR / name
    if not target.is_file():
        return JsonResponse({"error": "not found"}, status=404)
    content_type = _CONTENT_TYPES.get(target.suffix.lower(), "application/octet-stream")
    return HttpResponse(target.read_bytes(), content_type=content_type)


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
