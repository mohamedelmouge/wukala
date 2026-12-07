"""Login for the web UI (M162), built on django.contrib.auth.

What is Django's own and what is ours:
- users, passwords (hashed), sessions, the permission flags, the login /
  logout / password-change views and forms, `createsuperuser`, password
  validators and Django 5.1+'s LoginRequiredMiddleware are all
  django.contrib.auth. Nothing is reimplemented.
- ours, kept small: a failed-login throttle (Django ships none and a
  login without one is exactly what `wukala audit` flags), the staff /
  ownership rules, and the first-user bootstrap for `wukala serve`.

Rules
- Everything except the login page and the static assets needs a login.
- /app/, /api/ and the SPA at / need a STAFF user. The admin keeps its
  own is_staff check.
- A superuser sees every run. A non-superuser staff user sees only runs
  they started (RunState.owner). Runs started from the terminal have no
  owner, so only superusers see them. Pages that aggregate across all
  runs (stats, search, digest, memory, competitors, config, doctor) are
  superuser-only.
"""
from __future__ import annotations

import secrets
import sys

from django.contrib.auth.views import LoginView
from django.core.cache import cache

MAX_FAILURES = 5
WINDOW_SECONDS = 15 * 60


def request_owner(request) -> str:
    """Login name to stamp on a run/queue item ("" when nobody is logged in)."""
    user = getattr(request, "user", None)
    if user is not None and getattr(user, "is_authenticated", False):
        return str(user.get_username())[:150]
    return ""


def visible_to(user, owner: str) -> bool:
    """May `user` see a run owned by `owner`? With no logged-in user at all
    (login switched off for loopback use) everything is visible."""
    if user is None or not getattr(user, "is_authenticated", False):
        return True
    if user.is_superuser:
        return True
    return bool(owner) and owner == user.get_username()


def _client_ip(request) -> str:
    # REMOTE_ADDR only: X-Forwarded-For is client-controlled and would let
    # an attacker dodge the throttle by changing a header.
    return request.META.get("REMOTE_ADDR", "")


def _throttle_key(request, username: str) -> str:
    return "wk-login-fail:%s:%s" % (_client_ip(request), username.strip().lower()[:150])


def failures(request, username: str) -> int:
    return int(cache.get(_throttle_key(request, username), 0) or 0)


class ThrottledLoginView(LoginView):
    """django.contrib.auth's LoginView plus a failed-attempt lockout:
    MAX_FAILURES wrong passwords for one (address, username) pair lock
    that pair for WINDOW_SECONDS. The lock applies even to the right
    password, otherwise guessing would continue during the lock."""

    template_name = "runsdb/login.html"
    redirect_authenticated_user = True

    def post(self, request, *args, **kwargs):
        username = request.POST.get("username", "")
        if failures(request, username) >= MAX_FAILURES:
            form = self.get_form()
            form.add_error(
                None,
                "محاولات كتير غلط. استنى ربع ساعة وجرّب تاني.",
            )
            response = self.render_to_response(self.get_context_data(form=form))
            response.status_code = 429
            return response
        return super().post(request, *args, **kwargs)

    def form_invalid(self, form):
        username = self.request.POST.get("username", "")
        key = _throttle_key(self.request, username)
        cache.add(key, 0, WINDOW_SECONDS)
        try:
            cache.incr(key)
        except ValueError:
            cache.set(key, 1, WINDOW_SECONDS)
        return super().form_invalid(form)

    def form_valid(self, form):
        cache.delete(_throttle_key(self.request, form.get_user().get_username()))
        return super().form_valid(form)


def ensure_first_user(out=print, interactive=None) -> str:
    """Make sure someone can log in. Returns "exists", "created" (with a
    one-time generated password printed) or "interactive" / "none".

    Terminal: Django's own interactive `createsuperuser` asks for the name
    and password (and runs the password validators). No terminal (a
    service, a pipe): create `admin` with a random password and print it
    once. Never stores or logs the password anywhere else."""
    from django.contrib.auth import get_user_model
    from django.core.management import call_command
    from django.core.management.base import CommandError

    User = get_user_model()
    if User.objects.filter(is_staff=True, is_active=True).exists():
        return "exists"
    if interactive is None:
        interactive = bool(sys.stdin and sys.stdin.isatty())
    if interactive:
        out("لسه مفيش مستخدم يدخل الواجهة. اعمل حساب الأدمن دلوقتي:")
        try:
            call_command("createsuperuser")
        except (CommandError, KeyboardInterrupt, EOFError):
            out("اتلغى. اعمله بعدين بـ: python3 -m wukala manage createsuperuser")
            return "none"
        return "interactive"
    password = secrets.token_urlsafe(12)
    User.objects.create_superuser("admin", "", password)
    out("اتعمل مستخدم أدمن جديد (بيظهر مرة واحدة بس):")
    out("  اسم المستخدم: admin")
    out("  الباسورد: " + password)
    out("غيّره بعد أول دخول من /accounts/password_change/")
    return "created"
