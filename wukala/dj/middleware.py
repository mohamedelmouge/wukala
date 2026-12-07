"""Small middleware for the loopback JSON API (M85)."""
from __future__ import annotations

from django.utils.deprecation import MiddlewareMixin


class ApiCsrfExemptMiddleware(MiddlewareMixin):
    """Exempt /api/ from CSRF enforcement.

    The SPA's fetch() calls carry no CSRF token. Since M162 the API is
    behind a session login, so this exemption is only safe because two
    other layers stop cross-site writes: the session cookie is
    SameSite=Strict (a browser never attaches it to a cross-site
    request) and SameOriginGuardMiddleware refuses any write whose
    Origin / Sec-Fetch-Site says cross-site. The Django admin and every
    /app/ form keep Django's own CSRF check. This sets the same flag the
    standard @csrf_exempt decorator sets (CsrfViewMiddleware honors it).
    """

    def process_request(self, request):
        if request.path.startswith("/api/"):
            request._dont_enforce_csrf_checks = True


_UNSAFE = ("POST", "PUT", "PATCH", "DELETE")


def cross_site_reason(method: str, host: str, origin, sec_fetch_site):
    """Why a state-changing request looks cross-site, or None when fine.

    Browsers always send Sec-Fetch-Site and/or Origin on cross-site
    writes, and a page the user happens to have open cannot forge them.
    Non-browser clients (curl, scripts, tests) send neither and pass.
    """
    if method not in _UNSAFE:
        return None
    if sec_fetch_site and sec_fetch_site not in ("same-origin", "none"):
        return "Sec-Fetch-Site: " + sec_fetch_site
    if origin:
        from urllib.parse import urlparse

        if origin == "null" or urlparse(origin).netloc != host:
            return "Origin: " + origin
    return None


class SameOriginGuardMiddleware(MiddlewareMixin):
    """Refuse cross-site writes (M127).

    The JSON API has no login and is CSRF-exempt, so without this any
    web page open in the user's browser could POST to the local UI
    (change endpoint.base_url to its own server and receive every
    prompt, start or delete runs). The admin keeps Django's own CSRF
    check as well.
    """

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


class SecurityHeadersMiddleware(MiddlewareMixin):
    """CSP + no-store on the app pages (admin is left to Django)."""

    CSP = (
        "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data:; connect-src 'self'; object-src 'none'; "
        "base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
    )

    def process_response(self, request, response):
        if not request.path.startswith(("/admin/", "/static/admin/")):
            response.headers.setdefault("Content-Security-Policy", self.CSP)
        response.headers.setdefault("Cross-Origin-Opener-Policy", "same-origin")
        return response


_SUPERUSER_ONLY_PREFIXES = (
    "/api/stats", "/api/search", "/api/digest", "/api/config", "/api/doctor",
    "/api/onboarding",
    "/app/stats/", "/app/search/", "/app/digest/", "/app/memory/",
    "/app/competitors/",
)
_OPEN_PREFIXES = ("/accounts/login/", "/static/")


class WukalaAccessMiddleware(MiddlewareMixin):
    """Staff-only access and per-user run ownership (M162).

    Sits after AuthenticationMiddleware and before Django's own
    LoginRequiredMiddleware, which redirects anonymous browsers to the
    login page; this class only adds what that one cannot:
    - anonymous /api/ callers get a JSON 401 instead of a redirect;
    - a logged-in user who is not staff gets 403 on /app/, /api/ and /;
    - aggregate pages that mix every user's runs are superuser-only;
    - a view addressed by run_id is 404 (not 403, so existence does not
      leak) unless the user owns the run or is a superuser.
    """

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
            return None  # LoginRequiredMiddleware redirects the browser
        if not user.is_staff:
            return self._deny(request, 403, "staff only")
        if path.startswith(_SUPERUSER_ONLY_PREFIXES) and not user.is_superuser:
            return self._deny(request, 403, "superuser only")
        return None

    def process_view(self, request, view_func, view_args, view_kwargs):
        run_id = view_kwargs.get("run_id")
        user = getattr(request, "user", None)
        if not run_id or user is None or not user.is_authenticated or user.is_superuser:
            return None
        from .auth import visible_to
        from .context import CTX
        from ..state import RunState

        if "/" in run_id or ".." in run_id or "\\" in run_id:
            return None  # the view's own validation answers 404
        state_file = CTX.ops.runs_root / run_id / "state.json"
        if not state_file.exists():
            return None
        try:
            owner = RunState.load(CTX.ops.runs_root / run_id).owner
        except Exception:  # noqa: BLE001 - unreadable state: treat as unowned
            owner = ""
        if visible_to(user, owner):
            return None
        return self._deny(request, 404, "not found")
