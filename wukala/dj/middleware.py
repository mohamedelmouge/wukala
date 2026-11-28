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
