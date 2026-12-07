"""Login, throttling and the first-user bootstrap.

Everything that can be Django's is Django's: users, hashed passwords,
sessions, the login/logout/password-change views and forms,
`createsuperuser`, the password validators and LoginRequiredMiddleware.
What is ours, and small:

- ThrottledLoginView: a failed-login lockout (5 wrong passwords per
  address+username pair in 15 minutes). Django ships none, and a login
  with no lockout is exactly what `wukala audit` flags in generated apps.
- visible_to / request_owner: who may see which run.
- ensure_first_user: so `wukala_serve` on a fresh machine can be logged
  into (interactive `createsuperuser` on a terminal, otherwise a random
  password printed once).
"""
from __future__ import annotations

import secrets
import sys

from django.contrib.auth.views import LoginView
from django.core.cache import cache

MAX_FAILURES = 5
WINDOW_SECONDS = 15 * 60


def request_owner(request) -> str:
    """Login name to stamp on a run started from this request ("" if none)."""
    user = getattr(request, "user", None)
    if user is not None and getattr(user, "is_authenticated", False):
        return str(user.get_username())[:150]
    return ""


def visible_to(user, owner: str) -> bool:
    """May `user` see a run owned by `owner`? No logged-in user at all
    (login switched off for loopback use) sees everything."""
    if user is None or not getattr(user, "is_authenticated", False):
        return True
    if user.is_superuser:
        return True
    return bool(owner) and owner == user.get_username()


def _client_ip(request) -> str:
    # REMOTE_ADDR only: X-Forwarded-For is client-controlled and would let
    # an attacker dodge the lockout by changing a header.
    return request.META.get("REMOTE_ADDR", "")


def _key(request, username: str) -> str:
    return "wk-login-fail:%s:%s" % (_client_ip(request), username.strip().lower()[:150])


def failures(request, username: str) -> int:
    return int(cache.get(_key(request, username), 0) or 0)


class ThrottledLoginView(LoginView):
    template_name = "wk_web/login.html"
    redirect_authenticated_user = True

    def post(self, request, *args, **kwargs):
        username = request.POST.get("username", "")
        if failures(request, username) >= MAX_FAILURES:
            form = self.get_form()
            form.add_error(None, "محاولات كتير غلط. استنى ربع ساعة وجرّب تاني.")
            response = self.render_to_response(self.get_context_data(form=form))
            response.status_code = 429
            return response
        return super().post(request, *args, **kwargs)

    def form_invalid(self, form):
        key = _key(self.request, self.request.POST.get("username", ""))
        cache.add(key, 0, WINDOW_SECONDS)
        try:
            cache.incr(key)
        except ValueError:
            cache.set(key, 1, WINDOW_SECONDS)
        return super().form_invalid(form)

    def form_valid(self, form):
        cache.delete(_key(self.request, form.get_user().get_username()))
        return super().form_valid(form)


def ensure_first_user(out=print, interactive=None) -> str:
    """Make sure someone can log in. Returns exists | created |
    interactive | none."""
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
            out("اتلغى. اعمله بعدين بـ: python3 manage.py createsuperuser")
            return "none"
        return "interactive"
    password = secrets.token_urlsafe(12)
    User.objects.create_superuser("admin", "", password)
    out("اتعمل مستخدم أدمن (الباسورد بيظهر مرة واحدة بس):")
    out("  اسم المستخدم: admin")
    out("  الباسورد: " + password)
    out("غيّره بعد أول دخول من /accounts/password_change/")
    return "created"
