"""Small middleware for the loopback JSON API (M85)."""
from __future__ import annotations

from django.utils.deprecation import MiddlewareMixin


class ApiCsrfExemptMiddleware(MiddlewareMixin):
    """Exempt /api/ from CSRF enforcement.

    The JSON API authenticates nothing with cookies (loopback local
    tool, no login on the dashboard), so a cross-site form cannot ride
    any ambient credential - CSRF does not apply. The Django admin
    keeps full CSRF protection. This sets the same flag the standard
    @csrf_exempt decorator sets (CsrfViewMiddleware honors it).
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
