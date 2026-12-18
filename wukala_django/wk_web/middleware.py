"""Security middleware for the web UI.

SameOriginGuardMiddleware - refuse state-changing requests a browser
marks as cross-site. The SPA's /api/ calls carry no CSRF token, so this
plus SameSite=Strict cookies is what stops another open page from
posting to this app.

AccessMiddleware - the parts Django's LoginRequiredMiddleware cannot do:
anonymous /api/ callers get JSON 401 instead of a redirect, a logged-in
non-staff user gets 403, aggregate pages are superuser-only, and a view
addressed by run_id is 404 unless the user owns that run (404, not 403,
so the existence of someone else's run does not leak).

SecurityHeadersMiddleware - a strict CSP for our own pages; the admin is
left to Django.
"""
from __future__ import annotations

from urllib.parse import urlparse

from django.utils.deprecation import MiddlewareMixin

_UNSAFE = ("POST", "PUT", "PATCH", "DELETE")
_OPEN_PREFIXES = ("/accounts/login/", "/static/")
_SUPERUSER_ONLY = (
    "/app/stats/",
    "/app/doctor/",
    "/app/models/",
    "/app/cleanup/",
    "/api/stats",
    "/api/search",
    "/api/digest",
    "/api/config",
    "/api/doctor",
)


def cross_site_reason(method: str, host: str, origin, sec_fetch_site):
    """Why a state-changing request looks cross-site, or None when fine."""
    if method not in _UNSAFE:
        return None
    if sec_fetch_site and sec_fetch_site not in ("same-origin", "none"):
        return "Sec-Fetch-Site: " + sec_fetch_site
    if origin:
        if origin == "null" or urlparse(origin).netloc != host:
            return "Origin: " + origin
    return None


class SameOriginGuardMiddleware(MiddlewareMixin):
    def process_request(self, request):
        from django.http import JsonResponse

        why = cross_site_reason(
            request.method,
            request.get_host(),
            request.META.get("HTTP_ORIGIN"),
            request.META.get("HTTP_SEC_FETCH_SITE"),
        )
        if why:
            return JsonResponse({"error": "cross-site request refused"}, status=403)
        return None


class AccessMiddleware(MiddlewareMixin):
    @staticmethod
    def _deny(request, status, message):
        from django.http import HttpResponse, JsonResponse

        if request.path.startswith("/api/"):
            return JsonResponse({"error": message}, status=status)
        return HttpResponse(message, status=status, content_type="text/plain; charset=utf-8")

    def process_request(self, request):
        path = request.path
        if path.startswith(_OPEN_PREFIXES) or path.startswith("/admin/"):
            return None
        user = getattr(request, "user", None)
        authed = bool(user is not None and user.is_authenticated)
        if not authed:
            if path.startswith("/api/"):
                return self._deny(request, 401, "login required")
            return None  # LoginRequiredMiddleware sends the browser to the login page
        if not user.is_staff:
            return self._deny(request, 403, "staff only")
        if path.startswith(_SUPERUSER_ONLY) and not user.is_superuser:
            return self._deny(request, 403, "superuser only")
        return None

    def process_view(self, request, view_func, view_args, view_kwargs):
        run_id = view_kwargs.get("run_id")
        user = getattr(request, "user", None)
        if not run_id or user is None or not user.is_authenticated or user.is_superuser:
            return None
        if "/" in run_id or "\\" in run_id or ".." in run_id:
            return None  # the view's own validation answers 404
        from wk_runs.models import Run
        from wk_web.auth import visible_to

        run = Run.objects.filter(run_id=run_id).only("owner__username").first()
        if run is None:
            return None
        owner = run.owner.get_username() if run.owner else ""
        if visible_to(user, owner):
            return None
        return self._deny(request, 404, "not found")


class SecurityHeadersMiddleware(MiddlewareMixin):
    CSP = (
        "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data:; connect-src 'self'; object-src 'none'; "
        "base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
    )

    def process_response(self, request, response):
        if not request.path.startswith("/admin/"):
            response.headers.setdefault("Content-Security-Policy", self.CSP)
        response.headers.setdefault("Cross-Origin-Opener-Policy", "same-origin")
        return response
