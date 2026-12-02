"""Serve the Django app on a threading WSGI server (stdlib wsgiref).

No dependency on Django's dev server: one stdlib server, threads per
request, same behavior as the old http.server setup.
"""
from __future__ import annotations

import os
import socketserver
from pathlib import Path
from wsgiref.simple_server import WSGIServer, WSGIRequestHandler, make_server

from ..config import Config
from .context import set_context


class ThreadingWSGIServer(socketserver.ThreadingMixIn, WSGIServer):
    daemon_threads = True


class QuietHandler(WSGIRequestHandler):
    def log_message(self, format, *args):  # keep the terminal clean
        pass


def make_dj_server(config: Config, provider: str, host: str, port: int, runs_root: Path):
    """Bind and return a configured WSGI server (not yet serving)."""
    set_context(config=config, provider=provider, runs_root=Path(runs_root))
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "wukala.dj.settings")
    import django

    django.setup()
    from django.core.wsgi import get_wsgi_application

    app = get_wsgi_application()
    return make_server(host, port, app, server_class=ThreadingWSGIServer, handler_class=QuietHandler)


def serve_django(config: Config, provider: str, host: str, port: int, runs_root: Path) -> None:
    if host not in ("127.0.0.1", "localhost", "::1"):
        print(
            "تحذير: الواجهة مفيهاش تسجيل دخول. ربطها بعنوان غير loopback "
            "معناه إن أي حد على الشبكة يقدر يشغّل ويمسح ويعدّل الإعدادات. "
            "استخدم 127.0.0.1 (الافتراضي) أو حطها ورا بروكسي بتسجيل دخول."
        )
    httpd = make_dj_server(config, provider, host, port, runs_root)
    print(f"wukala UI on http://{host}:{port} (provider: {provider}, framework: django)")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
